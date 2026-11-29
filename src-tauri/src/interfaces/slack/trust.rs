use serde::{Deserialize, Serialize};
use serde_json::Value;

use super::Web;

const MESSAGE_CHARS: usize = 12_000;

#[derive(Clone, Debug, Deserialize, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Identity {
    pub team: String,
    pub user: String,
    pub channel: String,
}

#[derive(Deserialize, Serialize)]
pub(super) struct Dm {
    pub sender: Identity,
    pub ts: String,
    pub thread: Option<String>,
    pub text: String,
}

#[derive(Deserialize, Serialize)]
pub(super) struct Click {
    pub sender: Identity,
    pub ts: String,
    pub message: String,
    pub thread: Option<String>,
    pub action: String,
    pub value: String,
}

#[derive(Deserialize, Serialize)]
pub(super) enum Input {
    Message(Dm),
    Click(Click),
}

impl Input {
    pub fn read(frame: &Value, team: &str, web: &Web) -> Option<Self> {
        let payload = &frame["payload"];
        match frame["type"].as_str()? {
            "events_api" if payload["type"] == "event_callback" && payload["team_id"] == team => {
                let event = &payload["event"];
                if event["type"] != "message"
                    || event["channel_type"] != "im"
                    || !same_if_set(event, "team", team)
                    || !same_if_set(event, "user_team", team)
                {
                    return None;
                }
                Some(Self::Message(Dm::read(event, team, event["channel"].as_str()?, web)?))
            }
            "interactive"
                if payload["type"] == "block_actions" && payload["team"]["id"] == team =>
            {
                let channel = payload["channel"]["id"].as_str()?;
                let message = payload["container"]["message_ts"].as_str()?;
                let action = payload["actions"].as_array()?.first()?;
                let value = action["value"].as_str()?;
                if payload["container"]["type"] != "message"
                    || !same_if_set(&payload["container"], "channel_id", channel)
                    || !same_if_set(&payload["user"], "team_id", team)
                    || action["type"] != "button"
                    || web.has_token(value)
                {
                    return None;
                }
                Some(Self::Click(Click {
                    sender: identity(team, payload["user"]["id"].as_str()?, channel)?,
                    ts: timestamp(action["action_ts"].as_str()?)?,
                    message: timestamp(message)?,
                    thread: thread(&payload["message"])?,
                    action: action["action_id"].as_str()?.to_owned(),
                    value: value.to_owned(),
                }))
            }
            _ => None,
        }
    }

    pub fn key(&self) -> String {
        let (sender, ts, prefix) = match self {
            Self::Message(dm) => (&dm.sender, &dm.ts, "slack"),
            Self::Click(click) => (&click.sender, &click.ts, "slack-action"),
        };
        format!("{prefix}:{}:{}:{ts}", sender.team, sender.channel)
    }

    pub fn sender(&self) -> &Identity {
        match self {
            Self::Message(dm) => &dm.sender,
            Self::Click(click) => &click.sender,
        }
    }
}

impl Dm {
    pub fn read(event: &Value, team: &str, channel: &str, web: &Web) -> Option<Self> {
        let text = event["text"].as_str()?.trim();
        if !event["subtype"].is_null()
            || !event["bot_id"].is_null()
            || !event["bot_profile"].is_null()
            || !event["edited"].is_null()
            || !event["hidden"].is_null() && event["hidden"] != false
            || has_items(&event["attachments"])
            || has_items(&event["files"])
            || quoted(&event["blocks"])
            || text.lines().any(|line| {
                let line = line.trim_start();
                line.starts_with('>') || line.starts_with("&gt;")
            })
            || text.contains("[OPERATOR]")
            || text.is_empty()
            || text.chars().count() > MESSAGE_CHARS
            || web.has_token(text)
            || !same_if_set(event, "team", team)
            || !same_if_set(event, "user_team", team)
        {
            return None;
        }
        Some(Self {
            sender: identity(team, event["user"].as_str()?, channel)?,
            ts: timestamp(event["ts"].as_str()?)?,
            thread: thread(event)?,
            text: text.to_owned(),
        })
    }
}

fn has_items(value: &Value) -> bool {
    !value.is_null() && value.as_array().is_none_or(|items| !items.is_empty())
}

fn same_if_set(value: &Value, key: &str, expected: &str) -> bool {
    value[key].is_null() || value[key] == expected
}

fn quoted(value: &Value) -> bool {
    match value {
        Value::Object(object) => {
            object.get("type").is_some_and(|kind| kind == "rich_text_quote")
                || object.values().any(quoted)
        }
        Value::Array(items) => items.iter().any(quoted),
        _ => false,
    }
}

fn identity(team: &str, user: &str, channel: &str) -> Option<Identity> {
    if !team.starts_with('T')
        || !user.starts_with(['U', 'W'])
        || !channel.starts_with('D')
        || [team, user, channel]
            .iter()
            .any(|id| id.len() > 30 || !id.bytes().all(|c| c.is_ascii_alphanumeric()))
    {
        return None;
    }
    Some(Identity { team: team.to_owned(), user: user.to_owned(), channel: channel.to_owned() })
}

fn thread(event: &Value) -> Option<Option<String>> {
    match &event["thread_ts"] {
        Value::Null => Some(None),
        Value::String(ts) => Some(Some(timestamp(ts)?)),
        _ => None,
    }
}

fn timestamp(value: &str) -> Option<String> {
    let (seconds, fraction) = value.split_once('.')?;
    if seconds.is_empty()
        || fraction.len() != 6
        || seconds.len() > 12
        || !seconds.bytes().chain(fraction.bytes()).all(|byte| byte.is_ascii_digit())
    {
        return None;
    }
    Some(value.to_owned())
}
