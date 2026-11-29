use std::error::Error;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, OnceLock};
use std::time::Duration;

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
    Override { path: PathBuf, slot: Box<ModelSlot> },
}

impl Source {
    fn slot(&self) -> &ModelSlot {
        match self {
            Self::Shipped => &SHIPPED_MODEL,
            Self::Override { slot, .. } => slot,
        }
    }

    fn load(&self) -> Option<&Model> {
        self.slot()
            .get_or_init(|| {
                let path = match self {
                    Self::Shipped => model_dir(),
                    Self::Override { path, .. } => path.clone(),
                };
                match Model::open(&path) {
                    Ok(model) => Some(model),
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
    vectors_ready: Arc<AtomicBool>,
    indexer: OnceLock<JoinHandle<()>>,
}

impl Recall {
    pub fn new(path: Option<PathBuf>) -> Self {
        let source = Arc::new(match path {
            Some(path) => Source::Override { path, slot: Box::default() },
            None => Source::Shipped,
        });
        Self { source, vectors_ready: Default::default(), indexer: OnceLock::new() }
    }

    pub fn start(&self, handle: &Handle, store: &Store) {
        self.indexer.get_or_init(|| {
            handle.spawn(index(store.clone(), self.source.clone(), self.vectors_ready.clone()))
        });
    }

    pub async fn search(&self, store: &Store, group: GroupId, parts: Vec<String>) -> Vec<Card> {
        let Some(query) = recall::query(&parts.iter().map(String::as_str).collect::<Vec<_>>())
        else {
            return Vec::new();
        };
        let store = store.clone();
        let source = self.source.clone();
        let vectors_ready = self.vectors_ready.load(Ordering::Acquire);
        tokio::task::spawn_blocking(move || {
            let mut ranked = store.recall(group, &query, CANDIDATES).unwrap_or_else(|err| {
                tracing::warn!(%err, "could not search recall by words");
                Vec::new()
            });
            if let Some(model) =
                source.slot().get().and_then(Option::as_ref).filter(|_| vectors_ready)
            {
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
    Card,
    Idle,
    Unavailable,
}

async fn index(store: Store, source: Arc<Source>, vectors_ready: Arc<AtomicBool>) {
    let written = store.recall_written();
    loop {
        let store = store.clone();
        let source = source.clone();
        let ready = vectors_ready.clone();
        match tokio::task::spawn_blocking(move || index_one(&store, &source, &ready)).await {
            Ok(Ok(Indexed::Card)) => tokio::time::sleep(BACKFILL_PAUSE).await,
            Ok(Ok(Indexed::Idle)) => {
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

fn index_one(
    store: &Store,
    source: &Source,
    vectors_ready: &AtomicBool,
) -> Result<Indexed, StoreError> {
    if !vectors_ready.load(Ordering::Relaxed) {
        store.initialize_recall()?;
        vectors_ready.store(true, Ordering::Release);
    }
    let Some(job) = store.next_recall_vector()? else {
        return Ok(Indexed::Idle);
    };
    let Some(model) = source.load() else {
        return Ok(Indexed::Unavailable);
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
    store.finish_recall_vector(&job, &vector)?;
    Ok(Indexed::Card)
}
