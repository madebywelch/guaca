use rusqlite::{params, Connection, OptionalExtension};

use super::{Store, StoreError};
use crate::domain::decision::DecisionStatus;
use crate::domain::envelope::{Envelope, Part, Participant};
use crate::domain::now_ms;
use crate::domain::outbox::Kind;
use crate::operator::{
    Answered, Ask, AskChange, ConversationId, Event, Fact, Feed, Notice, NoticeKind, RunId,
    FEED_AGE_MS,
};

const PAGE: u32 = 100;
const RUN_CONVERSATION: &str = "operator.run";

fn malformed(error: impl ToString) -> StoreError {
    StoreError::Corrupt(error.to_string())
}

pub(super) fn write(conn: &Connection, id: &str, fact: Fact) -> Result<(), StoreError> {
    let kind = match fact {
        Fact::Reply { .. } => "reply",
        Fact::Ask { .. } => "ask",
        Fact::Notify { .. } => "notify",
        Fact::Unknown => return Ok(()),
    };
    let body = serde_json::to_string(&fact).map_err(malformed)?;
    let now = now_ms();
    conn.execute(
        "INSERT INTO operator_feed (key,kind,body,created_at)
         SELECT ?1,?2,?3,?4 WHERE NOT EXISTS (SELECT 1 FROM operator_feed WHERE key=?1)",
        params![id, kind, body, now],
    )?;
    Ok(())
}

pub(super) fn remember(
    conn: &Connection,
    scope: &str,
    key: &str,
    value: &str,
) -> Result<(), StoreError> {
    conn.execute(
        "INSERT INTO interface_links (scope,key,value) VALUES (?1,?2,?3)
         ON CONFLICT (scope,key) DO UPDATE SET value=excluded.value WHERE value<>excluded.value",
        params![scope, key, value],
    )?;
    Ok(())
}

fn link(conn: &Connection, scope: &str, key: &str) -> Result<Option<String>, StoreError> {
    Ok(conn
        .query_row(
            "SELECT value FROM interface_links WHERE scope=?1 AND key=?2",
            params![scope, key],
            |row| row.get(0),
        )
        .optional()?)
}

pub(super) fn route(
    conn: &Connection,
    run: RunId,
    destination: &ConversationId,
) -> Result<(), StoreError> {
    remember(conn, RUN_CONVERSATION, &run.to_string(), &destination.0)
}

fn conversation(
    conn: &Connection,
    run: Option<RunId>,
) -> Result<Option<ConversationId>, StoreError> {
    let Some(run) = run else { return Ok(None) };
    Ok(link(conn, RUN_CONVERSATION, &run.to_string())?.map(ConversationId))
}

pub(super) fn reply(conn: &Connection, envelope: &Envelope) -> Result<(), StoreError> {
    let (Participant::Agent { id }, Participant::Human) = (envelope.from, envelope.to) else {
        return Ok(());
    };
    let text = envelope
        .parts
        .iter()
        .filter_map(|part| match part {
            Part::Text { text } => Some(text.as_str()),
            _ => None,
        })
        .collect::<Vec<_>>()
        .join("\n\n");
    let has_files = envelope.parts.iter().any(|part| matches!(part, Part::File(_)));
    if text.trim().is_empty() && !has_files {
        return Ok(());
    }
    let agent_name = conn
        .query_row("SELECT name FROM agents WHERE id=?1", [id.to_string()], |row| row.get(0))
        .optional()?
        .unwrap_or_else(|| "Guaca".into());
    let routed = conversation(conn, Some(envelope.run_id))?;
    let owner = if routed.is_some() {
        conn.query_row(
            "SELECT to_agent FROM messages WHERE run_id=?1
             ORDER BY created_at,rowid LIMIT 1",
            [envelope.run_id.to_string()],
            |row| row.get::<_, Option<String>>(0),
        )
        .optional()?
        .flatten()
    } else {
        None
    };
    let conversation_id = routed.filter(|_| owner.as_deref() == Some(&id.to_string()));
    write(
        conn,
        &format!("reply:{}", envelope.id),
        Fact::Reply {
            agent_id: id,
            agent_name,
            run_id: envelope.run_id,
            conversation_id,
            cause: envelope.cause,
            text,
            has_files,
        },
    )
}

pub(super) fn opened(conn: &Connection, mut ask: Ask) -> Result<(), StoreError> {
    ask.conversation_id = conversation(conn, ask.run_id)?;
    write(
        conn,
        &format!("ask:{}:{}", ask.id, ask.updated_at),
        Fact::Ask { change: AskChange::Opened { ask } },
    )
}

pub(super) fn closed(conn: &Connection, id: &str, resolution: Answered) -> Result<(), StoreError> {
    write(
        conn,
        &format!("closed:{id}"),
        Fact::Ask { change: AskChange::Closed { ask_id: id.into(), resolution } },
    )
}

pub(super) fn decision_change(
    conn: &Connection,
    decision: &crate::domain::decision::WorkDecision,
    filed_run: Option<RunId>,
) -> Result<(), StoreError> {
    if decision.status == DecisionStatus::Pending {
        opened(conn, Ask::decision(decision, filed_run))
    } else {
        closed(conn, &decision.id.to_string(), Answered::AlreadyAnswered)
    }
}

pub(super) fn interrupted(conn: &Connection, run: RunId) -> Result<(), StoreError> {
    let Some(conversation_id) = conversation(conn, Some(run))? else { return Ok(()) };
    let headline: Option<String> = conn
        .query_row(
            "SELECT headline FROM outcomes WHERE run_id=?1 AND status='interrupted'",
            [run.to_string()],
            |row| row.get(0),
        )
        .optional()?;
    if let Some(text) = headline {
        let item = Notice {
            kind: NoticeKind::Failed,
            run_id: Some(run),
            ask_id: None,
            conversation_id: Some(conversation_id),
            title: "Work was interrupted".into(),
            text,
        };
        write(
            conn,
            &format!("thread:outcome:{run}"),
            Fact::Notify { items: vec![item], link: None, in_conversation: true },
        )?;
    }
    Ok(())
}

pub(super) fn thread_notice(
    conn: &Connection,
    draft: &crate::domain::outbox::Draft,
    link: Option<String>,
) -> Result<(), StoreError> {
    let Some(conversation_id) = conversation(conn, draft.run_id)? else { return Ok(()) };
    let kind = match draft.kind {
        Kind::Failure => NoticeKind::Failed,
        Kind::NeedsYou => NoticeKind::Stuck,
        _ => return Ok(()),
    };
    let item = Notice {
        kind,
        run_id: draft.run_id,
        ask_id: None,
        conversation_id: Some(conversation_id),
        title: draft.title.clone(),
        text: draft.body.clone(),
    };
    write(
        conn,
        &format!("thread:{}", draft.dedup_key),
        Fact::Notify { items: vec![item], link, in_conversation: true },
    )
}

pub(super) fn attention(
    conn: &Connection,
    id: &str,
    carried: &[String],
    link: &str,
) -> Result<(), StoreError> {
    let mut items = Vec::new();
    for key in std::iter::once(id).chain(carried.iter().map(String::as_str)) {
        let row = conn
            .query_row(
                "SELECT kind,run_id,ref_id,title,body,
                EXISTS (SELECT 1 FROM approvals WHERE id=outbox.ref_id AND action='changeSettings'),
                EXISTS (SELECT 1 FROM escalations WHERE id=outbox.ref_id)
             FROM outbox WHERE id=?1 AND status='pending'",
                [key],
                |row| {
                    Ok((
                        row.get::<_, String>(0)?,
                        row.get::<_, Option<String>>(1)?,
                        row.get::<_, Option<String>>(2)?,
                        row.get(3)?,
                        row.get(4)?,
                        row.get::<_, bool>(5)?,
                        row.get::<_, bool>(6)?,
                    ))
                },
            )
            .optional()?;
        let Some((kind, run, reference, title, text, settings, escalation)) = row else { continue };
        if settings {
            continue;
        }
        let run_id = run.map(|id| id.parse()).transpose().map_err(malformed)?;
        let kind = match (Kind::parse(&kind), reference.as_ref()) {
            (Some(Kind::NeedsYou), Some(_)) if escalation => NoticeKind::Stuck,
            (Some(Kind::NeedsYou), _) => NoticeKind::Ask,
            (Some(Kind::Outcome), _) => NoticeKind::Finished,
            (Some(Kind::Failure), _) => NoticeKind::Failed,
            (Some(Kind::Reminder), _) => NoticeKind::Reminder,
            (None, _) => continue,
        };
        items.push(Notice {
            kind,
            run_id,
            ask_id: reference.filter(|_| kind == NoticeKind::Ask),
            conversation_id: conversation(conn, run_id)?,
            title,
            text,
        });
    }
    if !items.is_empty() {
        let link = (!link.is_empty()).then(|| link.to_owned());
        write(conn, &format!("notify:{id}"), Fact::Notify { items, link, in_conversation: false })?;
    }
    Ok(())
}

fn cursor(conn: &Connection) -> Result<u64, StoreError> {
    Ok(conn
        .query_row("SELECT seq FROM sqlite_sequence WHERE name='operator_feed'", [], |row| {
            row.get(0)
        })
        .optional()?
        .unwrap_or(0))
}

impl Store {
    pub(crate) fn bind_operator_key(
        &self,
        operation: &str,
        key: &str,
        fingerprint: &str,
    ) -> Result<bool, StoreError> {
        let conn = self.conn()?;
        let scope = format!("operator.command.{operation}");
        let changed = conn.execute(
            "INSERT INTO interface_links (scope,key,value) VALUES (?1,?2,?3)
             ON CONFLICT (scope,key) DO NOTHING",
            params![scope, key, fingerprint],
        )?;
        Ok(changed > 0 || link(&conn, &scope, key)?.as_deref() == Some(fingerprint))
    }

    pub(crate) fn operator_can_share_turn(
        &self,
        first: RunId,
        second: RunId,
    ) -> Result<bool, StoreError> {
        Ok(self.conn()?.query_row(
            "SELECT NOT EXISTS (SELECT 1 FROM interface_links
                                 WHERE scope=?1 AND key IN (?2,?3))",
            params![RUN_CONVERSATION, first.to_string(), second.to_string()],
            |row| row.get(0),
        )?)
    }

    pub fn operator_cursor(&self) -> Result<u64, StoreError> {
        let conn = self.conn()?;
        cursor(&conn)
    }

    pub fn operator_feed(&self, after: u64, now: i64) -> Result<Feed, StoreError> {
        let mut conn = self.conn()?;
        let tx = conn.transaction()?;
        let head = cursor(&tx)?;
        let expired_through: u64 = tx.query_row(
            "SELECT coalesce(max(seq), 0) FROM operator_feed WHERE created_at<=?1",
            [now.saturating_sub(FEED_AGE_MS)],
            |row| row.get(0),
        )?;
        let first: u64 =
            tx.query_row("SELECT coalesce(min(seq), ?1+1) FROM operator_feed", [head], |row| {
                row.get(0)
            })?;
        if after > head || after < expired_through || after < first.saturating_sub(1) {
            return Ok(Feed::Expired { cursor: head });
        }
        let mut stmt = tx
            .prepare("SELECT seq,key,body FROM operator_feed WHERE seq>?1 ORDER BY seq LIMIT ?2")?;
        let events = stmt
            .query_map(params![after, PAGE], |row| {
                Ok((row.get(0)?, row.get(1)?, row.get::<_, String>(2)?))
            })?
            .map(|row| {
                let (seq, id, body) = row?;
                let fact = serde_json::from_str(&body).map_err(malformed)?;
                Ok(Event { seq, id, fact })
            })
            .collect::<Result<Vec<_>, StoreError>>()?;
        let cursor = events.last().map_or(head, |event| event.seq);
        Ok(Feed::Events { events, cursor })
    }

    pub(crate) fn prune_operator_feed(&self, now: i64) -> Result<(), StoreError> {
        self.conn()?.execute(
            "DELETE FROM operator_feed WHERE seq <= (
                 SELECT max(seq) FROM operator_feed WHERE created_at<=?1
             )",
            [now.saturating_sub(FEED_AGE_MS)],
        )?;
        Ok(())
    }

    pub(crate) fn operator_conversation(
        &self,
        run: RunId,
    ) -> Result<Option<ConversationId>, StoreError> {
        let conn = self.conn()?;
        conversation(&conn, Some(run))
    }

    pub(crate) fn interface_link(
        &self,
        scope: &str,
        key: &str,
    ) -> Result<Option<String>, StoreError> {
        let conn = self.conn()?;
        link(&conn, scope, key)
    }

    pub(crate) fn interface_links(&self, scope: &str) -> Result<Vec<(String, String)>, StoreError> {
        let conn = self.conn()?;
        let mut stmt =
            conn.prepare("SELECT key,value FROM interface_links WHERE scope=?1 ORDER BY key")?;
        let rows = stmt.query_map([scope], |row| Ok((row.get(0)?, row.get(1)?)))?;
        Ok(rows.collect::<Result<_, _>>()?)
    }

    pub(crate) fn forget_interface_link(&self, scope: &str, key: &str) -> Result<(), StoreError> {
        self.conn()?.execute(
            "DELETE FROM interface_links WHERE scope=?1 AND key=?2",
            params![scope, key],
        )?;
        Ok(())
    }

    pub(crate) fn stage_interface_link(
        &self,
        scope: &str,
        key: &str,
        value: &str,
    ) -> Result<(), StoreError> {
        self.conn()?.execute(
            "INSERT INTO interface_links (scope,key,value) VALUES (?1,?2,?3) ON CONFLICT (scope,key) DO NOTHING",
            params![scope, key, value],
        )?;
        Ok(())
    }

    pub(crate) fn remember_interface_link(
        &self,
        scope: &str,
        key: &str,
        value: &str,
    ) -> Result<(), StoreError> {
        let conn = self.conn()?;
        remember(&conn, scope, key, value)
    }
}

pub(super) fn expire_open_asks(tx: &rusqlite::Transaction<'_>) -> Result<(), StoreError> {
    let ids: Vec<String> = {
        let mut stmt = tx.prepare("SELECT id FROM approvals WHERE state='pending'")?;
        let rows = stmt.query_map([], |row| row.get(0))?;
        rows.collect::<Result<_, _>>()?
    };
    for id in ids {
        closed(tx, &id, Answered::Lapsed)?;
    }
    Ok(())
}
