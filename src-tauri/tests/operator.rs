mod harness;

use guac_lib::domain::envelope::{Envelope, Intent, Part, Participant, Trust};
use guac_lib::domain::now_ms;
use guac_lib::operator::{
    Answer, Answered, AskChange, ConversationId, Fact, Feed, MessageId, Operator, Response, RunId,
    Say, Seen, FEED_AGE_MS,
};
use guac_lib::runtime::guard::GuardLimits;
use harness::{anyone_said, harness, serve, Script};

#[tokio::test(flavor = "multi_thread")]
async fn keyed_commands_and_feed_resume_keep_each_conversation_with_its_own_reply() {
    let model = serve(|body| {
        if anyone_said(body, "Estimate it") {
            Script::Say("The estimate is ready.".into())
        } else if anyone_said(body, "Picked Large") {
            Script::Say("Thanks. Your large copy is ready.".into())
        } else if anyone_said(body, "Print one copy") {
            Script::AskQuestion {
                question: "Which size?".into(),
                options: vec!["Large".into(), "Small".into()],
            }
        } else {
            Script::Say("The estimate is ready.".into())
        }
    })
    .await;
    let h = harness(&model, &["Pip"], GuardLimits::default());
    let api = Operator::new(h.runtime.clone());
    let start = api.state().unwrap();
    let request = Say {
        key: "test:one".into(),
        agent_id: h.id("Pip"),
        conversation_id: ConversationId("desk/one".into()),
        text: "Print one copy".into(),
    };
    let said = api.say(request.clone()).unwrap();
    assert_eq!(api.say(request.clone()).unwrap(), said);
    assert!(api.say(Say { text: "Different work".into(), ..request.clone() }).is_err());
    h.awaited_request().await;
    let open = api.state().unwrap().asks.pop().unwrap();
    assert_eq!(open.conversation_id, Some(request.conversation_id.clone()));
    let Feed::Events { events, cursor } = api.feed(start.cursor).unwrap() else {
        panic!("fresh feed expired")
    };
    assert!(
        matches!(&events[0].fact, Fact::Ask { change: AskChange::Opened { ask } } if ask == &open)
    );
    let second = api
        .say(Say {
            key: "test:two".into(),
            conversation_id: ConversationId("desk/two".into()),
            text: "Estimate it".into(),
            ..request.clone()
        })
        .unwrap();
    let answer = Answer {
        key: "test:answer".into(),
        ask_id: open.id,
        updated_at: open.updated_at,
        conversation_id: None,
        response: Response::Text { text: "Picked Large".into() },
    };
    assert_eq!(api.answer(answer.clone()).unwrap(), Answered::Accepted);
    assert_eq!(api.answer(answer.clone()).unwrap(), Answered::AlreadyAnswered);
    assert!(api.answer(Answer { response: Response::Choice { index: 1 }, ..answer }).is_err());
    h.settle(said.run_id).await;
    h.settle(second.run_id).await;
    let Feed::Events { events, cursor: end } = api.feed(cursor).unwrap() else {
        panic!("fresh feed expired")
    };
    assert!(events
        .iter()
        .any(|event| matches!(event.fact, Fact::Ask { change: AskChange::Closed { .. } })));
    let replies: Vec<_> = events
        .iter()
        .filter_map(|event| match &event.fact {
            Fact::Reply { run_id, conversation_id, text, .. } => {
                Some((*run_id, conversation_id.as_ref().unwrap().0.as_str(), text.as_str()))
            }
            _ => None,
        })
        .collect();
    assert_eq!(
        replies,
        [
            (said.run_id, "desk/one", "Thanks. Your large copy is ready."),
            (second.run_id, "desk/two", "The estimate is ready.")
        ]
    );
    assert_eq!(api.feed(end).unwrap(), Feed::Events { events: vec![], cursor: end });
    assert!(api
        .state()
        .unwrap()
        .unseen_results
        .iter()
        .any(|outcome| outcome.run_id == said.run_id));
    let seen = Seen { key: "test:seen".into(), run_ids: vec![said.run_id] };
    assert_eq!(api.seen(seen.clone()).unwrap(), vec![said.run_id]);
    assert!(api.seen(seen).unwrap().is_empty());
}

#[tokio::test(flavor = "multi_thread")]
async fn a_failed_feed_write_rolls_back_its_message_and_its_ask() {
    let model = serve(|_| Script::Say("Ready.".into())).await;
    let h = harness(&model, &["Pip"], GuardLimits::default());
    let agent = h.runtime.store().get_agent(h.id("Pip")).unwrap().unwrap();
    let store = h.runtime.store();
    let conn = store.conn().unwrap();
    conn.execute_batch(
        "CREATE TRIGGER fail_feed BEFORE INSERT ON operator_feed
                        BEGIN SELECT RAISE(ABORT, 'test feed failure'); END;",
    )
    .unwrap();
    let message = Envelope {
        id: MessageId::new(),
        run_id: RunId::new(),
        channel_id: agent.id,
        from: Participant::Agent { id: agent.id },
        to: Participant::Human,
        parts: vec![Part::text("Done.")],
        trust: Trust::Peer,
        hop: 0,
        expects_reply: false,
        intent: Intent::Courtesy,
        cause: None,
        created_at: now_ms(),
    };
    assert!(store.append(&message).is_err());
    assert!(store.get_message(message.id).unwrap().is_none());
    let question = guac_lib::domain::approval::Request::Question { options: vec![] };
    assert!(store
        .create_approval(agent.id, agent.group_id, message.run_id, question, "Which size?", &[])
        .is_err());
    assert!(store.pending_approvals(10).unwrap().is_empty());
    conn.execute_batch("DROP TRIGGER fail_feed").unwrap();
    store.append(&message).unwrap();
    let cursor = store.operator_cursor().unwrap();
    assert!(cursor > 0);
    assert_eq!(store.operator_feed(0, now_ms() + FEED_AGE_MS).unwrap(), Feed::Expired { cursor });
    assert!(
        matches!(store.operator_feed(0, now_ms()).unwrap(), Feed::Events { events, .. } if events.len() == 1)
    );
}
