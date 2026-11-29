use std::error::Error;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, OnceLock};
use std::time::{Duration, Instant};

use ort::session::{builder::GraphOptimizationLevel, Session};
use ort::value::Tensor;
use parking_lot::Mutex;
use tokenizers::{Tokenizer, TruncationParams};
use tokio::runtime::Handle;
use tokio::task::JoinHandle;

use crate::db::{Store, StoreError};
use crate::domain::ids::GroupId;
use crate::domain::recall::{self, Card, CANDIDATES};

const MODEL_FOLDER: &str = "recall-model";
const QUERY_PREFIX: &str = "Represent this sentence for searching relevant passages: ";
const DIMENSIONS: usize = 384;
const VECTOR_SCALE: f32 = 256.0;
const MAX_INPUT_BYTES: usize = 4096;
const MAX_TOKENS: usize = 96;
const ISOLATED_MIN_SIMILARITY: f32 = 0.2475;
const ISOLATED_MIN_LEAD: f32 = 0.17;
const MIN_SIMILARITY: f32 = 0.40;
const ADDITIONAL_MIN_SIMILARITY: f32 = 0.375;
const PERSONAL_REFERENCES: &[&str] =
    &["i", "my", "mine", "myself", "we", "our", "ours", "ourselves"];
const ACKNOWLEDGMENT_WEIGHT: f32 = 0.9;
const BACKFILL_PAUSE: Duration = Duration::from_millis(20);
const INDEX_RETRY: Duration = Duration::from_secs(5);
const INDEX_IDLE_POLL: Duration = Duration::from_secs(5);

type ModelError = Box<dyn Error + Send + Sync>;
type ModelSlot = OnceLock<Option<Model>>;

static SHIPPED_MODEL: ModelSlot = OnceLock::new();

#[cfg(test)]
mod development;

struct Model {
    tokenizer: Tokenizer,
    session: Mutex<Session>,
    acknowledgment: [f32; DIMENSIONS],
    failed: AtomicBool,
}

impl Model {
    fn open(dir: &Path) -> Result<Self, ModelError> {
        let mut tokenizer = Tokenizer::from_file(dir.join("tokenizer.json"))?;
        tokenizer.with_truncation(Some(TruncationParams {
            max_length: MAX_TOKENS,
            ..Default::default()
        }))?;
        let mut session = Session::builder()?
            .with_intra_threads(1)?
            .with_optimization_level(GraphOptimizationLevel::Level3)?
            .commit_from_file(dir.join("model.onnx"))?;
        let mut acknowledgment = Self::raw_embedding(&tokenizer, &mut session, "Noted.")?;
        let length = acknowledgment.iter().map(|value| value * value).sum::<f32>().sqrt();
        acknowledgment.iter_mut().for_each(|value| *value /= length);
        Ok(Self {
            tokenizer,
            session: Mutex::new(session),
            acknowledgment,
            failed: AtomicBool::new(false),
        })
    }

    fn embed(&self, text: &str) -> Option<Vec<u8>> {
        if self.failed.load(Ordering::Relaxed) {
            return None;
        }
        match self.try_embed(text) {
            Ok(vector) => Some(vector),
            Err(err) => {
                if !self.failed.swap(true, Ordering::Relaxed) {
                    tracing::warn!(%err, "local recall model failed; using word search");
                }
                None
            }
        }
    }

    fn try_embed(&self, text: &str) -> Result<Vec<u8>, ModelError> {
        let mut vector = Self::raw_embedding(&self.tokenizer, &mut self.session.lock(), text)?;
        let overlap = vector
            .iter()
            .zip(&self.acknowledgment)
            .map(|(value, acknowledgment)| value * acknowledgment)
            .sum::<f32>()
            * ACKNOWLEDGMENT_WEIGHT;
        for (value, acknowledgment) in vector.iter_mut().zip(&self.acknowledgment) {
            *value -= overlap * acknowledgment;
        }
        let length = vector.iter().map(|value| value * value).sum::<f32>().sqrt();
        Ok(vector
            .iter()
            .map(|value| (value * (VECTOR_SCALE / length)).round() as i8 as u8)
            .collect())
    }

    fn raw_embedding(
        tokenizer: &Tokenizer,
        session: &mut Session,
        text: &str,
    ) -> Result<[f32; DIMENSIONS], ModelError> {
        let text = &text[..text.floor_char_boundary(MAX_INPUT_BYTES)];
        let encoded = tokenizer.encode(text, true)?;
        let tensor = |values: &[u32]| {
            Tensor::from_array((
                [1, encoded.len()],
                values.iter().copied().map(i64::from).collect::<Vec<_>>(),
            ))
        };
        let outputs = session.run(ort::inputs![
            "input_ids" => tensor(encoded.get_ids())?,
            "attention_mask" => tensor(encoded.get_attention_mask())?,
            "token_type_ids" => tensor(encoded.get_type_ids())?,
        ])?;
        let output =
            outputs.get("last_hidden_state").ok_or("the recall model returned no embedding")?;
        let (shape, values) = output.try_extract_tensor::<f32>()?;
        let cls =
            values.first_chunk::<DIMENSIONS>().ok_or("the recall model returned a short vector")?;
        if shape.last().copied() != Some(DIMENSIONS as i64)
            || !cls.iter().all(|value| value.is_finite())
            || cls.iter().all(|value| *value == 0.0)
        {
            return Err("the recall model returned an invalid vector".into());
        }
        Ok(*cls)
    }
}

enum Source {
    Shipped,
    Override {
        path: PathBuf,
        slot: Box<ModelSlot>,
    },
    #[cfg(all(test, feature = "server"))]
    Blocked {
        started: Arc<tokio::sync::Notify>,
        release: Mutex<std::sync::mpsc::Receiver<()>>,
        slot: Box<ModelSlot>,
    },
}

impl Source {
    fn slot(&self) -> &ModelSlot {
        match self {
            Self::Shipped => &SHIPPED_MODEL,
            Self::Override { slot, .. } => slot,
            #[cfg(all(test, feature = "server"))]
            Self::Blocked { slot, .. } => slot,
        }
    }

    fn load(&self) -> Option<&Model> {
        self.slot()
            .get_or_init(|| {
                let path = match self {
                    Self::Shipped => model_dir(),
                    Self::Override { path, .. } => path.clone(),
                    #[cfg(all(test, feature = "server"))]
                    Self::Blocked { started, release, .. } => {
                        started.notify_one();
                        let _ = release.lock().recv();
                        return None;
                    }
                };
                let started = Instant::now();
                match Model::open(&path) {
                    Ok(model) => {
                        tracing::info!(elapsed_ms = started.elapsed().as_millis(), "local recall model loaded");
                        Some(model)
                    }
                    Err(err) => {
                        tracing::warn!(%err, model = %path.display(), "local recall model unavailable; using word search");
                        None
                    }
                }
            })
            .as_ref()
    }
}

fn model_dir() -> PathBuf {
    if let Some(path) = std::env::var_os("GUACA_RECALL_MODEL_DIR") {
        return path.into();
    }
    if let Ok(exe) = std::env::current_exe() {
        if let Some(bin) = exe.parent() {
            let installed = if cfg!(target_os = "macos") {
                bin.join("../Resources").join(MODEL_FOLDER)
            } else {
                bin.join(MODEL_FOLDER)
            };
            if installed.is_dir() {
                return installed;
            }
        }
    }
    Path::new(env!("CARGO_MANIFEST_DIR")).join(MODEL_FOLDER)
}

pub(super) struct Recall {
    source: Arc<Source>,
    #[cfg(all(test, feature = "server"))]
    test_source: OnceLock<Arc<Source>>,
    indexer: OnceLock<JoinHandle<()>>,
}

impl Recall {
    pub fn new(path: Option<PathBuf>) -> Self {
        let source = Arc::new(match path {
            Some(path) => Source::Override { path, slot: Box::default() },
            None => Source::Shipped,
        });
        Self {
            source,
            #[cfg(all(test, feature = "server"))]
            test_source: OnceLock::new(),
            indexer: OnceLock::new(),
        }
    }

    fn source(&self) -> Arc<Source> {
        #[cfg(all(test, feature = "server"))]
        if let Some(source) = self.test_source.get() {
            return source.clone();
        }
        self.source.clone()
    }

    pub fn start(&self, handle: &Handle, store: &Store) {
        self.indexer.get_or_init(|| handle.spawn(index(store.clone(), self.source())));
    }

    pub async fn search(&self, store: &Store, group: GroupId, parts: Vec<String>) -> Vec<Card> {
        let Some(query) = recall::query(&parts.iter().map(String::as_str).collect::<Vec<_>>())
        else {
            return Vec::new();
        };
        let store = store.clone();
        let source = self.source();
        tokio::task::spawn_blocking(move || {
            let mut ranked = store.recall(group, &query, CANDIDATES).unwrap_or_else(|err| {
                tracing::warn!(%err, "could not search recall by words");
                Vec::new()
            });
            if let Some(model) = source.slot().get().and_then(Option::as_ref) {
                add_meaning(&store, group, &parts, model, &mut ranked);
            }
            ranked
        })
        .await
        .unwrap_or_else(|err| {
            tracing::warn!(%err, "could not search what the operator said before");
            Vec::new()
        })
    }
}

fn add_meaning(
    store: &Store,
    group: GroupId,
    parts: &[String],
    model: &Model,
    ranked: &mut Vec<Card>,
) {
    let mut question = String::from(QUERY_PREFIX);
    for part in parts {
        let available = MAX_INPUT_BYTES.saturating_sub(question.len());
        question.push_str(&part[..part.floor_char_boundary(available)]);
        if question.len() >= MAX_INPUT_BYTES {
            break;
        }
        question.push('\n');
    }
    let Some(vector) = model.embed(&question) else {
        return;
    };
    let personal = question[QUERY_PREFIX.len()..]
        .split(|c: char| !c.is_alphabetic())
        .any(|word| PERSONAL_REFERENCES.iter().any(|known| word.eq_ignore_ascii_case(known)));
    let minimum =
        if personal { ISOLATED_MIN_SIMILARITY - ISOLATED_MIN_LEAD } else { MIN_SIMILARITY };
    let distance = VECTOR_SCALE * (2.0 * (1.0 - minimum)).sqrt();
    match store.recall_by_meaning(group, &vector, CANDIDATES, distance) {
        Ok(hits) => {
            let limit = if personal {
                contextual_limit(hits.iter().map(|(_, distance)| similarity(*distance)))
            } else {
                hits.len()
            };
            for (hit, _) in hits.into_iter().take(limit) {
                if ranked.iter().all(|card| card.run_id != hit.run_id) {
                    ranked.push(hit);
                }
            }
        }
        Err(err) => tracing::warn!(%err, "could not search recall by meaning"),
    }
}

fn similarity(distance: f32) -> f32 {
    1.0 - (distance / VECTOR_SCALE).powi(2) / 2.0
}

fn contextual_limit(mut nearest: impl Iterator<Item = f32>) -> usize {
    let Some(best) = nearest.next() else {
        return 0;
    };
    if best >= MIN_SIMILARITY {
        return 1 + nearest.take_while(|score| *score >= ADDITIONAL_MIN_SIMILARITY).count();
    }
    let isolated = nearest.next().is_none_or(|next| best - next >= ISOLATED_MIN_LEAD);
    usize::from(best >= ISOLATED_MIN_SIMILARITY && isolated)
}

impl Drop for Recall {
    fn drop(&mut self) {
        if let Some(indexer) = self.indexer.get() {
            indexer.abort();
        }
    }
}

enum Indexed {
    Card { inserted: bool },
    Idle,
    Unavailable,
}

async fn index(store: Store, source: Arc<Source>) {
    let mut catch_up = Some((Instant::now(), 0_u64));
    let written = store.recall_written();
    loop {
        let store = store.clone();
        let source = source.clone();
        match tokio::task::spawn_blocking(move || index_one(&store, &source)).await {
            Ok(Ok(Indexed::Card { inserted })) => {
                if let Some((_, cards)) = &mut catch_up {
                    *cards += u64::from(inserted);
                }
                tokio::time::sleep(BACKFILL_PAUSE).await;
            }
            Ok(Ok(Indexed::Idle)) => {
                if let Some((started, cards)) = catch_up.take() {
                    tracing::info!(
                        cards,
                        elapsed_ms = started.elapsed().as_millis(),
                        "recall index caught up"
                    );
                }
                let _ = tokio::time::timeout(INDEX_IDLE_POLL, written.notified()).await;
            }
            Ok(Ok(Indexed::Unavailable)) => return,
            Ok(Err(err)) => {
                tracing::warn!(%err, "could not index a recall card; will retry");
                tokio::time::sleep(INDEX_RETRY).await;
            }
            Err(err) => {
                tracing::warn!(%err, "could not run the recall indexer");
                return;
            }
        }
    }
}

fn index_one(store: &Store, source: &Source) -> Result<Indexed, StoreError> {
    let Some(model) = source.load() else {
        return Ok(Indexed::Unavailable);
    };
    let Some(job) = store.next_recall_vector()? else {
        return Ok(Indexed::Idle);
    };
    let mut text = String::new();
    for field in [&job.said, &job.headline] {
        let available = MAX_INPUT_BYTES.saturating_sub(text.len());
        text.push_str(&field[..field.floor_char_boundary(available)]);
        text.push('\n');
    }
    let Some(vector) = model.embed(&text) else {
        return Ok(Indexed::Unavailable);
    };
    let inserted = store.finish_recall_vector(&job, &vector)?;
    Ok(Indexed::Card { inserted })
}

#[cfg(all(test, feature = "server"))]
#[test]
fn recall_startup_logs_the_model_and_first_catch_up_once() {
    use crate::db::migrations::DEFAULT_GROUP_ID;
    use crate::domain::ids::{AgentId, MessageId, RunId};

    thread_local! {
        static BLOCKING_LOGS: std::cell::OnceCell<tracing::dispatcher::DefaultGuard> =
            const { std::cell::OnceCell::new() };
    }

    let missing = tempfile::tempdir().unwrap();
    let model = Path::new(env!("CARGO_MANIFEST_DIR")).join(MODEL_FOLDER);
    for (path, old_cards, available) in
        [(missing.path(), 2, false), (&model, 2, true), (&model, 0, true)]
    {
        let root = tempfile::tempdir().unwrap();
        let store = Store::open(&root.path().join("guac.db")).unwrap();
        let conn = store.conn().unwrap();
        let agent = AgentId::new().to_string();
        conn.execute(
            "INSERT INTO agents (id, name, avatar, color, model, system_prompt, lifecycle,
                                 created_at, updated_at, group_id)
             VALUES (?1, 'Anna', 'orb', '#7fb069', 'test', '', 'active', 1, 1, ?2)",
            rusqlite::params![agent, DEFAULT_GROUP_ID],
        )
        .unwrap();
        let write_card = || {
            conn.execute(
                "INSERT INTO recall_cards (run_id, agent_id, group_id, message_id, said, headline, said_at)
                 VALUES (?1, ?2, ?3, ?4, 'The plumber is named Ivo.', 'Noted.', 1)",
                rusqlite::params![RunId::new().to_string(), agent, DEFAULT_GROUP_ID, MessageId::new().to_string()],
            )
            .unwrap();
        };
        let vectors = || {
            conn.query_row("SELECT count(*) FROM recall_vectors", [], |row| row.get::<_, usize>(0))
                .unwrap()
        };
        for _ in 0..old_cards {
            write_card();
        }
        conn.execute_batch(
            "DELETE FROM recall_vector_jobs;
             UPDATE recall_vector_backfill SET before_id=(SELECT coalesce(max(id), 0) FROM recall_cards);",
        )
        .unwrap();

        let log_path = root.path().join("host.log");
        let logs = || std::fs::read_to_string(&log_path).unwrap();
        let dispatch = tracing::Dispatch::new(
            tracing_subscriber::fmt()
                .with_env_filter("guac=info,warn")
                .with_writer(std::fs::File::create(&log_path).unwrap())
                .with_ansi(false)
                .with_target(false)
                .without_time()
                .finish(),
        );
        let blocking = dispatch.clone();
        let runtime = tokio::runtime::Builder::new_current_thread()
            .enable_time()
            .start_paused(true)
            .on_thread_start(move || {
                BLOCKING_LOGS.with(|guard| {
                    guard.get_or_init(|| tracing::dispatcher::set_default(&blocking));
                });
            })
            .build()
            .unwrap();
        tracing::dispatcher::with_default(&dispatch, || {
            runtime.block_on(async {
                let source = Arc::new(Source::Override { path: path.into(), slot: Box::default() });
                let mut indexer = std::pin::pin!(index(store.clone(), source));
                let first = tokio::time::timeout(INDEX_IDLE_POLL * 2, &mut indexer).await;
                let logged = logs();
                if !available {
                    first.unwrap();
                    assert_eq!(vectors(), 0);
                    assert_eq!(
                        logged
                            .matches("WARN local recall model unavailable; using word search")
                            .count(),
                        1,
                        "{logged}"
                    );
                    assert!(!logged.contains("local recall model loaded"), "{logged}");
                    assert!(!logged.contains("recall index caught up"), "{logged}");
                    return;
                }

                assert!(first.is_err());
                assert_eq!(vectors(), old_cards);
                let milestones: Vec<_> = logged
                    .lines()
                    .filter_map(|line| line.trim_start().split_once(" elapsed_ms="))
                    .collect();
                assert_eq!(milestones.len(), 2, "{logged}");
                assert_eq!(milestones[0].0, "INFO local recall model loaded");
                assert_eq!(
                    milestones[1].0,
                    format!("INFO recall index caught up cards={old_cards}")
                );
                for (_, elapsed_ms) in milestones {
                    assert!(elapsed_ms.parse::<u128>().is_ok(), "{logged}");
                }

                write_card();
                store.recall_written().notify_one();
                assert!(tokio::time::timeout(INDEX_IDLE_POLL * 2, &mut indexer).await.is_err());
                assert_eq!(vectors(), old_cards + 1);
                assert_eq!(logs(), logged);
            });
        });
    }
}

#[cfg(all(test, feature = "server"))]
#[tokio::test]
async fn health_and_word_recall_answer_while_the_model_is_loading() {
    use std::future::Future;
    use std::task::{Context, Waker};

    use crate::boot::Paths;
    use crate::db::migrations::{latest_version, DEFAULT_GROUP_ID};
    use crate::domain::ids::{AgentId, MessageId, RunId};
    use crate::server::{bind, Settings};

    let root = tempfile::tempdir().unwrap();
    let bound = bind(Settings {
        root: root.path().to_path_buf(),
        bind: "127.0.0.1:0".parse().unwrap(),
        token: "test-token".into(),
        web: None,
        origin: None,
        updater: None,
        browser: None,
        space: false,
    })
    .await
    .unwrap();
    let addr = bound.addr;
    let runtime = bound.runtime().clone();
    let recall = &runtime.inner.recall;
    let conn = rusqlite::Connection::open(Paths::under(root.path()).db()).unwrap();
    let version = conn.pragma_query_value(None, "user_version", |row| row.get::<_, i32>(0));
    assert_eq!(version.unwrap(), latest_version());
    assert!(recall.indexer.get().is_none());

    let started = Arc::new(tokio::sync::Notify::new());
    let (release, gate) = std::sync::mpsc::channel();
    let source = Arc::new(Source::Blocked {
        started: started.clone(),
        release: Mutex::new(gate),
        slot: Box::default(),
    });
    assert!(recall.test_source.set(source.clone()).is_ok());

    let mut serving = Box::pin(bound.serve());
    assert!(serving.as_mut().poll(&mut Context::from_waker(Waker::noop())).is_pending());
    assert!(recall.indexer.get().is_some());
    let server = tokio::spawn(serving);
    started.notified().await;

    let response = reqwest::get(format!("http://{addr}/health")).await.unwrap();
    assert_eq!(response.status(), 200);
    let body: serde_json::Value = response.json().await.unwrap();
    assert_eq!(body["status"], "ok");

    let conn = runtime.store().conn().unwrap();
    let agent = AgentId::new();
    let run = RunId::new();
    conn.execute(
        "INSERT INTO agents (id, name, avatar, color, model, system_prompt, lifecycle,
                             created_at, updated_at, group_id)
         VALUES (?1, 'Anna', 'orb', '#7fb069', 'test', '', 'active', 1, 1, ?2)",
        rusqlite::params![agent.to_string(), DEFAULT_GROUP_ID],
    )
    .unwrap();
    conn.execute(
        "INSERT INTO recall_cards (run_id, agent_id, group_id, message_id, said, headline, said_at)
         VALUES (?1, ?2, ?3, ?4, 'The plumber is named Ivo.', 'Noted.', 1)",
        rusqlite::params![
            run.to_string(),
            agent.to_string(),
            DEFAULT_GROUP_ID,
            MessageId::new().to_string()
        ],
    )
    .unwrap();
    drop(conn);

    let group = DEFAULT_GROUP_ID.parse().unwrap();
    let matches = recall.search(runtime.store(), group, vec!["Who was the plumber?".into()]).await;
    assert_eq!(matches.iter().map(|card| card.run_id).collect::<Vec<_>>(), [run]);
    assert!(source.slot().get().is_none(), "the model loader is still blocked");
    release.send(()).unwrap();
    server.abort();
}
