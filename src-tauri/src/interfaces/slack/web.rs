use std::collections::HashMap;
use std::sync::Arc;
use std::time::Duration;

use reqwest::{Client, StatusCode, Url};
use serde_json::Value;
use tokio::sync::Mutex;
use tokio::time::{sleep, sleep_until, Instant};

pub(super) const HISTORY: usize = 15;
const WRITE_INTERVAL: Duration = Duration::from_secs(1);
const TIMEOUT: Duration = Duration::from_secs(12);
const DEFAULT_RETRY: Duration = Duration::from_secs(2);
type Channel = Arc<Mutex<Instant>>;

#[derive(Clone)]
pub struct Web(Arc<Inner>);

struct Inner {
    api: Url,
    client: Client,
    bot: String,
    app: String,
    channels: parking_lot::Mutex<HashMap<String, Channel>>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Fault {
    Retry(Duration),
    Uncertain,
    Rejected,
    InvalidAuth,
    Duplicate,
    MissingMessage,
}

impl Web {
    pub fn new(api: &str, bot: String, app: String) -> Option<Self> {
        let mut api = Url::parse(api).ok()?;
        if (api.scheme() != "https" && !(api.scheme() == "http" && loopback(&api)))
            || !api.username().is_empty()
            || api.password().is_some()
            || api.query().is_some()
            || api.fragment().is_some()
        {
            return None;
        }
        api.set_path(&format!("{}/", api.path().trim_end_matches('/')));
        let client = Client::builder()
            .redirect(reqwest::redirect::Policy::none())
            .timeout(TIMEOUT)
            .build()
            .ok()?;
        Some(Self(Arc::new(Inner {
            api,
            client,
            bot,
            app,
            channels: parking_lot::Mutex::new(HashMap::new()),
        })))
    }

    pub fn has_token(&self, text: &str) -> bool {
        [&self.0.bot, &self.0.app]
            .iter()
            .any(|token| !token.is_empty() && text.contains(token.as_str()))
    }

    pub async fn auth(&self) -> Result<(String, String), Fault> {
        let data = self.call("auth.test", &self.0.bot, None).await?;
        Ok((string(&data, "team_id")?, string(&data, "user_id")?))
    }

    pub async fn open(&self) -> Result<String, Fault> {
        let data = self.call("apps.connections.open", &self.0.app, None).await?;
        let url = string(&data, "url")?;
        let parsed = Url::parse(&url).map_err(|_| Fault::Rejected)?;
        let accepted = if loopback(&self.0.api) {
            parsed.scheme() == "ws" && loopback(&parsed)
        } else {
            parsed.scheme() == "wss"
                && parsed
                    .host_str()
                    .is_some_and(|host| host == "slack.com" || host.ends_with(".slack.com"))
        };
        if !accepted || !parsed.username().is_empty() || parsed.password().is_some() {
            return Err(Fault::Rejected);
        }
        Ok(url)
    }

    pub async fn history(&self, channel: &str, thread: Option<&str>) -> Result<Vec<Value>, Fault> {
        let limit = HISTORY.to_string();
        let mut params =
            vec![("channel", channel), ("limit", limit.as_str()), ("include_all_metadata", "true")];
        let method = if let Some(thread) = thread {
            params.push(("ts", thread));
            "conversations.replies"
        } else {
            "conversations.history"
        };
        let endpoint = self.0.api.join(method).map_err(|_| Fault::Rejected)?;
        loop {
            let response = self
                .0
                .client
                .get(endpoint.clone())
                .bearer_auth(&self.0.bot)
                .query(&params)
                .send()
                .await;
            match read(response).await {
                Ok(body) => {
                    return body
                        .get("messages")
                        .and_then(Value::as_array)
                        .cloned()
                        .ok_or(Fault::Uncertain)
                }
                Err(Fault::Retry(wait)) => sleep(wait).await,
                Err(error) => return Err(error),
            }
        }
    }

    pub async fn write(&self, method: &str, channel: &str, data: &Value) -> Result<Value, Fault> {
        let slot = self
            .0
            .channels
            .lock()
            .entry(channel.to_owned())
            .or_insert_with(|| Arc::new(Mutex::new(Instant::now())))
            .clone();
        let mut next = slot.lock().await;
        let result = loop {
            sleep_until(*next).await;
            let sent = Instant::now();
            let result = self.call(method, &self.0.bot, Some(data)).await;
            *next = sent + WRITE_INTERVAL;
            if let Err(Fault::Retry(wait)) = result {
                *next = (*next).max(Instant::now() + wait);
            } else {
                break result;
            }
        };
        result
    }

    async fn call(&self, method: &str, token: &str, body: Option<&Value>) -> Result<Value, Fault> {
        let endpoint = self.0.api.join(method).map_err(|_| Fault::Rejected)?;
        let mut request = self.0.client.post(endpoint).bearer_auth(token);
        if let Some(data) = body {
            request = request.json(data);
        } else {
            request = request.header(reqwest::header::CONTENT_LENGTH, 0);
        }
        read(request.send().await).await
    }
}

fn loopback(url: &Url) -> bool {
    let host = url.host_str().unwrap_or_default();
    host == "localhost"
        || host
            .trim_matches(['[', ']'])
            .parse::<std::net::IpAddr>()
            .is_ok_and(|ip| ip.is_loopback())
}

pub(super) fn string(data: &Value, key: &str) -> Result<String, Fault> {
    data.get(key)
        .and_then(Value::as_str)
        .filter(|text| !text.is_empty())
        .map(str::to_owned)
        .ok_or(Fault::Uncertain)
}

async fn read(response: Result<reqwest::Response, reqwest::Error>) -> Result<Value, Fault> {
    let response = response.map_err(|_| Fault::Uncertain)?;
    let status = response.status();
    if status == StatusCode::TOO_MANY_REQUESTS {
        let wait = response
            .headers()
            .get(reqwest::header::RETRY_AFTER)
            .and_then(|header| header.to_str().ok())
            .and_then(|value| value.parse().ok())
            .map(Duration::from_secs)
            .unwrap_or(DEFAULT_RETRY);
        return Err(Fault::Retry(wait.max(WRITE_INTERVAL)));
    }
    if status == StatusCode::UNAUTHORIZED {
        return Err(Fault::InvalidAuth);
    }
    if status.is_server_error() {
        return Err(Fault::Uncertain);
    }
    if !status.is_success() {
        return Err(Fault::Rejected);
    }
    let body: Value = response.json().await.map_err(|_| Fault::Uncertain)?;
    if body.get("ok").and_then(Value::as_bool) == Some(true) {
        return Ok(body);
    }
    match body.get("error").and_then(Value::as_str).unwrap_or("") {
        "ratelimited" => Err(Fault::Retry(DEFAULT_RETRY)),
        "invalid_auth" | "not_authed" | "token_revoked" | "token_expired" => {
            Err(Fault::InvalidAuth)
        }
        "request_timeout" | "internal_error" | "fatal_error" | "service_unavailable" => {
            Err(Fault::Uncertain)
        }
        "duplicate_message_not_found" => Err(Fault::Duplicate),
        "message_not_found" => Err(Fault::MissingMessage),
        "already_reacted" | "no_reaction" | "message_not_modified" => Ok(body),
        _ => Err(Fault::Rejected),
    }
}
