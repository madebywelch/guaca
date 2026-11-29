use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use crate::commands::{CommandError, Reply as Result};
use crate::db::StoreError;
use crate::domain::agent::Lifecycle;
use crate::domain::approval::{Approval, ApprovalState, Decision, ProtectedAction, Request};
use crate::domain::decision::{DecisionStatus, WorkDecision};
use crate::domain::now_ms;
use crate::runtime::{events::Activity, Runtime};

pub use crate::domain::ids::{AgentId, GroupId, MessageId, RunId};

pub const VERSION: u32 = 1;
pub const FEED_AGE_MS: i64 = 7 * 24 * 60 * 60 * 1000;
const KEY_BYTES: usize = 128;
const ANSWER_CHARS: usize = 4000;

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(transparent)]
pub struct ConversationId(pub String);

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Group {
    pub id: GroupId,
    pub name: String,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Agent {
    pub id: AgentId,
    pub group_id: GroupId,
    pub name: String,
    pub status: AgentStatus,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum AgentStatus {
    Idle,
    Working,
    Waiting,
    Paused,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Ask {
    pub id: String,
    pub kind: AskKind,
    pub agent_id: AgentId,
    pub run_id: Option<RunId>,
    pub conversation_id: Option<ConversationId>,
    pub text: String,
    pub context: Vec<String>,
    pub choices: Vec<String>,
    pub deadline: Option<i64>,
    pub updated_at: i64,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum AskKind {
    Question,
    Permission,
    Decision,
    Settings,
}

impl Ask {
    pub(crate) fn approval(approval: &Approval) -> Self {
        let (kind, choices) = match &approval.request {
            Request::Question { options } => (AskKind::Question, options.clone()),
            Request::Permission { action } => {
                let kind = if *action == ProtectedAction::ChangeSettings {
                    AskKind::Settings
                } else {
                    AskKind::Permission
                };
                (kind, vec!["Allow".into(), "Deny".into()])
            }
        };
        Self {
            id: approval.id.to_string(),
            kind,
            agent_id: approval.agent_id,
            run_id: Some(approval.run_id),
            conversation_id: None,
            text: approval.summary.clone(),
            context: approval
                .detail
                .iter()
                .map(|field| format!("{}: {}", field.label, field.value))
                .collect(),
            choices,
            deadline: approval.lapses_at,
            updated_at: approval.created_at,
        }
    }

    pub(crate) fn decision(ask: &WorkDecision, run_id: Option<RunId>) -> Self {
        Self {
            id: ask.id.to_string(),
            kind: AskKind::Decision,
            agent_id: ask.agent_id,
            run_id,
            conversation_id: None,
            text: ask.request.question.clone(),
            context: [&ask.request.context, &ask.request.recommendation, &ask.request.source]
                .into_iter()
                .filter(|line| !line.is_empty())
                .cloned()
                .collect(),
            choices: ask.request.options.clone(),
            deadline: ask.due_at,
            updated_at: ask.updated_at,
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Finished {
    pub run_id: RunId,
    pub agent_id: AgentId,
    pub status: crate::domain::outcome::Status,
    pub headline: String,
    pub finished_at: i64,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct State {
    pub operator_api: u32,
    pub groups: Vec<Group>,
    pub agents: Vec<Agent>,
    pub asks: Vec<Ask>,
    pub unseen_results: Vec<Finished>,
    pub cursor: u64,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Say {
    pub key: String,
    pub agent_id: AgentId,
    pub conversation_id: ConversationId,
    pub text: String,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Said {
    pub message_id: MessageId,
    pub run_id: RunId,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Answer {
    pub key: String,
    pub ask_id: String,
    pub updated_at: i64,
    pub conversation_id: Option<ConversationId>,
    pub response: Response,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "camelCase", rename_all_fields = "camelCase")]
pub enum Response {
    Choice { index: usize },
    Text { text: String },
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum Answered {
    Accepted,
    AlreadyAnswered,
    Lapsed,
    Changed,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Stop {
    pub key: String,
    pub run_id: RunId,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Seen {
    pub key: String,
    pub run_ids: Vec<RunId>,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Event {
    pub seq: u64,
    pub id: String,
    #[serde(flatten)]
    pub fact: Fact,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "camelCase", rename_all_fields = "camelCase")]
pub enum Fact {
    Reply {
        agent_id: AgentId,
        agent_name: String,
        run_id: RunId,
        conversation_id: Option<ConversationId>,
        cause: Option<MessageId>,
        text: String,
        has_files: bool,
    },
    Ask {
        change: AskChange,
    },
    Notify {
        items: Vec<Notice>,
        link: Option<String>,
        in_conversation: bool,
    },
    #[serde(other)]
    Unknown,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "status", rename_all = "camelCase", rename_all_fields = "camelCase")]
pub enum AskChange {
    Opened { ask: Ask },
    Closed { ask_id: String, resolution: Answered },
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Notice {
    pub kind: NoticeKind,
    pub run_id: Option<RunId>,
    pub ask_id: Option<String>,
    pub conversation_id: Option<ConversationId>,
    pub title: String,
    pub text: String,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum NoticeKind {
    Ask,
    Stuck,
    Finished,
    Failed,
    Reminder,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "status", rename_all = "camelCase", rename_all_fields = "camelCase")]
pub enum Feed {
    Events { events: Vec<Event>, cursor: u64 },
    Expired { cursor: u64 },
}

pub(crate) struct DecisionRoute<'a> {
    pub expected_updated_at: Option<i64>,
    pub conversation: Option<&'a ConversationId>,
}

pub(crate) struct SendKey<'a> {
    pub key: &'a str,
    pub fingerprint: &'a str,
    pub conversation: Option<&'a ConversationId>,
}

#[derive(Clone)]
pub struct Operator(Runtime);

impl Operator {
    pub fn new(runtime: Runtime) -> Self {
        Self(runtime)
    }

    pub fn state(&self) -> Result<State> {
        let store = self.0.store();
        let cursor = store.operator_cursor()?;
        let groups =
            store.list_groups()?.into_iter().map(|g| Group { id: g.id, name: g.name }).collect();
        let activity = self.0.activity_snapshot();
        let agents = store
            .list_agents()?
            .into_iter()
            .map(|agent| {
                let status = if agent.lifecycle == Lifecycle::Paused {
                    AgentStatus::Paused
                } else {
                    match activity.get(&agent.id).unwrap_or(&Activity::Idle) {
                        Activity::Idle => AgentStatus::Idle,
                        Activity::Paused => AgentStatus::Paused,
                        Activity::Thinking | Activity::Queued { .. } => AgentStatus::Working,
                        Activity::AwaitingApproval => AgentStatus::Waiting,
                    }
                };
                Agent { id: agent.id, group_id: agent.group_id, name: agent.name, status }
            })
            .collect();
        let mut asks: Vec<_> = store
            .pending_approvals(u32::MAX)?
            .into_iter()
            .map(|approval| Ask::approval(&approval.lapsing_after(self.0.approval_window())))
            .collect();
        for decision in
            store.decisions(None)?.into_iter().filter(|d| d.status == DecisionStatus::Pending)
        {
            asks.push(Ask::decision(&decision, store.operator_decision_run(decision.id)?));
        }
        for ask in &mut asks {
            if let Some(run) = ask.run_id {
                ask.conversation_id = store.operator_conversation(run)?;
            }
        }
        let unseen_results = store
            .outcomes(None, None, true, u32::MAX)?
            .into_iter()
            .map(|result| Finished {
                run_id: result.run_id,
                agent_id: result.agent_id,
                status: result.status,
                headline: result.headline,
                finished_at: result.finished_at,
            })
            .collect();
        Ok(State { operator_api: VERSION, groups, agents, asks, unseen_results, cursor })
    }

    pub fn say(&self, command: Say) -> Result<Said> {
        validate_key(&command.key)?;
        validate_key(&command.conversation_id.0)?;
        let text = command.text.trim();
        if text.is_empty() {
            return Err(CommandError::new("validation", "Write a message first."));
        }
        let fingerprint = format!(
            "{:x}",
            Sha256::digest(
                serde_json::to_vec(&(command.agent_id, &command.conversation_id, text,))
                    .expect("message fields serialize")
            )
        );
        let store = self.0.store();
        let (message_id, run_id) = match store.operator_send_receipt(&command.key, &fingerprint)? {
            Some(receipt) => receipt,
            None => self.0.send_from_human_in(
                command.agent_id,
                text,
                Vec::new(),
                SendKey {
                    key: &command.key,
                    fingerprint: &fingerprint,
                    conversation: Some(&command.conversation_id),
                },
            )?,
        };
        Ok(Said { message_id, run_id })
    }

    pub fn answer(&self, command: Answer) -> Result<Answered> {
        validate_key(&command.key)?;
        self.bind("answer", &command.key, &command)?;
        if let Some(conversation) = &command.conversation_id {
            validate_key(&conversation.0)?;
        }
        let store = self.0.store();
        let id = command.ask_id.parse().map_err(|_| invalid_answer())?;
        if let Some(approval) = store.get_approval(id)? {
            return match approval.state {
                ApprovalState::Expired => Ok(Answered::Lapsed),
                ApprovalState::Pending => {
                    let approval = approval.lapsing_after(self.0.approval_window());
                    if approval.lapses_at.is_some_and(|deadline| deadline <= now_ms()) {
                        return Ok(Answered::Lapsed);
                    }
                    let ask = Ask::approval(&approval);
                    if ask.updated_at != command.updated_at {
                        return Ok(Answered::Changed);
                    }
                    let answer = response(&ask, &command.response)?;
                    let result = if approval.request.action().is_some() {
                        let verdict = match answer {
                            "Allow" if matches!(command.response, Response::Choice { .. }) => {
                                Decision::Allow
                            }
                            "Deny" if matches!(command.response, Response::Choice { .. }) => {
                                Decision::Deny
                            }
                            _ => return Err(invalid_answer()),
                        };
                        self.0.decide_approval_before(id, verdict, approval.lapses_at)
                    } else {
                        self.0.answer_question_before(id, answer, approval.lapses_at)
                    };
                    match result {
                        Ok(_) => Ok(Answered::Accepted),
                        Err(crate::runtime::RuntimeError::Store(StoreError::ApprovalSettled {
                            state,
                        })) => Ok(if state == ApprovalState::Expired {
                            Answered::Lapsed
                        } else {
                            Answered::AlreadyAnswered
                        }),
                        Err(error) => Err(error.into()),
                    }
                }
                _ => Ok(Answered::AlreadyAnswered),
            };
        }
        let id = command.ask_id.parse().map_err(|_| invalid_answer())?;
        let Some(decision) = store.operator_decision(id)? else {
            return Ok(Answered::AlreadyAnswered);
        };
        if decision.status != DecisionStatus::Pending {
            return Ok(Answered::AlreadyAnswered);
        }
        if decision.updated_at != command.updated_at {
            return Ok(Answered::Changed);
        }
        let ask = Ask::decision(&decision, None);
        let answer = response(&ask, &command.response)?;
        match self.0.answer_decision_in(
            id,
            answer,
            false,
            DecisionRoute {
                expected_updated_at: Some(command.updated_at),
                conversation: command.conversation_id.as_ref(),
            },
        ) {
            Ok(_) => Ok(Answered::Accepted),
            Err(error) => match store.operator_decision(id)? {
                Some(current) if current.status != DecisionStatus::Pending => {
                    Ok(Answered::AlreadyAnswered)
                }
                Some(current) if current.updated_at != command.updated_at => Ok(Answered::Changed),
                _ => Err(error.into()),
            },
        }
    }

    pub fn stop(&self, command: Stop) -> Result<bool> {
        validate_key(&command.key)?;
        self.bind("stop", &command.key, &command)?;
        Ok(self.0.stop_run(command.run_id))
    }

    pub fn seen(&self, command: Seen) -> Result<Vec<RunId>> {
        validate_key(&command.key)?;
        self.bind("seen", &command.key, &command)?;
        Ok(self.0.mark_outcomes_seen(Some(&command.run_ids), None)?)
    }

    fn bind(&self, operation: &str, key: &str, command: &impl Serialize) -> Result<()> {
        let bytes = serde_json::to_vec(command).expect("operator commands serialize");
        let hash = format!("{:x}", Sha256::digest(bytes));
        if !self.0.store().bind_operator_key(operation, key, &hash)? {
            return Err(CommandError::new(
                "validation",
                "This key was already used for a different command.",
            ));
        }
        Ok(())
    }

    pub fn feed(&self, after: u64) -> Result<Feed> {
        Ok(self.0.store().operator_feed(after, now_ms())?)
    }

    pub fn interface_links(&self) -> InterfaceLinks {
        InterfaceLinks(self.0.store().clone())
    }
}

#[derive(Clone)]
pub struct InterfaceLinks(crate::db::Store);

impl InterfaceLinks {
    pub fn list(&self, scope: &str) -> Result<Vec<(String, String)>> {
        Ok(self.0.interface_links(scope)?)
    }

    pub fn stage(&self, scope: &str, key: &str, value: &str) -> Result<()> {
        Ok(self.0.stage_interface_link(scope, key, value)?)
    }

    pub fn forget(&self, scope: &str, key: &str) -> Result<()> {
        Ok(self.0.forget_interface_link(scope, key)?)
    }

    pub fn link(&self, scope: &str, key: &str) -> Result<Option<String>> {
        Ok(self.0.interface_link(scope, key)?)
    }

    pub fn remember(&self, scope: &str, key: &str, value: &str) -> Result<()> {
        Ok(self.0.remember_interface_link(scope, key, value)?)
    }
}

fn validate_key(key: &str) -> Result<()> {
    if key.is_empty() || key.len() > KEY_BYTES {
        return Err(CommandError::new("validation", "Use a key of 1 to 128 bytes."));
    }
    Ok(())
}

fn invalid_answer() -> CommandError {
    CommandError::new("validation", "Choose an answer from the question or write a reply.")
}

fn response<'a>(ask: &'a Ask, response: &'a Response) -> Result<&'a str> {
    match response {
        Response::Choice { index } => {
            ask.choices.get(*index).map(String::as_str).ok_or_else(invalid_answer)
        }
        Response::Text { text } => {
            let answer = text.trim();
            if answer.is_empty() || answer.chars().count() > ANSWER_CHARS {
                return Err(invalid_answer());
            }
            Ok(answer)
        }
    }
}
