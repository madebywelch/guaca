use rusqlite::{params, OptionalExtension, Row, TransactionBehavior};

use super::{RunGuard, Store, StoreError};
use crate::domain::approval::{ALLOW, GRANT_LIFETIME_MS};
use crate::domain::decision::{
    next_briefing, next_reminder, DecisionRequest, DecisionStatus, WorkDecision,
};
use crate::domain::envelope::{Envelope, Intent, Part, Participant, Trust};
use crate::domain::ids::{AgentId, ApprovalId, DecisionId, GroupId, MessageId, RunId};

const COLUMNS: &str = "d.id,d.agent_id,d.group_id,d.topic,d.request,d.status,d.answer,d.outcome,d.created_at,d.updated_at,d.due_at,d.remind_at,d.snoozed_until,d.delivery_run,d.interrupted";
fn invalid(message: impl Into<String>) -> StoreError {
    StoreError::Decision(message.into())
}
fn row(row: &Row<'_>) -> rusqlite::Result<WorkDecision> {
    let raw: String = row.get(4)?;
    let request = serde_json::from_str::<serde_json::Value>(&raw).map_err(|err| {
        rusqlite::Error::FromSqlConversionFailure(4, rusqlite::types::Type::Text, Box::new(err))
    })?;
    let value = serde_json::json!({
        "id": row.get::<_, String>(0)?, "agentId": row.get::<_, String>(1)?,
        "groupId": row.get::<_, String>(2)?, "topic": row.get::<_, String>(3)?,
        "request": request, "status": row.get::<_, String>(5)?,
        "answer": row.get::<_, Option<String>>(6)?, "outcome": row.get::<_, Option<String>>(7)?,
        "createdAt": row.get::<_, i64>(8)?, "updatedAt": row.get::<_, i64>(9)?,
        "dueAt": row.get::<_, Option<i64>>(10)?, "remindAt": row.get::<_, i64>(11)?,
        "snoozedUntil": row.get::<_, Option<i64>>(12)?, "deliveryRun": row.get::<_, Option<String>>(13)?,
        "interrupted": row.get::<_, bool>(14)?
    });
    serde_json::from_value(value).map_err(|err| {
        rusqlite::Error::FromSqlConversionFailure(4, rusqlite::types::Type::Text, Box::new(err))
    })
}
fn one(conn: &rusqlite::Connection, id: DecisionId) -> Result<WorkDecision, StoreError> {
    conn.query_row(
        &format!("SELECT {COLUMNS} FROM decisions d WHERE d.id=?1"),
        [id.to_string()],
        row,
    )
    .optional()?
    .ok_or_else(|| invalid("Question not found. Refresh For you."))
}

fn filed_run(conn: &rusqlite::Connection, id: DecisionId) -> Result<Option<RunId>, StoreError> {
    let run: Option<String> =
        conn.query_row("SELECT filed_run FROM decisions WHERE id=?1", [id.to_string()], |row| {
            row.get(0)
        })?;
    run.map(|raw| raw.parse().map_err(|_| invalid("Invalid stored run id."))).transpose()
}

impl Store {
    pub fn decisions(&self, agent: Option<AgentId>) -> Result<Vec<WorkDecision>, StoreError> {
        let conn = self.conn()?;
        let mut stmt = conn.prepare(&format!("SELECT {COLUMNS} FROM decisions d JOIN agents a ON a.id=d.agent_id
            WHERE a.lifecycle<>'terminated' AND (?1 IS NULL OR d.agent_id=?1)
            AND (d.status IN ('pending','answered') OR d.id IN
                (SELECT id FROM decisions WHERE status IN ('completed','withdrawn') ORDER BY updated_at DESC LIMIT 100))
            ORDER BY d.created_at,d.id"))?;
        let results = stmt
            .query_map([agent.map(|id| id.to_string())], row)?
            .collect::<Result<Vec<_>, _>>()?;
        Ok(results)
    }

    pub(crate) fn operator_decision(
        &self,
        id: DecisionId,
    ) -> Result<Option<WorkDecision>, StoreError> {
        let conn = self.conn()?;
        Ok(conn
            .query_row(
                &format!("SELECT {COLUMNS} FROM decisions d WHERE d.id=?1"),
                [id.to_string()],
                row,
            )
            .optional()?)
    }

    pub(crate) fn operator_decision_run(
        &self,
        id: DecisionId,
    ) -> Result<Option<RunId>, StoreError> {
        let conn = self.conn()?;
        filed_run(&conn, id)
    }

    pub fn request_decision(
        &self,
        agent: AgentId,
        group: GroupId,
        topic: &str,
        request: DecisionRequest,
        due: Option<i64>,
        now: i64,
    ) -> Result<WorkDecision, StoreError> {
        self.file_decision(agent, group, topic, request, due, None, now)
    }

    #[allow(clippy::too_many_arguments)]
    pub fn file_decision(
        &self,
        agent: AgentId,
        group: GroupId,
        topic: &str,
        request: DecisionRequest,
        due: Option<i64>,
        run: Option<RunId>,
        now: i64,
    ) -> Result<WorkDecision, StoreError> {
        let mut conn = self.conn()?;
        let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
        let result = file_in(&tx, agent, group, topic, request, due, run, now)?;
        tx.commit()?;
        Ok(result)
    }

    pub fn lapse_approval(
        &self,
        id: ApprovalId,
        fingerprint: Option<&str>,
        now: i64,
    ) -> Result<Option<WorkDecision>, StoreError> {
        let approval = self.get_approval(id)?.ok_or(StoreError::ApprovalNotFound(id))?;
        let mut conn = self.conn()?;
        let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
        let changed = tx.execute(
            "UPDATE approvals SET state='expired', decided_at=?2 WHERE id=?1 AND state='pending'",
            params![id.to_string(), now],
        )?;
        if changed == 0 {
            return Ok(None);
        }
        super::outbox::withdraw_ref(&tx, &id.to_string())?;
        super::operator::closed(&tx, &id.to_string(), crate::operator::Answered::Lapsed)?;
        let filed = file_in(
            &tx,
            approval.agent_id,
            approval.group_id,
            &format!("approval:{id}"),
            approval.as_decision(),
            None,
            Some(approval.run_id),
            now,
        )?;
        tx.execute(
            "UPDATE decisions SET origin='approval', origin_ref=?2 WHERE id=?1",
            params![filed.id.to_string(), id.to_string()],
        )?;
        if let Some(fingerprint) = fingerprint {
            tx.execute(
                "INSERT INTO permission_grants (decision_id,agent_id,fingerprint) VALUES (?1,?2,?3)",
                params![filed.id.to_string(), approval.agent_id.to_string(), fingerprint],
            )?;
        }
        tx.commit()?;
        Ok(Some(filed))
    }

    pub fn decision_origin(&self, id: DecisionId) -> Result<Option<ApprovalId>, StoreError> {
        let origin: Option<Option<String>> = self
            .conn()?
            .query_row(
                "SELECT origin_ref FROM decisions WHERE id=?1 AND origin='approval'",
                [id.to_string()],
                |r| r.get(0),
            )
            .optional()?;
        Ok(origin.flatten().and_then(|raw| raw.parse().ok()))
    }

    pub fn take_grant(
        &self,
        agent: AgentId,
        fingerprint: &str,
        now: i64,
    ) -> Result<bool, StoreError> {
        let taken = self.conn()?.execute(
            "UPDATE permission_grants SET used_at=?3 WHERE decision_id=(
                SELECT decision_id FROM permission_grants
                 WHERE agent_id=?1 AND fingerprint=?2 AND granted_at IS NOT NULL
                   AND used_at IS NULL AND expires_at>?3
                 ORDER BY granted_at, decision_id LIMIT 1)",
            params![agent.to_string(), fingerprint, now],
        )?;
        Ok(taken > 0)
    }
}

#[allow(clippy::too_many_arguments)]
fn file_in(
    tx: &rusqlite::Transaction<'_>,
    agent: AgentId,
    group: GroupId,
    topic: &str,
    request: DecisionRequest,
    due: Option<i64>,
    run: Option<RunId>,
    now: i64,
) -> Result<WorkDecision, StoreError> {
    let topic = topic.trim();
    if topic.is_empty() || topic.chars().count() > 200 {
        return Err(invalid("Give this decision a stable topic of 1 to 200 characters, such as an email thread reference."));
    }
    let request = request.validate().map_err(invalid)?;
    let encoded = serde_json::to_string(&request).map_err(|err| invalid(err.to_string()))?;
    let live: bool = tx.query_row("SELECT EXISTS(SELECT 1 FROM agents WHERE id=?1 AND group_id=?2 AND lifecycle<>'terminated')", params![agent.to_string(), group.to_string()], |r| r.get(0))?;
    if !live {
        return Err(invalid("This agent is no longer available in this group."));
    }
    let existing: Option<String> = tx
        .query_row(
            "SELECT id FROM decisions WHERE agent_id=?1 AND topic=?2",
            params![agent.to_string(), topic],
            |r| r.get(0),
        )
        .optional()?;
    let id = if let Some(id) = existing {
        let id: DecisionId = id.parse().map_err(|_| invalid("Invalid stored decision id"))?;
        let previous = one(tx, id)?;
        if previous.status == DecisionStatus::Pending
            && (previous.request != request || previous.due_at != due)
        {
            tx.execute("UPDATE decisions SET request=?2,due_at=?3,updated_at=MAX(updated_at+1,?4),remind_at=CASE WHEN snoozed_until>?4 THEN remind_at ELSE MIN(remind_at,?5) END WHERE id=?1", params![id.to_string(),encoded,due,now,if due.is_some_and(|at| at <= now + 60 * 60 * 1000) { now } else { next_reminder(now,due) }])?;
        }
        id
    } else {
        let count: i64 = tx.query_row(
            "SELECT count(*) FROM decisions WHERE agent_id=?1 AND status IN ('pending','answered')",
            [agent.to_string()],
            |r| r.get(0),
        )?;
        if count >= 100 {
            return Err(invalid("You already have 100 open decisions. Review and withdraw obsolete items before adding another."));
        }
        let id = DecisionId::new();
        let reminder = if due.is_some_and(|at| at <= now + 60 * 60 * 1000) {
            now
        } else {
            next_reminder(now, due)
        };
        tx.execute("INSERT INTO decisions(id,agent_id,group_id,topic,request,status,created_at,updated_at,due_at,remind_at) VALUES(?1,?2,?3,?4,?5,'pending',?6,?6,?7,?8)", params![id.to_string(),agent.to_string(),group.to_string(),topic,encoded,now,due,reminder])?;
        id
    };
    if let Some(run) = run {
        tx.execute(
                "UPDATE decisions SET filed_run=?2 WHERE id=?1 AND status='pending' AND filed_run IS NULL",
                params![id.to_string(), run.to_string()],
            )?;
    }
    let result = one(tx, id)?;
    if result.status == DecisionStatus::Pending {
        super::operator::decision_change(tx, &result, filed_run(tx, id)?)?;
    }
    Ok(result)
}

fn deliver_in(
    tx: &rusqlite::Transaction<'_>,
    decision: &WorkDecision,
    answer: &str,
    parts: Vec<Part>,
    cause: Option<MessageId>,
    now: i64,
) -> Result<Envelope, StoreError> {
    let live: bool = tx.query_row(
        "SELECT EXISTS(SELECT 1 FROM agents WHERE id=?1 AND lifecycle<>'terminated')",
        [decision.agent_id.to_string()],
        |r| r.get(0),
    )?;
    if !live {
        return Err(invalid(
            "The agent that asked this question was deleted. Restore it before answering.",
        ));
    }
    let message = Envelope {
        id: MessageId::new(),
        run_id: RunId::new(),
        channel_id: decision.agent_id,
        from: Participant::System,
        to: Participant::Agent { id: decision.agent_id },
        parts,
        trust: Trust::System,
        hop: 0,
        expects_reply: true,
        intent: Intent::Work,
        cause,
        created_at: now,
    };
    Store::insert_message(tx, &message)?;
    tx.execute(
        "INSERT INTO pending_runs(run_id,message_id) VALUES(?1,?2)",
        params![message.run_id.to_string(), message.id.to_string()],
    )?;
    tx.execute("UPDATE decisions SET status='answered',answer=?2,updated_at=?3,snoozed_until=NULL,remind_at=?4,delivery_run=?5,interrupted=0 WHERE id=?1", params![decision.id.to_string(),answer,now,next_briefing(now),message.run_id.to_string()])?;
    Ok(message)
}

impl Store {
    pub fn answer_decision<T>(
        &self,
        _runs: &RunGuard<'_, T>,
        id: DecisionId,
        answer: &str,
        resume: bool,
        expected_updated_at: Option<i64>,
        now: i64,
    ) -> Result<(WorkDecision, Envelope), StoreError> {
        self.answer_decision_in(
            _runs,
            id,
            answer,
            resume,
            crate::operator::DecisionRoute { expected_updated_at, conversation: None },
            now,
        )
    }

    pub(crate) fn answer_decision_in<T>(
        &self,
        _runs: &RunGuard<'_, T>,
        id: DecisionId,
        answer: &str,
        resume: bool,
        route: crate::operator::DecisionRoute<'_>,
        now: i64,
    ) -> Result<(WorkDecision, Envelope), StoreError> {
        let mut conn = self.conn()?;
        let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
        let decision = one(&tx, id)?;
        if route.expected_updated_at.is_some_and(|stamp| stamp != decision.updated_at) {
            return Err(invalid("This question changed while you were reading it. Review it again before answering."));
        }
        let answer = if resume {
            if decision.status != DecisionStatus::Answered || !decision.interrupted {
                return Err(invalid("Only work interrupted after your answer can be resumed."));
            }
            decision.answer.as_deref().unwrap_or_default()
        } else {
            if decision.status != DecisionStatus::Pending {
                return Err(invalid(
                    "This question was already answered or withdrawn. Refresh For you.",
                ));
            }
            answer.trim()
        };
        if answer.is_empty() || answer.chars().count() > 4000 {
            return Err(invalid("An answer must contain 1 to 4000 characters."));
        }
        let mut parts = vec![Part::Decision {
            id,
            request: decision.request.clone(),
            answer: answer.to_string(),
            resumed: resume,
        }];
        if !resume && answer == ALLOW {
            let expires = now.saturating_add(GRANT_LIFETIME_MS);
            let granted = tx.execute(
                "UPDATE permission_grants SET granted_at=?2, expires_at=?3
                  WHERE decision_id=?1 AND granted_at IS NULL",
                params![id.to_string(), now, expires],
            )?;
            if granted > 0 {
                parts.push(Part::text(crate::domain::decision::allowance(expires)));
            }
        }
        let answer = answer.to_string();
        let message = deliver_in(&tx, &decision, &answer, parts, None, now)?;
        if let Some(conversation) = route.conversation {
            super::operator::route(&tx, message.run_id, conversation)?;
        }
        let result = one(&tx, id)?;
        if !resume {
            super::operator::decision_change(&tx, &result, None)?;
        }
        tx.commit()?;
        Ok((result, message))
    }

    pub fn retry_decision<T>(
        &self,
        _runs: &RunGuard<'_, T>,
        id: DecisionId,
        failed: &Envelope,
        now: i64,
    ) -> Result<(WorkDecision, Envelope), StoreError> {
        let mut conn = self.conn()?;
        let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
        let decision = one(&tx, id)?;
        let answer = decision.answer.clone().unwrap_or_default();
        let (parts, cause) = match decision.status {
            DecisionStatus::Answered if decision.interrupted => (
                vec![Part::Decision {
                    id,
                    request: decision.request.clone(),
                    answer: answer.clone(),
                    resumed: true,
                }],
                None,
            ),
            DecisionStatus::Answered if decision.delivery_run == Some(failed.run_id) => {
                (failed.parts.clone(), Some(failed.id))
            }
            _ => return Err(invalid("Only work interrupted after your answer can be resumed.")),
        };
        let message = deliver_in(&tx, &decision, &answer, parts, cause, now)?;
        let result = one(&tx, id)?;
        tx.commit()?;
        Ok((result, message))
    }

    pub fn finish_decision(
        &self,
        id: DecisionId,
        agent: AgentId,
        status: DecisionStatus,
        outcome: &str,
        now: i64,
    ) -> Result<WorkDecision, StoreError> {
        let outcome = outcome.trim();
        if outcome.is_empty() || outcome.chars().count() > 1200 {
            return Err(invalid("Give a concrete outcome of 1 to 1200 characters."));
        }
        let mut conn = self.conn()?;
        let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
        let allowed = match status {
            DecisionStatus::Completed => "answered",
            DecisionStatus::Withdrawn => "pending",
            _ => return Err(invalid("Invalid decision transition.")),
        };
        let changed = tx.execute("UPDATE decisions SET status=?3,outcome=?4,updated_at=?5,snoozed_until=NULL,interrupted=0 WHERE id=?1 AND agent_id=?2 AND status=?6 AND interrupted=0", params![id.to_string(),agent.to_string(),status.as_str(),outcome,now,allowed])?;
        if changed == 0 {
            return Err(invalid("No matching decision in that state belongs to you. List your decisions before updating one."));
        }
        let result = one(&tx, id)?;
        if status == DecisionStatus::Withdrawn {
            super::operator::decision_change(&tx, &result, None)?;
        }
        tx.commit()?;
        Ok(result)
    }

    pub fn snooze_decision(&self, id: DecisionId, until: i64, now: i64) -> Result<(), StoreError> {
        if until <= now || until > now.saturating_add(30 * 86400 * 1000) {
            return Err(invalid("Choose a reminder within the next 30 days."));
        }
        let changed = self.conn()?.execute("UPDATE decisions SET snoozed_until=?2,remind_at=?2 WHERE id=?1 AND status IN ('pending','answered')", params![id.to_string(),until])?;
        if changed == 0 {
            return Err(invalid("This question is no longer open. Refresh For you."));
        }
        Ok(())
    }

    pub fn interrupt_decision_run(&self, run: RunId) -> Result<(), StoreError> {
        self.conn()?.execute(
            "UPDATE decisions SET interrupted=1 WHERE delivery_run=?1 AND status='answered'",
            [run.to_string()],
        )?;
        Ok(())
    }

    pub fn recover_decisions(&self) -> Result<usize, StoreError> {
        Ok(self.conn()?.execute(
            &format!(
                "UPDATE decisions SET interrupted=1 WHERE status='answered' AND interrupted=0
                    AND delivery_run IN (SELECT p.run_id FROM pending_runs p
                        WHERE NOT ({}))
                    AND delivery_run NOT IN (SELECT w.run_id FROM put_down_runs w
                        JOIN messages m ON m.run_id=w.run_id
                        JOIN put_down d ON d.message_id=m.id)",
                super::put_down::UNTOUCHED
            ),
            [],
        )?)
    }

    pub fn decision_reminders(&self, now: i64) -> Result<usize, StoreError> {
        let mut conn = self.conn()?;
        let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
        let due = {
            let mut stmt = tx.prepare(&format!("SELECT {COLUMNS} FROM decisions d JOIN agents a ON a.id=d.agent_id WHERE a.lifecycle<>'terminated' AND d.status IN ('pending','answered') AND d.remind_at<=?1"))?;
            let result = stmt.query_map([now], row)?.collect::<Result<Vec<_>, _>>()?;
            result
        };
        for decision in &due {
            tx.execute(
                "UPDATE decisions SET remind_at=?2,snoozed_until=NULL WHERE id=?1",
                params![decision.id.to_string(), next_reminder(now, decision.due_at)],
            )?;
        }
        if let Some(slot) = due.iter().map(|decision| decision.remind_at).min() {
            super::outbox::enqueue(
                &tx,
                &crate::domain::outbox::for_reminder(due.len(), slot),
                now,
            )?;
        }
        tx.commit()?;
        if !due.is_empty() {
            self.outbox_written().notify_one();
        }
        Ok(due.len())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::db::RunLock;
    use crate::domain::agent::CleanDraft;
    fn fixture() -> (tempfile::TempDir, Store, crate::domain::agent::AgentCard) {
        let dir = tempfile::tempdir().unwrap();
        let store = Store::open(&dir.path().join("test.db")).unwrap();
        let agent = store
            .create_agent(&CleanDraft {
                group_id: None,
                name: "Assistant".into(),
                avatar: "orb".into(),
                color: "#7fb069".into(),
                model: "test".into(),
                subscription_model: None,
                reasoning_effort: None,
                system_prompt: String::new(),
                skills: vec![],
            })
            .unwrap();
        (dir, store, agent)
    }
    fn request() -> DecisionRequest {
        DecisionRequest {
            question: "10 or 11?".into(),
            context: "A meeting tomorrow.".into(),
            recommendation: "11 leaves a break.".into(),
            options: vec!["10".into(), "11".into()],
            source: "email:thread-one".into(),
        }
    }
    fn make(store: &Store, agent: &crate::domain::agent::AgentCard) -> WorkDecision {
        store
            .request_decision(
                agent.id,
                agent.group_id,
                "thread-one/time",
                request(),
                None,
                1_700_000_000_000,
            )
            .unwrap()
    }

    fn told<T: std::fmt::Debug>(result: Result<T, StoreError>) -> String {
        match result {
            Err(StoreError::Decision(text)) => text,
            other => panic!("expected a refusal the operator reads, got {other:?}"),
        }
    }

    #[test]
    fn every_refusal_the_operator_reads_calls_it_a_question() {
        let (_, s, a) = fixture();
        let d = make(&s, &a);
        let lock = RunLock::new(());
        let at = d.created_at;
        assert_eq!(
            told(s.answer_decision(&lock.lock(), DecisionId::new(), "11", false, None, at + 1)),
            "Question not found. Refresh For you."
        );
        assert_eq!(
            told(s.answer_decision(
                &lock.lock(),
                d.id,
                "11",
                false,
                Some(d.updated_at - 1),
                at + 1
            )),
            "This question changed while you were reading it. Review it again before answering."
        );
        assert_eq!(
            told(s.answer_decision(&lock.lock(), d.id, "11", true, None, at + 1)),
            "Only work interrupted after your answer can be resumed."
        );
        let lifecycle: String = s
            .conn()
            .unwrap()
            .query_row("SELECT lifecycle FROM agents WHERE id=?1", [a.id.to_string()], |r| r.get(0))
            .unwrap();
        s.conn()
            .unwrap()
            .execute("UPDATE agents SET lifecycle='terminated' WHERE id=?1", [a.id.to_string()])
            .unwrap();
        assert_eq!(
            told(s.answer_decision(&lock.lock(), d.id, "11", false, None, at + 1)),
            "The agent that asked this question was deleted. Restore it before answering."
        );
        s.conn()
            .unwrap()
            .execute(
                "UPDATE agents SET lifecycle=?2 WHERE id=?1",
                params![a.id.to_string(), lifecycle],
            )
            .unwrap();
        s.answer_decision(&lock.lock(), d.id, "11", false, None, at + 2).unwrap();
        assert_eq!(
            told(s.answer_decision(&lock.lock(), d.id, "10", false, None, at + 3)),
            "This question was already answered or withdrawn. Refresh For you."
        );
        s.finish_decision(d.id, a.id, DecisionStatus::Completed, "sent", at + 4).unwrap();
        assert_eq!(
            told(s.snooze_decision(d.id, at + 3_600_000, at + 5)),
            "This question is no longer open. Refresh For you."
        );
    }

    #[test]
    fn empty_answers_and_unanswered_completion_change_nothing() {
        let (_, s, a) = fixture();
        let d = make(&s, &a);
        assert!(s
            .answer_decision(&RunLock::new(()).lock(), d.id, " ", false, None, d.created_at + 1)
            .is_err());
        assert!(s
            .finish_decision(d.id, a.id, DecisionStatus::Completed, "sent", d.created_at + 1)
            .is_err());
        assert_eq!(s.decisions(None).unwrap()[0].status, DecisionStatus::Pending);
    }
    #[test]
    fn acceptance_rolls_back_if_its_message_cannot_be_recorded() {
        let (_, s, a) = fixture();
        let d = make(&s, &a);
        s.conn().unwrap().execute_batch("CREATE TRIGGER reject_delivery BEFORE INSERT ON pending_runs BEGIN SELECT RAISE(ABORT,'disk failure'); END;").unwrap();
        assert!(s
            .answer_decision(&RunLock::new(()).lock(), d.id, "11", false, None, d.created_at + 1)
            .is_err());
        assert_eq!(s.decisions(None).unwrap()[0].status, DecisionStatus::Pending);
        let messages: i64 =
            s.conn().unwrap().query_row("SELECT count(*) FROM messages", [], |r| r.get(0)).unwrap();
        assert_eq!(messages, 0);
    }
    #[test]
    fn unanswered_decisions_survive_reopen_and_late_answers_arrive_once() {
        let (dir, s, a) = fixture();
        let d = make(&s, &a);
        drop(s);
        let s = Store::open(&dir.path().join("test.db")).unwrap();
        s.expire_pending_approvals().unwrap();
        s.recover_decisions().unwrap();
        let (answered, envelope) = s
            .answer_decision(
                &RunLock::new(()).lock(),
                d.id,
                "11",
                false,
                None,
                d.created_at + 3 * 86400 * 1000,
            )
            .unwrap();
        assert_eq!(answered.answer.as_deref(), Some("11"));
        assert_eq!(envelope.trust, Trust::System);
        assert_eq!(envelope.from, Participant::System);
        assert!(s.get_message(envelope.id).unwrap().is_some());
        assert!(s
            .answer_decision(
                &RunLock::new(()).lock(),
                d.id,
                "10",
                false,
                None,
                d.created_at + 4 * 86400 * 1000
            )
            .is_err());
        assert_eq!(s.decisions(None).unwrap()[0].answer.as_deref(), Some("11"));
    }
    #[test]
    fn the_answer_is_delivered_as_a_decision_part_that_says_whether_it_resumed() {
        let (_, s, a) = fixture();
        let d = make(&s, &a);
        let answered = |resumed| {
            vec![Part::Decision { id: d.id, request: request(), answer: "11".into(), resumed }]
        };
        let (_, first) = s
            .answer_decision(&RunLock::new(()).lock(), d.id, " 11 ", false, None, d.created_at + 1)
            .unwrap();
        assert_eq!(first.parts, answered(false));
        s.start_deliveries(&[first.id], first.run_id).unwrap();
        s.recover_decisions().unwrap();
        let (_, again) = s
            .answer_decision(&RunLock::new(()).lock(), d.id, "", true, None, d.created_at + 2)
            .unwrap();
        assert_eq!(again.parts, answered(true));
        assert_eq!(s.get_message(again.id).unwrap().unwrap().parts, answered(true));
    }
    #[test]
    fn a_later_scan_preserves_age_snooze_and_the_question_that_was_answered() {
        let (_, s, a) = fixture();
        let d = make(&s, &a);
        s.snooze_decision(d.id, d.created_at + 7 * 86400 * 1000, d.created_at).unwrap();
        let again = s
            .request_decision(a.id, a.group_id, &d.topic, request(), None, d.created_at + 1)
            .unwrap();
        assert_eq!(again.id, d.id);
        assert_eq!(again.created_at, d.created_at);
        assert_eq!(again.snoozed_until, Some(d.created_at + 7 * 86400 * 1000));
        assert_eq!(again.remind_at, d.created_at + 7 * 86400 * 1000);
        s.answer_decision(&RunLock::new(()).lock(), d.id, "11", false, None, d.created_at + 2)
            .unwrap();
        let mut changed = request();
        changed.question = "Pay 100 or 200?".into();
        let frozen = s
            .request_decision(a.id, a.group_id, &d.topic, changed, None, d.created_at + 3)
            .unwrap();
        assert_eq!(frozen.request.question, "10 or 11?");
        assert_eq!(frozen.answer.as_deref(), Some("11"));
    }
    #[test]
    fn a_changed_question_refuses_the_answer_to_its_previous_version() {
        let (_, s, a) = fixture();
        let d = make(&s, &a);
        let mut changed = request();
        changed.question = "Friday at 10 or 11?".into();
        let revised =
            s.request_decision(a.id, a.group_id, &d.topic, changed, None, d.created_at).unwrap();
        assert!(revised.updated_at > d.updated_at);
        assert!(s
            .answer_decision(
                &RunLock::new(()).lock(),
                d.id,
                "11",
                false,
                Some(d.updated_at),
                d.created_at + 2
            )
            .is_err());
        assert_eq!(s.decisions(None).unwrap()[0].status, DecisionStatus::Pending);
    }
    #[test]
    fn rescanning_completed_work_does_not_reopen_it() {
        let (_, s, a) = fixture();
        let d = make(&s, &a);
        s.answer_decision(&RunLock::new(()).lock(), d.id, "11", false, None, d.created_at + 1)
            .unwrap();
        s.finish_decision(
            d.id,
            a.id,
            DecisionStatus::Completed,
            "Recorded 11 in the plan.",
            d.created_at + 2,
        )
        .unwrap();
        let scanned = make(&s, &a);
        assert_eq!(scanned.id, d.id);
        assert_eq!(scanned.status, DecisionStatus::Completed);
        assert_eq!(s.decisions(None).unwrap().len(), 1);
    }
    #[test]
    fn concurrent_scans_and_answers_have_one_winner() {
        let (_, s, a) = fixture();
        let mut jobs = vec![];
        for _ in 0..8 {
            let store = s.clone();
            let a = a.clone();
            jobs.push(std::thread::spawn(move || make(&store, &a)));
        }
        let rows: Vec<_> = jobs.into_iter().map(|j| j.join().unwrap()).collect();
        assert!(rows.iter().all(|row| row.id == rows[0].id));
        let mut jobs = vec![];
        for _ in 0..8 {
            let store = s.clone();
            let id = rows[0].id;
            jobs.push(std::thread::spawn(move || {
                store
                    .answer_decision(
                        &RunLock::new(()).lock(),
                        id,
                        "11",
                        false,
                        None,
                        1_700_000_000_001,
                    )
                    .is_ok()
            }));
        }
        assert_eq!(jobs.into_iter().filter_map(|j| j.join().ok()).filter(|ok| *ok).count(), 1);
    }
    #[test]
    fn one_agent_cannot_finish_anothers_decision() {
        let (_, s, a) = fixture();
        let d = make(&s, &a);
        s.answer_decision(&RunLock::new(()).lock(), d.id, "11", false, None, d.created_at + 1)
            .unwrap();
        assert!(s
            .finish_decision(
                d.id,
                AgentId::new(),
                DecisionStatus::Completed,
                "sent",
                d.created_at + 2
            )
            .is_err());
        assert_eq!(s.decisions(None).unwrap()[0].status, DecisionStatus::Answered);
    }
    #[test]
    fn follow_through_a_drain_put_down_is_carried_on_rather_than_interrupted() {
        let (_, s, a) = fixture();
        let d = make(&s, &a);
        let (_, delivery) = s
            .answer_decision(&RunLock::new(()).lock(), d.id, "11", false, None, d.created_at + 1)
            .unwrap();
        let other = make_other(&s, &a);
        let (_, started) = s
            .answer_decision(
                &RunLock::new(()).lock(),
                other.id,
                "yes",
                false,
                None,
                d.created_at + 1,
            )
            .unwrap();
        s.start_deliveries(&[started.id], started.run_id).unwrap();

        let state = crate::runtime::guard::RunState::new(Default::default());
        s.put_down(
            &RunLock::new(()).lock(),
            &[(delivery.id, &[])],
            &[(delivery.run_id, 0, state.snapshot())],
        )
        .unwrap();
        assert_eq!(s.recover_decisions().unwrap(), 1, "only the other one");
        let decisions = s.decisions(None).unwrap();
        let carried = decisions.iter().find(|x| x.id == d.id).unwrap();
        assert!(!carried.interrupted);
        assert!(decisions.iter().find(|x| x.id == other.id).unwrap().interrupted);
    }
    fn make_other(store: &Store, agent: &crate::domain::agent::AgentCard) -> WorkDecision {
        store
            .request_decision(
                agent.id,
                agent.group_id,
                "thread-two/send",
                request(),
                None,
                1_700_000_000_000,
            )
            .unwrap()
    }
    #[test]
    fn restart_keeps_answer_and_requires_explicit_resume_before_completion() {
        let (_, s, a) = fixture();
        let d = make(&s, &a);
        let (_, delivery) = s
            .answer_decision(&RunLock::new(()).lock(), d.id, "11", false, None, d.created_at + 1)
            .unwrap();
        s.start_deliveries(&[delivery.id], delivery.run_id).unwrap();
        assert_eq!(s.recover_decisions().unwrap(), 1);
        assert_eq!(s.recover_decisions().unwrap(), 0);
        assert!(s
            .finish_decision(d.id, a.id, DecisionStatus::Completed, "sent", d.created_at + 2)
            .is_err());
        let (resumed, _) = s
            .answer_decision(&RunLock::new(()).lock(), d.id, "", true, None, d.created_at + 3)
            .unwrap();
        assert!(!resumed.interrupted);
        assert_eq!(resumed.answer.as_deref(), Some("11"));
        assert!(s
            .answer_decision(&RunLock::new(()).lock(), d.id, "", true, None, d.created_at + 4)
            .is_err());
        let completed = s
            .finish_decision(
                d.id,
                a.id,
                DecisionStatus::Completed,
                "Meeting confirmed at 11.",
                d.created_at + 5,
            )
            .unwrap();
        assert_eq!(completed.status, DecisionStatus::Completed);
        assert_eq!(s.recover_decisions().unwrap(), 0);
    }
    #[test]
    fn follow_through_that_settled_is_not_interrupted_and_can_be_completed() {
        let (_, s, a) = fixture();
        let d = make(&s, &a);
        let (_, delivery) = s
            .answer_decision(&RunLock::new(()).lock(), d.id, "11", false, None, d.created_at + 1)
            .unwrap();
        s.settle_run(delivery.run_id).unwrap();
        assert_eq!(s.recover_decisions().unwrap(), 0);
        s.finish_decision(d.id, a.id, DecisionStatus::Completed, "sent", d.created_at + 2).unwrap();
    }

    #[test]
    fn read_after_recovery_a_cut_off_run_looks_finished() {
        let (_, s, a) = fixture();
        let d = make(&s, &a);
        let (_, delivery) = s
            .answer_decision(&RunLock::new(()).lock(), d.id, "11", false, None, d.created_at + 1)
            .unwrap();
        s.start_deliveries(&[delivery.id], delivery.run_id).unwrap();
        assert_eq!(s.recover().unwrap().interrupted, 1, "the run itself is reported");
        assert_eq!(s.recover_decisions().unwrap(), 0);
    }

    #[test]
    fn an_answer_no_turn_had_started_is_delivered_again_and_not_interrupted() {
        let (_, s, a) = fixture();
        let d = make(&s, &a);
        let (_, delivery) = s
            .answer_decision(&RunLock::new(()).lock(), d.id, "11", false, None, d.created_at + 1)
            .unwrap();
        assert_eq!(s.recover_decisions().unwrap(), 0);
        let recovered = s.recover().unwrap();
        assert_eq!(recovered.interrupted, 0);
        assert_eq!(recovered.resumed.len(), 1);
        assert_eq!(recovered.resumed[0].envelope.id, delivery.id);
        let row = s.decisions(None).unwrap().remove(0);
        assert!(!row.interrupted);
        assert_eq!(row.delivery_run, Some(delivery.run_id));
        assert!(
            s.answer_decision(&RunLock::new(()).lock(), d.id, "", true, None, d.created_at + 2)
                .is_err(),
            "nothing to resume: the answer is on its way"
        );

        assert_eq!(s.recover_decisions().unwrap(), 0);
        assert_eq!(s.recover().unwrap().resumed.len(), 1);

        s.settle_run(delivery.run_id).unwrap();
        s.finish_decision(d.id, a.id, DecisionStatus::Completed, "sent", d.created_at + 3).unwrap();
    }

    #[test]
    fn try_again_is_the_delivery_of_record_and_happens_once() {
        let (_, s, a) = fixture();
        let d = make(&s, &a);
        let (_, first) = s
            .answer_decision(&RunLock::new(()).lock(), d.id, "11", false, None, d.created_at + 1)
            .unwrap();

        let (row, again) =
            s.retry_decision(&RunLock::new(()).lock(), d.id, &first, d.created_at + 2).unwrap();
        assert_eq!(again.parts, first.parts);
        assert_eq!(again.cause, Some(first.id));
        assert_eq!(row.delivery_run, Some(again.run_id));
        assert!(
            s.retry_decision(&RunLock::new(()).lock(), d.id, &first, d.created_at + 3).is_err(),
            "delivered since"
        );
        s.start_deliveries(&[again.id], again.run_id).unwrap();

        assert_eq!(s.recover_decisions().unwrap(), 1);
        let (row, resumed) =
            s.retry_decision(&RunLock::new(()).lock(), d.id, &first, d.created_at + 4).unwrap();
        assert_eq!(
            resumed.parts,
            vec![Part::Decision {
                id: d.id,
                request: request(),
                answer: "11".into(),
                resumed: true
            }]
        );
        assert_eq!(row.delivery_run, Some(resumed.run_id));
        assert!(!row.interrupted);
        assert!(s
            .answer_decision(&RunLock::new(()).lock(), d.id, "", true, None, d.created_at + 5)
            .is_err());
        assert!(s
            .retry_decision(&RunLock::new(()).lock(), d.id, &again, d.created_at + 5)
            .is_err());

        s.finish_decision(d.id, a.id, DecisionStatus::Completed, "sent", d.created_at + 6).unwrap();
        assert!(
            s.retry_decision(&RunLock::new(()).lock(), d.id, &resumed, d.created_at + 7).is_err(),
            "finished"
        );
    }

    #[test]
    fn withdrawal_is_a_receipt_and_cannot_hide_an_answer() {
        let (_, s, a) = fixture();
        let d = make(&s, &a);
        let withdrawn = s
            .finish_decision(
                d.id,
                a.id,
                DecisionStatus::Withdrawn,
                "Alex canceled.",
                d.created_at + 1,
            )
            .unwrap();
        assert_eq!(withdrawn.outcome.as_deref(), Some("Alex canceled."));
        assert!(s
            .answer_decision(&RunLock::new(()).lock(), d.id, "11", false, None, d.created_at + 2)
            .is_err());
        assert_eq!(s.decisions(None).unwrap().len(), 1);
    }
    #[test]
    fn deadline_reminders_are_batched_and_snooze_suppresses_them() {
        let (_, s, a) = fixture();
        let now = 1_700_000_000_000;
        let d =
            s.request_decision(a.id, a.group_id, "time", request(), Some(now + 1000), now).unwrap();
        assert_eq!(s.decision_reminders(now).unwrap(), 1);
        assert_eq!(s.decision_reminders(now + 1).unwrap(), 0);
        s.snooze_decision(d.id, now + 10000, now + 2).unwrap();
        assert_eq!(s.decision_reminders(now + 9999).unwrap(), 0);
        assert_eq!(s.decision_reminders(now + 10000).unwrap(), 1);
        assert_eq!(s.decision_reminders(now + 10001).unwrap(), 0);
        assert!(s.decisions(None).unwrap()[0].snoozed_until.is_none());
    }

    fn parked(
        store: &Store,
        agent: &crate::domain::agent::AgentCard,
        request: crate::domain::approval::Request,
    ) -> crate::domain::approval::Approval {
        store
            .create_approval(
                agent.id,
                agent.group_id,
                RunId::new(),
                request,
                "Assistant wants to do something in your name",
                &[crate::domain::approval::DetailField::new(
                    "What Assistant will do",
                    "Send the weekly report",
                )],
            )
            .unwrap()
    }

    fn permission() -> crate::domain::approval::Request {
        crate::domain::approval::Request::Permission {
            action: crate::domain::approval::ProtectedAction::ActOnBehalf,
        }
    }

    #[test]
    fn a_lapse_expires_the_request_and_files_it_in_one_commit() {
        use crate::domain::approval::ApprovalState;
        let (_, s, a) = fixture();
        let asked = parked(&s, &a, permission());
        let now = 1_700_000_000_000;

        let filed = s.lapse_approval(asked.id, Some("fp"), now).unwrap().expect("filed");
        assert_eq!(s.get_approval(asked.id).unwrap().unwrap().state, ApprovalState::Expired);
        assert_eq!(filed.status, DecisionStatus::Pending);
        assert_eq!(filed.agent_id, a.id);
        assert_eq!(filed.request.question, "Assistant wants to do something in your name");
        assert_eq!(filed.request.context, "What Assistant will do: Send the weekly report");
        assert_eq!(filed.request.options, ["Allow", "Deny"]);
        assert_eq!(s.decision_origin(filed.id).unwrap(), Some(asked.id));
        let filed_run: Option<String> = s
            .conn()
            .unwrap()
            .query_row("SELECT filed_run FROM decisions WHERE id=?1", [filed.id.to_string()], |r| {
                r.get(0)
            })
            .unwrap();
        assert_eq!(filed_run, Some(asked.run_id.to_string()), "the run that asked filed it");

        assert!(s.lapse_approval(asked.id, Some("fp"), now).unwrap().is_none());
        assert_eq!(s.decisions(Some(a.id)).unwrap().len(), 1);

        let answered = parked(&s, &a, permission());
        s.settle_approval(answered.id, ApprovalState::Deny).unwrap();
        assert!(s.lapse_approval(answered.id, Some("fp"), now).unwrap().is_none());
        assert_eq!(s.get_approval(answered.id).unwrap().unwrap().state, ApprovalState::Deny);
        assert_eq!(s.decisions(Some(a.id)).unwrap().len(), 1);

        assert_eq!(s.decision_origin(make(&s, &a).id).unwrap(), None);
    }

    #[test]
    fn a_lapsed_question_keeps_its_own_choices_and_is_answered_like_any_decision() {
        let (_, s, a) = fixture();
        let asked = parked(
            &s,
            &a,
            crate::domain::approval::Request::Question {
                options: vec!["Northwind".into(), "Contoso".into()],
            },
        );
        let filed = s.lapse_approval(asked.id, None, 1).unwrap().expect("filed");
        assert_eq!(filed.request.options, ["Northwind", "Contoso"]);
        let (_, message) = s
            .answer_decision(&RunLock::new(()).lock(), filed.id, "Northwind", false, None, 2)
            .unwrap();
        assert_eq!(
            message.parts.len(),
            1,
            "a question's answer grants nothing, and says nothing more"
        );
        assert!(
            matches!(&message.parts[0], Part::Decision { answer, .. } if answer == "Northwind")
        );
    }

    #[test]
    fn an_allow_grants_one_use_of_that_action_to_that_agent_for_a_day() {
        let (_, s, a) = fixture();
        let other = s
            .create_agent(&CleanDraft {
                group_id: None,
                name: "Other".into(),
                avatar: "orb".into(),
                color: "#7fb069".into(),
                model: "test".into(),
                subscription_model: None,
                reasoning_effort: None,
                system_prompt: String::new(),
                skills: vec![],
            })
            .unwrap();
        let at = 1_700_000_000_000;
        let filed =
            s.lapse_approval(parked(&s, &a, permission()).id, Some("fp"), at).unwrap().unwrap();
        assert!(!s.take_grant(a.id, "fp", at).unwrap(), "nothing is granted until it is allowed");

        let (_, message) = s
            .answer_decision(&RunLock::new(()).lock(), filed.id, "Allow", false, None, at)
            .unwrap();
        let until = at + crate::domain::approval::GRANT_LIFETIME_MS;
        assert_eq!(
            message.parts.last(),
            Some(&Part::text(crate::domain::decision::allowance(until))),
            "the agent is told what the yes covers"
        );

        assert!(!s.take_grant(other.id, "fp", at + 1).unwrap(), "bound to the agent that asked");
        assert!(!s.take_grant(a.id, "another action", at + 1).unwrap(), "and to that action");
        assert!(!s.take_grant(a.id, "fp", until).unwrap(), "and for a day");
        assert!(s.take_grant(a.id, "fp", until - 1).unwrap());
        assert!(!s.take_grant(a.id, "fp", until - 1).unwrap(), "once");
    }

    #[test]
    fn a_deny_grants_nothing_and_says_nothing_more() {
        let (_, s, a) = fixture();
        let filed =
            s.lapse_approval(parked(&s, &a, permission()).id, Some("fp"), 1).unwrap().unwrap();
        let (_, message) =
            s.answer_decision(&RunLock::new(()).lock(), filed.id, "Deny", false, None, 2).unwrap();
        assert_eq!(message.parts.len(), 1);
        assert!(!s.take_grant(a.id, "fp", 3).unwrap());
    }
}
