use std::collections::{HashMap, HashSet};

use rusqlite::{params, TransactionBehavior};

use super::store::row_to_envelope;
use super::{RunGuard, Store, StoreError};
use crate::domain::envelope::{Envelope, Intent, NoticeKind, Part, Participant, Trust};
use crate::domain::ids::{MessageId, RunId};
use crate::domain::now_ms;
use crate::runtime::guard::{GuardSnapshot, RunState};

const ENVELOPE: &str = "m.id,m.run_id,m.channel_id,m.from_kind,m.from_agent,m.to_kind,m.to_agent,\
     m.parts,m.trust,m.hop,m.expects_reply,m.intent,m.cause,m.created_at";

const INTERRUPTED: &str = "The backend restarted before this conversation finished. Previous \
     messages and files are preserved. Review any actions already taken before retrying; an \
     external action may have completed without its result being recorded.";

#[derive(Debug, Clone, PartialEq)]
pub struct PutDown {
    pub envelope: Envelope,
    pub records: Vec<MessageId>,
    pub absorbed: Vec<MessageId>,
}

#[derive(Debug, Default)]
pub struct Recovered {
    pub resumed: Vec<PutDown>,
    pub carried: Vec<RunId>,
    pub steps: HashMap<RunId, u32>,
    pub guards: HashMap<RunId, RunState>,
    pub interrupted: usize,
}

pub(super) const UNTOUCHED: &str = "p.started_at IS NULL \
     AND NOT EXISTS (SELECT 1 FROM messages l WHERE l.run_id=p.run_id AND l.id<>p.message_id \
         AND NOT (l.from_kind='system' AND EXISTS (SELECT 1 FROM json_each(l.parts) \
             WHERE json_extract(value,'$.type')='notice' AND json_extract(value,'$.kind')='lifecycle'))) \
     AND EXISTS (SELECT 1 FROM messages f JOIN agents a ON a.id=f.to_agent \
         WHERE f.id=p.message_id AND f.to_kind='agent' AND a.lifecycle<>'terminated')";

impl Store {
    pub fn put_down<T>(
        &self,
        runs: &RunGuard<'_, T>,
        messages: &[(MessageId, &[MessageId])],
        whole: &[(RunId, u32, GuardSnapshot)],
    ) -> Result<(), StoreError> {
        self.put_down_with_absorbed(runs, messages, whole, &[])
    }

    pub fn put_down_with_absorbed<T>(
        &self,
        _runs: &RunGuard<'_, T>,
        messages: &[(MessageId, &[MessageId])],
        whole: &[(RunId, u32, GuardSnapshot)],
        absorbed: &[MessageId],
    ) -> Result<(), StoreError> {
        let mut conn = self.conn()?;
        let tx = conn.transaction()?;
        for (index, (id, records)) in messages.iter().enumerate() {
            write_put_down(&tx, *id, records, if index == 0 { absorbed } else { &[] })?;
        }
        for (run, steps, snapshot) in whole {
            mark_whole(&tx, *run, *steps, snapshot)?;
        }
        tx.commit()?;
        Ok(())
    }

    pub fn append_put_down<T>(
        &self,
        _runs: &RunGuard<'_, T>,
        envelope: &Envelope,
        whole: Option<(u32, GuardSnapshot)>,
    ) -> Result<(), StoreError> {
        let mut conn = self.conn()?;
        let tx = conn.transaction()?;
        Store::insert_message(&tx, envelope)?;
        tx.execute(
            "INSERT OR IGNORE INTO pending_runs (run_id,message_id) VALUES (?1,?2)",
            params![envelope.run_id.to_string(), envelope.id.to_string()],
        )?;
        write_put_down(&tx, envelope.id, &[], &[])?;
        if let Some((steps, snapshot)) = whole {
            mark_whole(&tx, envelope.run_id, steps, &snapshot)?;
        }
        tx.commit()?;
        Ok(())
    }

    pub fn forget_put_down(&self, run: RunId) -> Result<(), StoreError> {
        let mut conn = self.conn()?;
        let tx = conn.transaction()?;
        tx.execute(
            "DELETE FROM put_down WHERE message_id IN (SELECT id FROM messages WHERE run_id=?1)",
            [run.to_string()],
        )?;
        tx.execute("DELETE FROM put_down_runs WHERE run_id=?1", [run.to_string()])?;
        tx.commit()?;
        Ok(())
    }

    pub fn recover(&self) -> Result<Recovered, StoreError> {
        let mut conn = self.conn()?;
        let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;

        let whole: HashMap<RunId, (u32, Option<RunState>)> = {
            let mut stmt = tx.prepare("SELECT run_id, steps, guard_snapshot FROM put_down_runs")?;
            let rows = stmt.query_map([], |row| {
                Ok((
                    row.get::<_, String>(0)?,
                    row.get::<_, u32>(1)?,
                    row.get::<_, Option<String>>(2)?,
                ))
            })?;
            let mut whole = HashMap::new();
            for row in rows {
                let (run, steps, snapshot) = row?;
                let state = snapshot
                    .map(|snapshot| {
                        let snapshot: GuardSnapshot =
                            serde_json::from_str(&snapshot).map_err(|err| {
                                StoreError::Corrupt(format!("unreadable guard snapshot: {err}"))
                            })?;
                        RunState::from_snapshot(snapshot)
                            .map_err(|err| StoreError::Corrupt(err.into()))
                    })
                    .transpose()?;
                whole.insert(parse_run(&run)?, (steps, state));
            }
            whole
        };

        let put: Vec<PutDown> = {
            let mut stmt = tx.prepare(&format!(
                "SELECT {ENVELOPE}, p.records, p.absorbed FROM messages m
                   JOIN put_down p ON p.message_id = m.id
                  ORDER BY m.created_at, m.id"
            ))?;
            let rows = stmt.query_map([], |row| {
                Ok((row_to_envelope(row)?, row.get::<_, String>(14)?, row.get::<_, String>(15)?))
            })?;
            let mut put = Vec::new();
            for row in rows {
                let (envelope, records, absorbed) = row?;
                let records: Vec<MessageId> = serde_json::from_str(&records)
                    .map_err(|err| StoreError::Corrupt(format!("unreadable records: {err}")))?;
                let absorbed = serde_json::from_str(&absorbed).map_err(|err| {
                    StoreError::Corrupt(format!("unreadable absorbed messages: {err}"))
                })?;
                put.push(PutDown { envelope: envelope?, records, absorbed });
            }
            put
        };

        let pending: Vec<Envelope> = {
            let mut stmt = tx.prepare(&format!(
                "SELECT {ENVELOPE} FROM messages m
                   JOIN pending_runs p ON p.message_id = m.id
                  ORDER BY m.created_at, m.id"
            ))?;
            let rows = stmt.query_map([], row_to_envelope)?;
            let mut pending = Vec::new();
            for row in rows {
                pending.push(row??);
            }
            pending
        };

        let (mut resumed, cut): (Vec<PutDown>, Vec<PutDown>) =
            put.into_iter().partition(|put| whole.contains_key(&put.envelope.run_id));
        let mut carried: Vec<RunId> = Vec::new();
        {
            let mut stmt =
                tx.prepare(&format!("SELECT {ENVELOPE} FROM messages m WHERE m.id=?1"))?;
            for put in &mut resumed {
                let mut kept = Vec::with_capacity(put.absorbed.len());
                for id in std::mem::take(&mut put.absorbed) {
                    let found = stmt
                        .query_map([id.to_string()], row_to_envelope)?
                        .next()
                        .transpose()?
                        .transpose()?;
                    match found {
                        Some(envelope) if !envelope.is_routine() => {
                            if whole.contains_key(&envelope.run_id) {
                                carried.push(envelope.run_id);
                                kept.push(id);
                            }
                        }
                        _ => kept.push(id),
                    }
                }
                put.absorbed = kept;
            }
        }
        let already: HashSet<_> = resumed.iter().map(|put| put.envelope.id).collect();
        {
            let mut stmt = tx.prepare(&format!(
                "SELECT {ENVELOPE} FROM messages m JOIN routine_occurrences o ON o.message_id=m.id WHERE o.state='pending' ORDER BY m.created_at,m.id"
            ))?;
            let rows = stmt.query_map([], row_to_envelope)?;
            for row in rows {
                let envelope = row??;
                if !already.contains(&envelope.id) {
                    resumed.push(PutDown { envelope, records: Vec::new(), absorbed: Vec::new() });
                }
            }
        }
        for put in &resumed {
            if !put.records.is_empty() || !put.absorbed.is_empty() {
                tx.execute(
                    "UPDATE pending_runs SET started_at=?2 WHERE run_id=?1 AND started_at IS NULL",
                    params![put.envelope.run_id.to_string(), now_ms()],
                )?;
            }
        }
        {
            let mut picked: HashSet<RunId> = resumed
                .iter()
                .map(|put| put.envelope.run_id)
                .chain(carried.iter().copied())
                .collect();
            let mut stmt = tx.prepare(&format!(
                "SELECT {ENVELOPE} FROM messages m JOIN pending_runs p ON p.message_id=m.id
                  WHERE {UNTOUCHED} ORDER BY m.created_at,m.id"
            ))?;
            let rows = stmt.query_map([], row_to_envelope)?;
            let mut untouched = Vec::new();
            for row in rows {
                let envelope = row??;
                if !already.contains(&envelope.id) && picked.insert(envelope.run_id) {
                    untouched.push(PutDown { envelope, records: Vec::new(), absorbed: Vec::new() });
                }
            }
            drop(stmt);
            resumed.extend(untouched);
            resumed.sort_by_key(|put| put.envelope.created_at);
        }
        let picked: HashSet<RunId> =
            resumed.iter().map(|put| put.envelope.run_id).chain(carried.iter().copied()).collect();
        let associated: HashSet<MessageId> =
            resumed.iter().flat_map(|put| put.absorbed.iter().copied()).collect();

        let mut anchors: Vec<Envelope> = Vec::new();
        let mut anchored: HashSet<RunId> = HashSet::new();
        for original in pending.iter().chain(cut.iter().map(|put| &put.envelope)) {
            if !picked.contains(&original.run_id) && anchored.insert(original.run_id) {
                anchors.push(original.clone());
            }
        }
        {
            let mut stmt = tx.prepare(&format!(
                "SELECT {ENVELOPE},o.owner_run FROM messages m JOIN routine_occurrences o ON o.message_id=m.id WHERE o.state='started'"
            ))?;
            let rows = stmt.query_map([], |row| {
                Ok((row_to_envelope(row)?, row.get::<_, Option<String>>(14)?))
            })?;
            for row in rows {
                let (original, owner) = row?;
                let original = original?;
                let owner_picked = owner
                    .as_deref()
                    .and_then(|value| value.parse::<RunId>().ok())
                    .is_some_and(|run| picked.contains(&run));
                if !(owner_picked && associated.contains(&original.id))
                    && !picked.contains(&original.run_id)
                    && anchored.insert(original.run_id)
                {
                    anchors.push(original);
                }
            }
        }
        let now = now_ms();
        for original in &anchors {
            let notice = interrupted(original);
            Store::insert_message(&tx, &notice)?;
            if let Err(err) = super::outcomes::record_interrupted(&tx, original, &notice, now) {
                tracing::error!(%err, run = %original.run_id, "could not record an interrupted run");
            }
            super::operator::interrupted(&tx, original.run_id)?;
        }

        for original in &anchors {
            tx.execute("UPDATE routine_occurrences SET state='done' WHERE message_id=?1 AND state='started'", [original.id.to_string()])?;
        }

        for put in &resumed {
            tx.execute(
                "INSERT OR IGNORE INTO pending_runs (run_id,message_id) VALUES (?1,?2)",
                params![put.envelope.run_id.to_string(), put.envelope.id.to_string()],
            )?;
        }
        let keep: Vec<String> = picked.iter().map(ToString::to_string).collect();
        tx.execute(
            "DELETE FROM pending_runs WHERE run_id NOT IN (SELECT value FROM json_each(?1))",
            [serde_json::to_string(&keep).expect("a list of strings serializes")],
        )?;
        tx.execute("DELETE FROM put_down", [])?;
        tx.execute("DELETE FROM put_down_runs", [])?;

        tx.commit()?;

        let mut steps = HashMap::new();
        let mut guards = HashMap::new();
        for (run, (spent, state)) in whole {
            if picked.contains(&run) {
                steps.insert(run, spent);
                if let Some(state) = state {
                    guards.insert(run, state);
                }
            }
        }
        Ok(Recovered { resumed, carried, steps, guards, interrupted: anchors.len() })
    }
}

fn write_put_down(
    tx: &rusqlite::Connection,
    id: MessageId,
    records: &[MessageId],
    absorbed: &[MessageId],
) -> Result<(), StoreError> {
    let records = serde_json::to_string(records).expect("a list of ids serializes");
    let absorbed = serde_json::to_string(absorbed).expect("a list of ids serializes");
    tx.execute(
        "INSERT INTO put_down (message_id,records,absorbed) VALUES (?1,?2,?3)
         ON CONFLICT(message_id) DO UPDATE SET records=excluded.records,absorbed=excluded.absorbed",
        params![id.to_string(), records, absorbed],
    )?;
    Ok(())
}

fn mark_whole(
    tx: &rusqlite::Connection,
    run: RunId,
    steps: u32,
    snapshot: &GuardSnapshot,
) -> Result<(), StoreError> {
    let snapshot = serde_json::to_string(snapshot).expect("guard snapshot serializes");
    tx.execute(
        "INSERT INTO put_down_runs (run_id,steps,guard_snapshot) VALUES (?1,?2,?3)
         ON CONFLICT(run_id) DO UPDATE SET steps=excluded.steps, guard_snapshot=excluded.guard_snapshot",
        params![run.to_string(), steps, snapshot],
    )?;
    Ok(())
}

fn parse_run(raw: &str) -> Result<RunId, StoreError> {
    raw.parse().map_err(|err| StoreError::Corrupt(format!("bad run id: {err}")))
}

fn interrupted(original: &Envelope) -> Envelope {
    Envelope {
        id: MessageId::new(),
        run_id: original.run_id,
        channel_id: original.channel_id,
        from: Participant::System,
        to: original.to,
        parts: vec![Part::Notice {
            kind: NoticeKind::Interrupted,
            text: INTERRUPTED.into(),
            detail: None,
        }],
        trust: Trust::System,
        hop: 0,
        expects_reply: false,
        intent: Intent::Courtesy,
        cause: Some(original.id),
        created_at: now_ms(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::db::RunLock;
    use crate::domain::agent::{AgentCard, CleanDraft};

    fn fixture() -> (tempfile::TempDir, Store, AgentCard) {
        let dir = tempfile::tempdir().unwrap();
        let store = Store::open(&dir.path().join("guac.db")).unwrap();
        let agent = store
            .create_agent(&CleanDraft {
                group_id: None,
                name: "Worker".into(),
                avatar: "avocado".into(),
                color: "#7fb069".into(),
                model: String::new(),
                subscription_model: None,
                reasoning_effort: None,
                system_prompt: String::new(),
                skills: vec![],
            })
            .unwrap();
        (dir, store, agent)
    }

    fn asked(agent: &AgentCard, run: RunId, text: &str) -> Envelope {
        Envelope {
            id: MessageId::new(),
            run_id: run,
            channel_id: agent.id,
            from: Participant::Human,
            to: Participant::Agent { id: agent.id },
            parts: vec![Part::text(text)],
            trust: Trust::Operator,
            hop: 0,
            expects_reply: true,
            intent: Intent::Work,
            cause: None,
            created_at: now_ms(),
        }
    }

    fn notices(store: &Store, agent: &AgentCard) -> Vec<Envelope> {
        store
            .channel_messages(agent.id, 50)
            .unwrap()
            .into_iter()
            .filter(|m| {
                matches!(m.parts.first(), Some(Part::Notice { kind: NoticeKind::Interrupted, .. }))
            })
            .collect()
    }

    #[test]
    fn legacy_whole_row_resumes_without_inventing_a_guard() {
        let (_dir, store, agent) = fixture();
        let run = RunId::new();
        let original = asked(&agent, run, "legacy");
        store.append_delivery(&original).unwrap();
        store
            .put_down(
                &RunLock::new(()).lock(),
                &[(original.id, &[])],
                &[(run, 3, RunState::new(Default::default()).snapshot())],
            )
            .unwrap();
        store.conn().unwrap().execute("UPDATE put_down_runs SET guard_snapshot=NULL", []).unwrap();
        let recovered = store.recover().unwrap();
        assert_eq!(recovered.steps.get(&run), Some(&3));
        assert!(!recovered.guards.contains_key(&run));
        assert_eq!(recovered.resumed.len(), 1);
    }

    #[test]
    fn failing_whole_marker_rolls_back_the_message_put_down() {
        let (_dir, store, agent) = fixture();
        let run = RunId::new();
        let original = asked(&agent, run, "atomic");
        store.append_delivery(&original).unwrap();
        store.start_deliveries(&[original.id], run).unwrap();
        store.conn().unwrap().execute_batch("CREATE TRIGGER fail_whole BEFORE INSERT ON put_down_runs BEGIN SELECT RAISE(ABORT, 'crash'); END;").unwrap();
        assert!(store
            .put_down(
                &RunLock::new(()).lock(),
                &[(original.id, &[])],
                &[(run, 0, RunState::new(Default::default()).snapshot())]
            )
            .is_err());
        let recovered = store.recover().unwrap();
        assert!(recovered.resumed.is_empty());
        assert_eq!(recovered.interrupted, 1);
    }

    #[test]
    fn unreadable_snapshot_leaves_recovery_rows_intact() {
        let (_dir, store, agent) = fixture();
        let run = RunId::new();
        let original = asked(&agent, run, "invalid");
        store.append_delivery(&original).unwrap();
        store
            .put_down(
                &RunLock::new(()).lock(),
                &[(original.id, &[])],
                &[(run, 0, RunState::new(Default::default()).snapshot())],
            )
            .unwrap();
        store.conn().unwrap().execute("UPDATE put_down_runs SET guard_snapshot='{}'", []).unwrap();
        assert!(store.recover().is_err());
        let conn = store.conn().unwrap();
        let count: u32 =
            conn.query_row("SELECT count(*) FROM put_down", [], |row| row.get(0)).unwrap();
        assert_eq!(count, 1);
    }

    #[test]
    fn concurrent_whole_markers_keep_each_snapshot_with_its_steps() {
        let (_dir, store, agent) = fixture();
        let run = RunId::new();
        let first = asked(&agent, run, "first");
        let second = asked(&agent, run, "second");
        store.append_delivery(&first).unwrap();
        store.append_delivery(&second).unwrap();
        let barrier = std::sync::Arc::new(std::sync::Barrier::new(2));
        let workers: Vec<_> = [first.id, second.id]
            .into_iter()
            .enumerate()
            .map(|(index, id)| {
                let store = store.clone();
                let barrier = barrier.clone();
                std::thread::spawn(move || {
                    let steps = index as u32 + 1;
                    let mut state = RunState::new(Default::default());
                    state.resume_at(steps);
                    barrier.wait();
                    store
                        .put_down(
                            &RunLock::new(()).lock(),
                            &[(id, &[])],
                            &[(run, steps, state.snapshot())],
                        )
                        .unwrap();
                })
            })
            .collect();
        for worker in workers {
            worker.join().unwrap();
        }
        let recovered = store.recover().unwrap();
        assert_eq!(recovered.resumed.len(), 2);
        assert_eq!(recovered.steps[&run], recovered.guards[&run].steps_used());
    }

    #[test]
    fn a_conversation_put_down_whole_is_picked_up_with_its_records_and_its_budget() {
        let (_dir, store, agent) = fixture();
        let run = RunId::new();
        let original = asked(&agent, run, "do the work");
        store.append_delivery(&original).unwrap();
        let record = MessageId::new();
        let mut state = RunState::new(Default::default());
        state.resume_at(7);
        store
            .put_down(
                &RunLock::new(()).lock(),
                &[(original.id, &[record])],
                &[(run, 7, state.snapshot())],
            )
            .unwrap();

        let recovered = store.recover().unwrap();
        assert_eq!(recovered.interrupted, 0);
        assert!(notices(&store, &agent).is_empty(), "nothing to review: it carries on");
        assert_eq!(recovered.resumed.len(), 1);
        assert_eq!(recovered.resumed[0].envelope, original);
        assert_eq!(recovered.resumed[0].records, vec![record]);
        assert_eq!(recovered.steps.get(&run), Some(&7));

        let crashed = store.recover().unwrap();
        assert!(crashed.resumed.is_empty());
        assert_eq!(crashed.interrupted, 1);
        assert_eq!(notices(&store, &agent)[0].cause, Some(original.id));
    }

    #[test]
    fn a_conversation_that_was_still_running_somewhere_is_reported_and_none_of_it_picked_up() {
        let (_dir, store, agent) = fixture();
        let run = RunId::new();
        let original = asked(&agent, run, "do the work");
        store.append_delivery(&original).unwrap();
        let queued = asked(&agent, run, "and this");
        store.append_delivery(&queued).unwrap();
        store.put_down(&RunLock::new(()).lock(), &[(queued.id, &[])], &[]).unwrap();

        let recovered = store.recover().unwrap();
        assert!(recovered.resumed.is_empty());
        assert_eq!(recovered.interrupted, 1);
        let notices = notices(&store, &agent);
        assert_eq!(notices.len(), 1);
        assert_eq!(notices[0].cause, Some(original.id), "where Try again starts it over");
        assert_eq!(store.recover().unwrap().interrupted, 0, "reported once");
    }

    #[test]
    fn a_message_put_down_after_its_conversation_settled_is_reported_where_it_was_put_down() {
        let (_dir, store, agent) = fixture();
        let run = RunId::new();
        let original = asked(&agent, run, "a correction, taken into another turn");
        store.append_delivery(&original).unwrap();
        store.settle_run(run).unwrap();
        store.put_down(&RunLock::new(()).lock(), &[(original.id, &[])], &[]).unwrap();

        let recovered = store.recover().unwrap();
        assert_eq!(recovered.interrupted, 1);
        assert_eq!(notices(&store, &agent)[0].cause, Some(original.id));
    }

    #[test]
    fn a_message_sent_while_the_host_was_stopping_is_picked_up_and_not_reported() {
        let (_dir, store, agent) = fixture();
        let run = RunId::new();
        let late = asked(&agent, run, "sent during the update");
        store
            .append_put_down(
                &RunLock::new(()).lock(),
                &late,
                Some((0, RunState::new(Default::default()).snapshot())),
            )
            .unwrap();

        let recovered = store.recover().unwrap();
        assert_eq!(recovered.interrupted, 0);
        assert_eq!(recovered.resumed.len(), 1);
        assert_eq!(recovered.resumed[0].envelope, late);
        assert!(recovered.resumed[0].records.is_empty());
    }

    #[test]
    fn a_restart_that_was_not_a_drain_reports_what_a_turn_had_started() {
        let (_dir, store, agent) = fixture();
        let original = asked(&agent, RunId::new(), "do the work");
        store.append_delivery(&original).unwrap();
        store.start_deliveries(&[original.id], original.run_id).unwrap();

        let recovered = store.recover().unwrap();
        assert!(recovered.resumed.is_empty());
        assert_eq!(recovered.interrupted, 1);
    }

    #[test]
    fn a_restart_that_was_not_a_drain_delivers_again_what_no_turn_had_started() {
        let (_dir, store, agent) = fixture();
        let original = asked(&agent, RunId::new(), "do the work");
        store.append_delivery(&original).unwrap();

        let recovered = store.recover().unwrap();
        assert_eq!(recovered.interrupted, 0);
        assert!(notices(&store, &agent).is_empty(), "nothing to review: nothing had read it");
        assert_eq!(recovered.resumed.len(), 1);
        assert_eq!(recovered.resumed[0].envelope, original);
        assert!(recovered.resumed[0].records.is_empty());
        assert!(recovered.steps.is_empty(), "a fresh budget: none of it was spent");

        let again = store.recover().unwrap();
        assert_eq!(again.interrupted, 0);
        assert_eq!(again.resumed.len(), 1);
    }

    #[test]
    fn a_message_put_down_unstarted_and_picked_up_is_delivered_again_after_a_crash() {
        let (_dir, store, agent) = fixture();
        let run = RunId::new();
        let late = asked(&agent, run, "sent during the update");
        store
            .append_put_down(
                &RunLock::new(()).lock(),
                &late,
                Some((0, RunState::new(Default::default()).snapshot())),
            )
            .unwrap();
        assert_eq!(store.recover().unwrap().resumed.len(), 1);

        let crashed = store.recover().unwrap();
        assert_eq!(crashed.interrupted, 0);
        assert_eq!(crashed.resumed.len(), 1);
        assert_eq!(crashed.resumed[0].envelope, late);
    }

    #[test]
    fn a_message_for_a_deleted_agent_is_reported_rather_than_delivered_again() {
        let (_dir, store, agent) = fixture();
        let original = asked(&agent, RunId::new(), "do the work");
        store.append_delivery(&original).unwrap();
        store.discard_agent(agent.id, 1_000).unwrap();

        let recovered = store.recover().unwrap();
        assert!(recovered.resumed.is_empty(), "nobody is left to read it");
        assert_eq!(recovered.interrupted, 1);
    }
}
