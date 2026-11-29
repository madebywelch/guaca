use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};

use axum::extract::{
    ws::{Message, WebSocket, WebSocketUpgrade},
    Json, Path, Query, State,
};
use axum::http::{HeaderMap, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use axum::Router;
use serde_json::{json, Value};
use tokio::sync::{broadcast, Notify};

pub const BOT: &str = "xoxb-standin-SecretBotToken";
pub const APP: &str = "xapp-standin-SecretAppToken";
pub const TEAM: &str = "TGUACA";
pub const USER: &str = "UOPERATOR";
pub const DM: &str = "DOPERATOR";
pub const BOT_USER: &str = "UGUACABOT";

const DEADLINE: Duration = Duration::from_secs(25);

#[derive(Clone)]
enum Wire {
    Event(Value),
    Cut,
}

#[derive(Clone)]
pub struct Slack {
    pub api: String,
    inner: Arc<Inner>,
}

struct Inner {
    wire: broadcast::Sender<Wire>,
    received: parking_lot::Mutex<Vec<String>>,
    posts: parking_lot::Mutex<Vec<Value>>,
    updates: parking_lot::Mutex<Vec<Value>>,
    history: parking_lot::Mutex<Vec<Value>>,
    calls: parking_lot::Mutex<Vec<(String, Value, Instant)>>,
    sockets: AtomicUsize,
    openings: AtomicUsize,
    rate_marker: parking_lot::Mutex<Option<String>>,
    held_marker: parking_lot::Mutex<Option<String>>,
    committed: AtomicBool,
    release: Notify,
}

pub async fn slack() -> Slack {
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    let (wire, _) = broadcast::channel(64);
    let inner = Arc::new(Inner {
        wire,
        received: Default::default(),
        posts: Default::default(),
        updates: Default::default(),
        history: Default::default(),
        calls: Default::default(),
        sockets: AtomicUsize::new(0),
        openings: AtomicUsize::new(0),
        rate_marker: Default::default(),
        held_marker: Default::default(),
        committed: AtomicBool::new(false),
        release: Notify::new(),
    });
    let slack = Slack { api: format!("http://{addr}/api"), inner };
    let routes = Router::new()
        .route("/api/auth.test", post(auth))
        .route("/api/apps.connections.open", post(open))
        .route("/api/:method", post(write).get(read))
        .route("/socket", get(upgrade))
        .with_state(slack.clone());
    tokio::spawn(async move { axum::serve(listener, routes).await.unwrap() });
    slack
}

impl Slack {
    pub async fn ready(&self, count: usize) {
        wait("Slack's socket", || {
            (self.inner.sockets.load(Ordering::SeqCst) >= count).then_some(())
        })
        .await;
    }

    pub async fn send(&self, event: Value) {
        let ack = event["envelope_id"].as_str().unwrap().to_owned();
        assert!(self.inner.wire.send(Wire::Event(event)).is_ok());
        wait("the envelope acknowledgment", || {
            self.inner.received.lock().contains(&ack).then_some(())
        })
        .await;
    }

    pub fn disconnect(&self) {
        assert!(self.inner.wire.send(Wire::Cut).is_ok());
    }

    pub fn history(&self, event: &Value) {
        self.inner.history.lock().push(event["payload"]["event"].clone());
    }

    pub fn rate_limit_once(&self, text: &str) {
        *self.inner.rate_marker.lock() = Some(text.to_owned());
    }

    pub fn hold_after_posting(&self, text: &str) {
        *self.inner.held_marker.lock() = Some(text.to_owned());
    }

    pub async fn committed(&self) {
        wait("Slack committed the post and is holding its HTTP answer", || {
            self.inner.committed.load(Ordering::SeqCst).then_some(())
        })
        .await;
    }

    pub fn lose_http_answer(&self) {
        self.inner.release.notify_one();
    }

    pub async fn post_matching(&self, what: &str, predicate: impl Fn(&Value) -> bool) -> Value {
        wait(what, || self.inner.posts.lock().iter().find(|value| predicate(value)).cloned()).await
    }

    pub fn posts(&self) -> Vec<Value> {
        self.inner.posts.lock().clone()
    }

    pub fn updates(&self) -> Vec<Value> {
        self.inner.updates.lock().clone()
    }

    pub fn calls(&self) -> Vec<(String, Value, Instant)> {
        self.inner.calls.lock().clone()
    }
}

pub async fn wait<T>(what: &str, observe: impl Fn() -> Option<T>) -> T {
    let deadline = Instant::now() + DEADLINE;
    loop {
        if let Some(result) = observe() {
            return result;
        }
        assert!(Instant::now() < deadline, "timed out waiting for {what}");
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
}

pub fn dm(
    ack: &str,
    user: &str,
    channel: &str,
    stamp: &str,
    thread: Option<&str>,
    text: &str,
) -> Value {
    let mut event = json!({
        "envelope_id":ack, "type":"events_api", "accepts_response_payload":false,
        "payload":{"type":"event_callback", "team_id":TEAM, "event":{
            "type":"message", "channel_type":"im", "channel":channel, "user":user,
            "text":text, "ts":stamp
        }}
    });
    if let Some(thread) = thread {
        event["payload"]["event"]["thread_ts"] = json!(thread);
    }
    event
}

pub fn click(ack: &str, user: &str, post: &Value, button: &Value, stamp: &str) -> Value {
    json!({
        "envelope_id": ack, "type":"interactive", "accepts_response_payload":true,
        "payload":{"type":"block_actions", "team":{"id":TEAM}, "user":{"id":user,"team_id":TEAM},
            "container":{"type":"message", "message_ts":post["ts"], "channel_id":post["channel"],"is_ephemeral":false},
            "channel":{"id":post["channel"]},
            "message":post,
            "actions":[{"type":"button","action_id":button["action_id"],"action_ts":stamp,"value":button["value"]}]
        }
    })
}

pub fn buttons(post: &Value) -> Vec<Value> {
    post["blocks"]
        .as_array()
        .unwrap()
        .iter()
        .filter_map(|b| b["elements"].as_array())
        .flatten()
        .cloned()
        .collect()
}

fn authorized(headers: &HeaderMap, token: &str) -> bool {
    headers.get("authorization").and_then(|raw| raw.to_str().ok())
        == Some(&format!("Bearer {token}"))
}

async fn auth(headers: HeaderMap) -> Json<Value> {
    if authorized(&headers, BOT) {
        Json(json!({"ok":true,"team_id":TEAM,"user_id":BOT_USER,"bot_id":"BGUACA"}))
    } else {
        Json(
            json!({"ok":false,"error":"invalid_auth","untrusted":headers.get("authorization").and_then(|raw| raw.to_str().ok())}),
        )
    }
}

async fn open(State(slack): State<Slack>, headers: HeaderMap) -> Json<Value> {
    if authorized(&headers, APP) {
        slack.inner.openings.fetch_add(1, Ordering::SeqCst);
        let addr = slack.api.strip_prefix("http://").unwrap().strip_suffix("/api").unwrap();
        Json(json!({"ok":true,"url":format!("ws://{addr}/socket?test-token=socket-private")}))
    } else {
        Json(
            json!({"ok":false,"error":"invalid_auth","untrusted":headers.get("authorization").and_then(|raw| raw.to_str().ok())}),
        )
    }
}

async fn upgrade(State(slack): State<Slack>, wire: WebSocketUpgrade) -> Response {
    wire.on_upgrade(move |socket| socket_loop(slack, socket))
}

async fn socket_loop(slack: Slack, mut socket: WebSocket) {
    let mut input = slack.inner.wire.subscribe();
    if socket.send(Message::Text(r#"{"type":"hello","num_connections":1}"#.into())).await.is_err() {
        return;
    }
    slack.inner.sockets.fetch_add(1, Ordering::SeqCst);
    loop {
        tokio::select! {
            outgoing = input.recv() => {
                match outgoing {
                    Ok(Wire::Event(body)) => {
                        if socket.send(Message::Text(body.to_string())).await.is_err() { break; }
                    }
                    Ok(Wire::Cut) | Err(_) => break,
                }
            }
            response = socket.recv() => {
                let Some(Ok(Message::Text(text))) = response else { break };
                let ack: Value = serde_json::from_str(&text).unwrap();
                assert_eq!(ack.as_object().unwrap().len(), 1, "acks have no synchronous click response");
                slack.inner.received.lock().push(ack["envelope_id"].as_str().unwrap().to_owned());
            }
        }
    }
}

async fn read(
    State(slack): State<Slack>,
    Path(method): Path<String>,
    Query(query): Query<std::collections::HashMap<String, String>>,
    headers: HeaderMap,
) -> Json<Value> {
    if !authorized(&headers, BOT) {
        return Json(json!({"ok":false,"error":"invalid_auth"}));
    }
    assert!(
        matches!(method.as_str(), "conversations.history" | "conversations.replies"),
        "{method}"
    );
    assert_eq!(query["limit"], "15");
    slack.inner.calls.lock().push((method, json!(query), Instant::now()));
    let posts = slack.inner.posts.lock();
    let incoming = slack.inner.history.lock();
    let thread = query.get("ts").map(String::as_str);
    let mut messages: Vec<_> = posts
        .iter()
        .chain(incoming.iter())
        .filter(|entry| {
            entry["channel"] == query["channel"]
                && (entry["thread_ts"].as_str() == thread
                    || thread.is_some() && entry["ts"].as_str() == thread)
        })
        .cloned()
        .collect();
    messages.sort_by(|a, b| b["ts"].as_str().cmp(&a["ts"].as_str()));
    messages.truncate(15);
    Json(json!({"ok":true, "messages":messages}))
}

async fn write(
    State(slack): State<Slack>,
    Path(method): Path<String>,
    headers: HeaderMap,
    Json(mut body): Json<Value>,
) -> Response {
    if !authorized(&headers, BOT) {
        return Json(json!({"ok":false,"error":"invalid_auth"})).into_response();
    }
    slack.inner.calls.lock().push((method.clone(), body.clone(), Instant::now()));
    match method.as_str() {
        "chat.postMessage" => {
            let text = body["text"].as_str().unwrap().to_owned();
            let marked = |slot: &parking_lot::Mutex<Option<String>>| {
                let mut saved = slot.lock();
                if saved.as_ref().is_some_and(|marker| text.contains(marker)) {
                    saved.take();
                    true
                } else {
                    false
                }
            };
            if marked(&slack.inner.rate_marker) {
                return (
                    StatusCode::TOO_MANY_REQUESTS,
                    [("retry-after", "2")],
                    Json(json!({"ok":false,"error":"ratelimited"})),
                )
                    .into_response();
            }
            let ts = {
                let mut posts = slack.inner.posts.lock();
                let ts = format!("1800000000.{:06}", posts.len() + 1);
                body["ts"] = json!(ts);
                body["bot_id"] = json!("BGUACA");
                posts.push(body);
                ts
            };
            if marked(&slack.inner.held_marker) {
                slack.inner.committed.store(true, Ordering::SeqCst);
                slack.inner.release.notified().await;
                return StatusCode::SERVICE_UNAVAILABLE.into_response();
            }
            Json(json!({"ok":true,"ts":ts})).into_response()
        }
        "chat.update" => {
            slack.inner.updates.lock().push(body);
            Json(json!({"ok":true})).into_response()
        }
        "reactions.add" | "reactions.remove" => Json(json!({"ok":true})).into_response(),
        _ => StatusCode::NOT_FOUND.into_response(),
    }
}
