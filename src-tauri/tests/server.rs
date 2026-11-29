#![cfg(feature = "server")]

use std::net::SocketAddr;
use std::path::Path;

use futures_util::StreamExt;
use guac_lib::boot::Paths;
use guac_lib::db::Store;
use guac_lib::domain::envelope::{
    channel_for, Envelope, Intent, NoticeKind, Part, Participant, Trust,
};
use guac_lib::domain::ids::{AgentId, MessageId, RunId};
use guac_lib::domain::outcome::Settled;
use serde_json::{json, Value};

const TOKEN: &str = "a-token-nobody-guessed";

async fn workspace() -> (SocketAddr, tempfile::TempDir) {
    workspace_beside(None).await
}

async fn workspace_beside(updater: Option<std::path::PathBuf>) -> (SocketAddr, tempfile::TempDir) {
    workspace_in(tempfile::tempdir().expect("a temporary workspace"), updater).await
}

async fn workspace_in(
    dir: tempfile::TempDir,
    updater: Option<std::path::PathBuf>,
) -> (SocketAddr, tempfile::TempDir) {
    let bound = bind_workspace(dir.path(), updater).await;
    let addr = bound.addr;
    tokio::spawn(bound.serve());
    (addr, dir)
}

async fn bind_workspace(
    root: &Path,
    updater: Option<std::path::PathBuf>,
) -> guac_lib::server::Bound {
    guac_lib::server::bind(guac_lib::server::Settings {
        root: root.to_path_buf(),
        bind: "127.0.0.1:0".parse().expect("a loopback address"),
        token: TOKEN.to_string(),
        web: None,
        origin: None,
        updater,
        browser: None,
        space: false,
    })
    .await
    .expect("the workspace opens")
}

async fn call(addr: SocketAddr, name: &str, args: Value) -> (u16, Value) {
    let response = reqwest::Client::new()
        .post(format!("http://{addr}/v1/call"))
        .bearer_auth(TOKEN)
        .json(&json!({ "name": name, "args": args }))
        .send()
        .await
        .expect("the daemon answers");
    let status = response.status().as_u16();
    (status, response.json().await.expect("the answer is JSON"))
}

#[tokio::test]
async fn health_answers_while_the_recall_migration_cannot_write() {
    let dir = tempfile::tempdir().unwrap();
    let bound = bind_workspace(dir.path(), None).await;
    let addr = bound.addr;
    let mut conn = rusqlite::Connection::open(Paths::under(dir.path()).db()).unwrap();
    let lock = conn.transaction_with_behavior(rusqlite::TransactionBehavior::Immediate).unwrap();
    let version = || lock.pragma_query_value(None, "user_version", |row| row.get::<_, i32>(0));
    assert_eq!(version().unwrap(), 83, "binding must leave the recall migration pending");

    let server = tokio::spawn(bound.serve());
    let response = reqwest::get(format!("http://{addr}/health")).await.unwrap();
    assert_eq!(response.status(), 200);
    let body: Value = response.json().await.unwrap();
    assert_eq!(body["status"], "ok");
    assert_eq!(version().unwrap(), 83, "health answers while recall still cannot migrate");
    lock.rollback().unwrap();
    server.abort();
}

#[tokio::test]
async fn subscription_catalog_reports_missing_signin_over_the_shared_surface() {
    let (addr, _dir) = workspace().await;
    let (status, body) = call(addr, "subscription_models", json!({})).await;
    assert_eq!(status, 200);
    assert_eq!(body["err"]["kind"], "subscriptionModels");
    assert!(body["err"]["message"].as_str().unwrap().contains("sign in"));
}

#[tokio::test]
async fn a_workspace_on_a_server_answers_the_same_commands_the_window_does() {
    let (addr, _dir) = workspace().await;

    let (status, body) = call(addr, "list_groups", json!({})).await;
    assert_eq!(status, 200);
    let groups = body["ok"].as_array().expect("a list of groups");
    assert_eq!(groups.len(), 1, "a fresh workspace has one group: {body}");

    let (_, body) = call(
        addr,
        "create_agent",
        json!({ "draft": {
            "name": "Pip",
            "avatar": "avocado",
            "color": "#7ab55c",
            "model": "",
            "systemPrompt": "A test agent.",
        }}),
    )
    .await;
    assert!(body["ok"]["id"].is_string(), "the agent came back with an id: {body}");

    let (_, body) = call(addr, "list_agents", json!({})).await;
    let agents = body["ok"].as_array().expect("a roster");
    assert_eq!(agents.len(), 1, "the agent is on the roster: {body}");
    assert_eq!(agents[0]["name"], "Pip");
}

fn recorded_message(
    run_id: RunId,
    from: Participant,
    to: Participant,
    created_at: i64,
    intent: Intent,
    text: &str,
) -> Envelope {
    Envelope {
        id: MessageId::new(),
        run_id,
        channel_id: channel_for(from, to).unwrap(),
        from,
        to,
        parts: vec![Part::Text { text: text.into() }],
        trust: match from {
            Participant::Human => Trust::Operator,
            Participant::Agent { .. } => Trust::Peer,
            Participant::System => Trust::System,
        },
        hop: u16::from(from.is_agent() && to.is_agent()),
        expects_reply: intent == Intent::Work,
        intent,
        cause: None,
        created_at,
    }
}

#[tokio::test]
async fn a_task_read_follows_selected_root_runs_across_conversations() {
    use Intent::{Courtesy, Work};
    use Participant::{Agent, Human, System};

    let (addr, dir) = workspace().await;
    let store = Store::open(&Paths::under(dir.path()).db()).unwrap();
    let (_, lead) = call(
        addr,
        "create_agent",
        json!({ "draft": {
            "name": "Lead",
            "avatar": "avocado",
            "color": "#7ab55c",
            "model": "",
            "systemPrompt": "Coordinate the work.",
        }}),
    )
    .await;
    let channel = serde_json::from_value(lead["ok"]["id"].clone()).unwrap();
    let lead = Agent { id: channel };
    let peer = Agent { id: AgentId::new() };
    let specialist = Agent { id: AgentId::new() };
    let (first, second, foreign, erased, unknown) =
        (RunId::new(), RunId::new(), RunId::new(), RunId::new(), RunId::new());
    let peer_channel = peer.agent_id().unwrap();

    let brief = recorded_message(first, Human, lead, 10, Work, "Compare the options");
    let handoff = recorded_message(first, lead, peer, 11, Work, "Find prices");
    let another_brief = recorded_message(second, Human, lead, 12, Work, "Check the dates");
    let nested = Envelope {
        id: MessageId::from_uuid(uuid::Uuid::from_u128(2)),
        ..recorded_message(first, peer, specialist, 13, Work, "Check train prices")
    };
    let nested_reply = Envelope {
        id: MessageId::from_uuid(uuid::Uuid::from_u128(1)),
        ..recorded_message(first, specialist, peer, 13, Courtesy, "Trains cost $42")
    };
    let reply = recorded_message(first, peer, lead, 15, Courtesy, "Train is cheapest");
    let result = recorded_message(first, lead, Human, 16, Courtesy, "Take the train");
    let notice = Envelope {
        parts: vec![Part::Notice {
            kind: NoticeKind::UpstreamError,
            text: "Could not reply".into(),
            detail: None,
        }],
        cause: Some(another_brief.id),
        ..recorded_message(second, System, lead, 17, Courtesy, "")
    };
    let expected = [brief, handoff, another_brief, nested, nested_reply, reply, result, notice];
    for (i, message) in expected.iter().enumerate() {
        if i == 0 || i == 2 {
            store.append_delivery(message).unwrap();
        } else {
            store.append(message).unwrap();
        }
    }
    let settled = store.settle_run_as(first, Settled::Finished, 4).unwrap().unwrap();
    assert_eq!(settled.agent_id, channel);
    store.settle_run_as(second, Settled::Finished, 4).unwrap().unwrap();

    let unrelated = [
        recorded_message(foreign, Human, peer, 1, Work, "The peer owns this task"),
        recorded_message(foreign, peer, lead, 2, Work, "The lead helps with this task"),
        Envelope {
            cause: Some(expected[0].id),
            ..recorded_message(erased, specialist, peer, 4, Work, "A surviving handoff")
        },
    ];
    for message in &unrelated {
        store.append(message).unwrap();
    }

    let (status, body) =
        call(addr, "task_record", json!({ "channelId": channel, "runId": first })).await;
    assert_eq!(status, 200);
    assert_eq!(
        body["ok"]["messages"],
        json!([&expected[0], &expected[1], &expected[3], &expected[4], &expected[5], &expected[6]])
    );
    assert_eq!(body["ok"]["resultId"], json!(expected[6].id));

    let (_, body) =
        call(addr, "task_record", json!({ "channelId": channel, "runId": second })).await;
    assert_eq!(body["ok"]["messages"], json!([&expected[2], &expected[7]]));
    assert!(body["ok"]["resultId"].is_null());
    let (_, body) =
        call(addr, "task_record", json!({ "channelId": peer_channel, "runId": foreign })).await;
    assert_eq!(body["ok"]["messages"], json!(unrelated[..2]));
    for (owner, run) in
        [(channel, foreign), (peer_channel, first), (peer_channel, erased), (channel, unknown)]
    {
        let (_, body) =
            call(addr, "task_record", json!({ "channelId": owner, "runId": run })).await;
        assert!(body["ok"].is_null());
    }
}

#[tokio::test]
async fn an_oversized_task_returns_its_result_identity_without_a_partial_history() {
    let (addr, dir) = workspace().await;
    let (_, agent) = call(
        addr,
        "create_agent",
        json!({ "draft": {
            "name": "Lead",
            "avatar": "avocado",
            "color": "#7ab55c",
            "model": "",
            "systemPrompt": "Coordinate the work.",
        }}),
    )
    .await;
    let channel = serde_json::from_value(agent["ok"]["id"].clone()).unwrap();
    let run = RunId::new();
    let args = || json!({ "channelId": channel, "runId": run });

    let store = Store::open(&Paths::under(dir.path()).db()).unwrap();
    let to = Participant::Agent { id: channel };
    let root = recorded_message(run, Participant::Human, to, 0, Intent::Work, "A long task");
    store.append(&root).unwrap();
    for at in 1..2_000 {
        store
            .append(&recorded_message(run, Participant::System, to, at, Intent::Courtesy, "Update"))
            .unwrap();
    }
    let (_, body) = call(addr, "task_record", args()).await;
    assert_eq!(body["ok"]["messages"].as_array().unwrap().len(), 2_000);
    assert_eq!(body["ok"]["messages"][0]["id"], json!(root.id));

    let result =
        recorded_message(run, to, Participant::Human, 2_000, Intent::Courtesy, "Final result");
    store.append(&result).unwrap();
    store.settle_run_as(run, Settled::Finished, 4).unwrap().unwrap();
    let (_, body) = call(addr, "task_record", args()).await;
    assert!(body["ok"]["messages"].is_null());
    assert_eq!(body["ok"]["resultId"], json!(result.id));
}

#[tokio::test]
async fn a_server_refuses_what_it_cannot_do_and_says_what_to_do_instead() {
    let (addr, _dir) = workspace().await;

    let refusals = [("save_file", json!({ "digest": "0".repeat(64), "name": "notes.txt" }))];

    for (name, args) in refusals {
        let (status, body) = call(addr, name, args).await;
        assert_eq!(status, 200, "a refusal is not an HTTP failure: {name}");
        assert_eq!(body["err"]["kind"], "notHere", "{name} refused for the wrong reason: {body}");
        let said = body["err"]["message"].as_str().unwrap_or_default();
        assert!(said.contains("server"), "{name} does not say where it is running: {said}");
        assert!(
            said.contains(" or ") || said.contains("instead") || said.contains(", and "),
            "{name} refuses without offering a way forward: {said}"
        );
    }
}

#[tokio::test]
async fn nothing_is_reachable_without_the_token() {
    let (addr, _dir) = workspace().await;
    let client = reqwest::Client::new();

    let health = client.get(format!("http://{addr}/health")).send().await.expect("a health check");
    assert_eq!(health.status(), 200);
    let health: Value = health.json().await.unwrap();
    assert_eq!(health["version"], env!("CARGO_PKG_VERSION"));
    assert_eq!(health["apiGeneration"], guac_lib::updates::protocol().generation);
    let updates =
        client.get(format!("http://{addr}/v1/updates?refresh=true")).send().await.unwrap();
    assert_eq!(updates.status(), 401, "release checks require workspace authorization");

    for token in [None, Some("not-the-token")] {
        let mut request = client
            .post(format!("http://{addr}/v1/call"))
            .json(&json!({ "name": "list_agents", "args": {} }));
        if let Some(token) = token {
            request = request.bearer_auth(token);
        }
        let response = request.send().await.expect("the daemon answers");
        assert_eq!(response.status(), 401, "a workspace was reachable with {token:?}");
    }
}

#[tokio::test]
async fn an_event_reaches_a_client_that_is_not_a_webview() {
    let (addr, _dir) = workspace().await;

    let (mut socket, _) =
        tokio_tungstenite::connect_async(format!("ws://{addr}/v1/events?token={TOKEN}"))
            .await
            .expect("the event socket opens");

    call(
        addr,
        "create_agent",
        json!({ "draft": {
            "name": "Pip",
            "avatar": "avocado",
            "color": "#7ab55c",
            "model": "",
            "systemPrompt": "A test agent.",
        }}),
    )
    .await;

    let deadline = tokio::time::Instant::now() + std::time::Duration::from_secs(10);
    let mut kinds = Vec::new();
    loop {
        let left = deadline.saturating_duration_since(tokio::time::Instant::now());
        assert!(!left.is_zero(), "no roster event arrived; saw {kinds:?}");
        let Ok(Some(Ok(message))) = tokio::time::timeout(left, socket.next()).await else {
            panic!("the socket closed before the roster changed; saw {kinds:?}");
        };
        let Ok(text) = message.into_text() else { continue };
        let Ok(event) = serde_json::from_str::<Value>(&text) else { continue };
        let kind = event["type"].as_str().unwrap_or_default().to_string();
        if kind == "agentsChanged" {
            break;
        }
        kinds.push(kind);
    }

    let _ = socket.close(None).await;
}

async fn next_of_kind(
    socket: &mut tokio_tungstenite::WebSocketStream<
        tokio_tungstenite::MaybeTlsStream<tokio::net::TcpStream>,
    >,
    wanted: &str,
) -> Value {
    next_where(socket, wanted, |event| event["type"] == wanted).await
}

async fn next_where(
    socket: &mut tokio_tungstenite::WebSocketStream<
        tokio_tungstenite::MaybeTlsStream<tokio::net::TcpStream>,
    >,
    wanted: &str,
    matches: impl Fn(&Value) -> bool,
) -> Value {
    let deadline = tokio::time::Instant::now() + std::time::Duration::from_secs(10);
    loop {
        let left = deadline.saturating_duration_since(tokio::time::Instant::now());
        assert!(!left.is_zero(), "no {wanted} event arrived");
        let Ok(Some(Ok(message))) = tokio::time::timeout(left, socket.next()).await else {
            panic!("the socket closed before {wanted} arrived");
        };
        let Ok(text) = message.into_text() else { continue };
        let Ok(event) = serde_json::from_str::<Value>(&text) else { continue };
        if matches(&event) {
            return event;
        }
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_settings_change_reaches_every_client_and_two_at_once_both_land() {
    let (addr, _dir) = workspace().await;
    let (mut other, _) =
        tokio_tungstenite::connect_async(format!("ws://{addr}/v1/events?token={TOKEN}"))
            .await
            .expect("the event socket opens");

    call(addr, "update_settings", json!({ "patch": { "apiKey": "sk-secret-value" } })).await;
    let event = next_of_kind(&mut other, "settingsChanged").await;
    assert_eq!(event["settings"]["apiKeySet"], true);
    assert!(!event.to_string().contains("sk-secret-value"), "a key crossed the socket: {event}");

    for round in 0..40 {
        let name = format!("Operator {round}");
        let model = format!("vendor/model-{round}");
        let (a, b) = tokio::join!(
            call(addr, "update_settings", json!({ "patch": { "operatorName": name } })),
            call(addr, "update_settings", json!({ "patch": { "defaultModel": model } })),
        );
        assert_eq!(a.0, 200, "{a:?}");
        assert_eq!(b.0, 200, "{b:?}");
        let (_, now) = call(addr, "get_settings", json!({})).await;
        assert_eq!(now["ok"]["operatorName"], name, "round {round}: {now}");
        assert_eq!(now["ok"]["defaultModel"], model, "round {round}: {now}");
    }
    let _ = other.close(None).await;
}

#[tokio::test]
async fn a_connector_run_as_a_program_on_the_host_is_tested_and_added_like_any_other() {
    let (addr, _dir) = workspace().await;
    let command =
        format!("stdio:python3 {}/tests/fixtures/mcp-stdio.py", env!("CARGO_MANIFEST_DIR"));
    let env = json!([{ "name": "FIXTURE_TOKEN", "value": "a-secret-value" }]);

    let (status, report) =
        call(addr, "probe_server", json!({ "url": command, "headers": env })).await;
    assert_eq!(status, 200, "{report}");
    assert!(report["ok"]["transport"].as_str().unwrap().starts_with("stdio"), "{report}");
    assert_eq!(report["ok"]["tools"], json!(["echo", "whoami", "fail"]));

    let (_, groups) = call(addr, "list_groups", json!({})).await;
    let group = groups["ok"][0]["id"].clone();
    let (status, added) = call(
        addr,
        "add_plugin",
        json!({ "groupId": group, "name": "fixture", "url": command, "headers": env }),
    )
    .await;
    assert_eq!(status, 200, "{added}");
    assert!(!added.to_string().contains("a-secret-value"), "a value came back: {added}");
    assert!(added.to_string().contains("FIXTURE_TOKEN"), "the name is shown: {added}");

    let (_, refused) = call(
        addr,
        "add_plugin",
        json!({ "groupId": group, "name": "other", "url": command, "key": "sk-x" }),
    )
    .await;
    assert_eq!(refused["err"]["kind"], "validation", "{refused}");
    assert!(refused["err"]["message"].as_str().unwrap().contains("environment variable"));
}

#[tokio::test]
async fn the_host_lists_its_own_tools_from_what_agents_are_sent() {
    let (addr, _dir) = workspace().await;
    let (status, body) = call(addr, "builtin_tools", json!({})).await;
    assert_eq!(status, 200, "{body}");
    let tools = body["ok"].as_array().expect("a list");
    let named = |name: &str| tools.iter().find(|tool| tool["name"] == name).cloned();
    assert!(named("notebook").is_some_and(|tool| tool["needs"].is_null()), "{body}");
    assert_eq!(named("browse").unwrap()["needs"], "a browser");
}

#[tokio::test]
async fn the_operators_quick_actions_reach_every_window() {
    let (addr, _dir) = workspace().await;
    let (mut other, _) =
        tokio_tungstenite::connect_async(format!("ws://{addr}/v1/events?token={TOKEN}"))
            .await
            .expect("the event socket opens");

    let (status, body) = call(
        addr,
        "add_quick_action",
        json!({ "label": "Calendar", "does": { "kind": "open", "place": { "kind": "calendar" } } }),
    )
    .await;
    assert_eq!(status, 200, "{body}");
    let id = body["ok"]["quickActions"][0]["id"].as_str().expect("an id").to_string();
    assert_eq!(body["ok"]["quickActions"][0]["addedBy"], "the operator");
    let event = next_of_kind(&mut other, "settingsChanged").await;
    assert_eq!(event["settings"]["quickActions"][0]["label"], "Calendar");

    let (_, refused) = call(
        addr,
        "add_quick_action",
        json!({ "label": "Ghost", "does": {
            "kind": "message", "agentId": uuid::Uuid::new_v4(), "text": "hello",
        }}),
    )
    .await;
    assert_eq!(refused["err"]["kind"], "notFound", "{refused}");

    let (_, removed) = call(addr, "remove_quick_action", json!({ "id": id })).await;
    assert_eq!(removed["ok"]["quickActions"], json!([]));
    let _ = other.close(None).await;
}

#[tokio::test]
async fn a_page_is_pinned_resized_and_taken_off_the_bar_with_its_deletion() {
    let (addr, dir) = workspace().await;
    let (mut other, _) =
        tokio_tungstenite::connect_async(format!("ws://{addr}/v1/events?token={TOKEN}"))
            .await
            .expect("the event socket opens");
    let (_, rae) = call(
        addr,
        "create_agent",
        json!({"draft": {
            "name":"Rae", "avatar":"avocado", "color":"#7ab55c", "model":"", "systemPrompt":"Test"
        }}),
    )
    .await;
    let rae_id: guac_lib::domain::ids::AgentId = rae["ok"]["id"].as_str().unwrap().parse().unwrap();
    let crew = rae["ok"]["groupId"].as_str().unwrap().parse().unwrap();
    let store = guac_lib::db::Store::open(&dir.path().join("data/guac.db")).unwrap();
    let draft = |condensed| guac_lib::db::ArtifactDraft {
        title: "Open PRs",
        page: "<p>the board</p>",
        sources: &[],
        condensed,
        note: "",
    };
    let page = store.create_artifact(crew, rae_id, "Rae", draft(Some("<b>3 open</b>"))).unwrap();
    let plain = store.create_artifact(crew, rae_id, "Rae", draft(None)).unwrap();

    let (_, refused) =
        call(addr, "pin_artifact", json!({ "id": plain.id, "width": "narrow" })).await;
    assert_eq!(refused["err"]["kind"], "validation", "{refused}");
    assert!(refused["err"]["message"].as_str().unwrap().contains("condensed view"), "{refused}");

    let (status, pinned) =
        call(addr, "pin_artifact", json!({ "id": page.id, "width": "narrow" })).await;
    assert_eq!(status, 200, "{pinned}");
    assert_eq!(
        pinned["ok"]["widgets"],
        json!([{ "artifactId": page.id, "width": "narrow", "everyMinutes": 5, "addedBy": "the operator" }])
    );
    let event = next_of_kind(&mut other, "settingsChanged").await;
    assert_eq!(event["settings"]["widgets"][0]["artifactId"], json!(page.id), "every window hears");

    let (_, wide) = call(addr, "pin_artifact", json!({ "id": page.id, "width": "wide" })).await;
    assert_eq!(wide["ok"]["widgets"][0]["width"], "wide", "pinning again resizes in place");
    assert_eq!(wide["ok"]["widgets"].as_array().unwrap().len(), 1);

    let (_, drawn) = call(addr, "artifact_condensed", json!({ "id": page.id })).await;
    assert_eq!(drawn["ok"]["page"], "<b>3 open</b>");
    assert_eq!(drawn["ok"]["artifact"]["title"], "Open PRs");

    let (_, deleted) = call(addr, "delete_artifact", json!({ "id": page.id })).await;
    assert!(deleted.get("err").is_none(), "{deleted}");
    let (_, settings) = call(addr, "get_settings", json!({})).await;
    assert_eq!(settings["ok"]["widgets"], json!([]), "a pin does not outlive its page");

    let (_, missing) = call(addr, "unpin_artifact", json!({ "id": page.id })).await;
    assert!(
        missing["err"]["message"].as_str().unwrap().contains("not on the status bar"),
        "{missing}"
    );
    let _ = other.close(None).await;
}

#[tokio::test]
async fn skills_are_written_read_and_announced_over_the_hosted_surface() {
    let (addr, _dir) = workspace().await;
    let (mut socket, _) =
        tokio_tungstenite::connect_async(format!("ws://{addr}/v1/events?token={TOKEN}"))
            .await
            .expect("the event socket opens");

    let workspace = json!({ "kind": "workspace" });
    let (status, body) = call(
        addr,
        "save_skill",
        json!({ "scope": workspace, "draft": {
            "name": "house-style", "description": "When writing anything", "body": "Plain words.",
        }}),
    )
    .await;
    assert_eq!(status, 200, "{body}");
    assert_eq!(body["ok"]["scope"]["kind"], "workspace");
    let event = next_of_kind(&mut socket, "skillsChanged").await;
    assert_eq!(event["scope"]["kind"], "workspace");

    let (_, listed) = call(addr, "list_skills", json!({ "scope": workspace })).await;
    let listed = listed["ok"].as_array().expect("a list").clone();
    let names: Vec<_> = listed.iter().filter_map(|s| s["name"].as_str()).collect();
    for starter in guac_lib::skills::STARTERS.iter().map(|(name, _)| *name) {
        assert!(names.contains(&starter), "{starter} missing from {names:?}");
    }
    let house = listed.iter().find(|s| s["name"] == "house-style").expect("the new skill");
    assert_eq!(house["body"], "");
    assert_eq!(house["files"], json!([]));
    let (_, read) =
        call(addr, "read_skill", json!({ "scope": workspace, "name": "house-style" })).await;
    assert_eq!(read["ok"]["body"], "Plain words.");

    let (_, bundled) = call(addr, "list_skills", json!({ "scope": { "kind": "bundled" } })).await;
    assert!(bundled["ok"].as_array().unwrap().iter().any(|s| s["name"] == "guaca"));
    let (_, refused) = call(
        addr,
        "save_skill",
        json!({ "scope": workspace, "draft": { "name": "guaca", "description": "x", "body": "y" }}),
    )
    .await;
    assert_eq!(refused["err"]["kind"], "validation", "{refused}");

    let ghost = json!({ "kind": "crew", "groupId": uuid::Uuid::new_v4() });
    let (_, refused) = call(
        addr,
        "save_skill",
        json!({ "scope": ghost, "draft": { "name": "x", "description": "x", "body": "y" }}),
    )
    .await;
    assert_eq!(refused["err"]["kind"], "notFound", "{refused}");

    let (_, deleted) =
        call(addr, "delete_skill", json!({ "scope": workspace, "name": "house-style" })).await;
    assert_eq!(deleted["ok"], true);
    let _ = socket.close(None).await;
}

#[tokio::test]
async fn renaming_a_skill_that_carries_files_carries_them_to_the_new_name() {
    let (addr, dir) = workspace().await;
    let workspace = json!({ "kind": "workspace" });
    let folder = dir.path().join("data/skills/workspace/grill-me");
    std::fs::create_dir_all(folder.join("references")).unwrap();
    std::fs::write(folder.join("references/rounds.md"), "# Rounds").unwrap();

    let (status, body) = call(
        addr,
        "save_skill",
        json!({ "scope": workspace, "draft": {
            "name": "grill", "description": "When grilling", "body": "Ask in rounds.",
            "previous": "grill-me",
        }}),
    )
    .await;
    assert_eq!(status, 200, "{body}");
    assert_eq!(body["ok"]["files"], json!(["LICENSE.txt", "references/rounds.md"]));
    let (_, gone) =
        call(addr, "read_skill", json!({ "scope": workspace, "name": "grill-me" })).await;
    assert_eq!(gone["err"]["kind"], "notFound", "{gone}");
}

#[tokio::test]
async fn a_client_on_a_different_build_is_told_which_of_them_is_wrong() {
    let (addr, _dir) = workspace().await;

    let (status, body) = call(addr, "summon_kraken", json!({})).await;
    assert_eq!(status, 404);
    assert_eq!(body["err"]["kind"], "unknownCommand");
    let said = body["err"]["message"].as_str().unwrap_or_default();
    assert!(said.contains("summon_kraken"), "it does not name the command: {said}");
    assert!(said.contains("update"), "it does not say what to do: {said}");

    let (status, body) = call(addr, "agent_memory", json!({ "wrongField": 1 })).await;
    assert_eq!(status, 400);
    assert_eq!(body["err"]["kind"], "badArguments");
    assert!(
        body["err"]["message"].as_str().unwrap_or_default().contains("agent_memory"),
        "it does not name the command: {body}"
    );

    let body: Value = reqwest::Client::new()
        .post(format!("http://{addr}/v1/call"))
        .bearer_auth(TOKEN)
        .json(&json!({
            "name": "summon_kraken",
            "args": {},
            "client": { "version": "0.0.1", "desktop": true },
        }))
        .send()
        .await
        .expect("the daemon answers")
        .json()
        .await
        .expect("the answer is JSON");
    let said = body["err"]["message"].as_str().unwrap_or_default();
    assert!(said.contains("Guaca 0.0.1"), "it does not name the app's version: {said}");
    assert!(said.contains("download the latest Guaca"), "it does not say which side: {said}");
}

#[tokio::test]
async fn a_browser_hands_a_document_over_as_bytes_and_reads_it_back_by_digest() {
    let (addr, _dir) = workspace().await;
    let token = TOKEN;
    let client = reqwest::Client::new();

    let refused = client
        .post(format!("http://{addr}/v1/upload?name=brief.txt"))
        .body("hello")
        .send()
        .await
        .unwrap();
    assert_eq!(refused.status(), 401);

    let stored: serde_json::Value = client
        .post(format!("http://{addr}/v1/upload?name=brief.txt"))
        .bearer_auth(token)
        .body("hello, box")
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    let file = &stored["ok"];
    assert_eq!(file["name"], "brief.txt", "{stored}");
    assert_eq!(file["bytes"], 10, "{stored}");
    let digest = file["digest"].as_str().expect("a digest");

    let back = client
        .get(format!("http://{addr}/v1/file/{digest}/brief.txt?token={token}"))
        .send()
        .await
        .unwrap();
    assert_eq!(back.status(), 200);
    assert_eq!(back.text().await.unwrap(), "hello, box");

    let big = vec![b'x'; 25 * 1024 * 1024 + 1];
    let refused = client
        .post(format!("http://{addr}/v1/upload?name=huge.bin"))
        .bearer_auth(token)
        .body(big)
        .send()
        .await
        .unwrap();
    assert_eq!(refused.status(), 422, "{}", refused.text().await.unwrap_or_default());
}

#[tokio::test]
async fn a_box_does_not_forward_files_from_its_own_disk() {
    let (addr, _dir) = workspace().await;
    let (status, body) = call(
        addr,
        "forward_files",
        json!({ "origin": "http://elsewhere", "token": "t", "paths": ["/etc/hosts"] }),
    )
    .await;
    assert_eq!(body["err"]["kind"], "notHere", "{status} {body}");
    let said = body["err"]["message"].as_str().unwrap_or_default();
    assert!(said.contains("server"), "{said}");
}

#[tokio::test]
async fn a_page_an_agent_wrote_is_served_on_this_origin_under_the_same_policy() {
    let (addr, _dir) = workspace().await;
    let (status, body) = call(
        addr,
        "frame_artifact",
        json!({ "html": "<h1>hi</h1><script>guaca.answer(1)</script>" }),
    )
    .await;
    assert_eq!(status, 200, "{body}");
    let id = body["ok"]["id"].as_str().expect("an id");
    let ticket = body["ok"]["ticket"].as_str().expect("a scoped ticket");
    assert_ne!(ticket, TOKEN);

    let client = reqwest::Client::new();
    let refused = client.get(format!("http://{addr}/v1/artifact/{id}")).send().await.unwrap();
    assert_eq!(refused.status(), 401);

    let page =
        client.get(format!("http://{addr}/v1/artifact/{id}?token={ticket}")).send().await.unwrap();
    assert_eq!(page.status(), 200);
    let csp = page.headers().get("content-security-policy").expect("the policy rides along");
    assert!(csp.to_str().unwrap().contains("sandbox allow-scripts"));
    let text = page.text().await.unwrap();
    assert!(text.contains("guaca.answer"), "the bridge is prepended: {text}");
    assert!(text.contains("<h1>hi</h1>"));

    let gone = client
        .get(format!("http://{addr}/v1/artifact/{}?token={TOKEN}", "0".repeat(64)))
        .send()
        .await
        .unwrap();
    assert_eq!(gone.status(), 401);
}

#[tokio::test]
async fn a_screen_is_reached_by_a_ticket_for_that_sandbox_and_relayed_to_the_viewer() {
    let (addr, _dir) = workspace().await;
    let client = reqwest::Client::new();

    let wrong = client
        .get(format!("http://{addr}/v1/screen/{}/sbx/6080/viewer.html", "f".repeat(64)))
        .send()
        .await
        .unwrap();
    assert_eq!(wrong.status(), 404);
    assert!(wrong.text().await.unwrap().contains("not a screen"));

    let ticket = guac_lib::commands::screen_ticket(TOKEN, "sbx");
    let relayed = client
        .get(format!("http://{addr}/v1/screen/{ticket}/sbx/6080/viewer.html?autoconnect=1"))
        .send()
        .await
        .unwrap();
    assert_eq!(relayed.status(), 404);
    assert!(relayed.text().await.unwrap().contains("No computer is registered"));
}

#[tokio::test]
async fn a_sign_in_nobody_is_waiting_for_is_told_so_at_the_door() {
    let (addr, _dir) = workspace().await;
    let client = reqwest::Client::new();
    let page = client
        .get(format!("http://{addr}/v1/oauth/callback?state=stale&code=x"))
        .send()
        .await
        .unwrap();
    assert_eq!(page.status(), 404);
    assert!(page.text().await.unwrap().contains("Not a sign-in"));
}

#[tokio::test]
async fn a_stored_file_is_reachable_by_its_digest() {
    let (addr, dir) = workspace().await;
    let client = reqwest::Client::new();

    let body = b"the quick brown fox";
    let digest = {
        use sha2::Digest;
        format!("{:x}", sha2::Sha256::digest(body))
    };
    let (prefix, rest) = digest.split_at(2);
    let holding = dir.path().join("data/files").join(prefix);
    std::fs::create_dir_all(&holding).expect("the file store");
    std::fs::write(holding.join(rest), body).expect("a stored file");

    let url = format!("http://{addr}/v1/file/{digest}/notes.txt");

    let refused = client.get(&url).send().await.expect("an answer");
    assert_eq!(refused.status(), 401, "the file route did not match at all");

    let served = client.get(&url).query(&[("token", TOKEN)]).send().await.expect("an answer");
    assert_eq!(served.status(), 200);
    assert_eq!(served.headers()["content-type"], "text/plain");
    assert_eq!(served.bytes().await.expect("the bytes").as_ref(), body);

    let missing = client
        .get(format!("http://{addr}/v1/file/{}/notes.txt", "0".repeat(64)))
        .query(&[("token", TOKEN)])
        .send()
        .await
        .expect("an answer");
    assert_eq!(missing.status(), 404);
}

#[tokio::test]
async fn desktop_downloads_backend_attachments_to_the_client_disk() {
    let (addr, backend) = workspace().await;
    let client = tempfile::tempdir().unwrap();
    let downloads = client.path().join("Downloads");
    let files = guac_lib::files::FileStore::new(backend.path().join("data/files"));
    let origin = format!("http://{addr}");
    let brief = files.put("brief.md", b"# The brief\n").unwrap();

    for (token, digest, expected) in [
        ("wrong", brief.digest.clone(), "access key"),
        (TOKEN, "0".repeat(64), "no longer"),
        (TOKEN, "../invalid".into(), "invalid content address"),
    ] {
        let error =
            guac_lib::files::download(&origin, token, &digest, &brief.name, downloads.clone())
                .await
                .unwrap_err();
        assert!(error.contains(expected), "{error}");
        assert!(!downloads.exists(), "a failed download must not create a file");
    }

    for (name, body) in [
        ("brief.md", b"# The brief\n".as_slice()),
        ("quarter report.pdf", b"%PDF-1.7\n".as_slice()),
        ("bundle.zip", b"PK\x03\x04\x00\xff".as_slice()),
    ] {
        let stored = files.put(name, body).unwrap();
        let save =
            || guac_lib::files::download(&origin, TOKEN, &stored.digest, name, downloads.clone());
        let (first, second) = tokio::join!(save(), save());
        let first = first.unwrap();
        let second = second.unwrap();
        assert_ne!(first, second, "concurrent copies must keep separate names");
        assert_eq!(first.parent(), Some(downloads.as_path()));
        assert_eq!(std::fs::read(first).unwrap(), body);
        assert_eq!(std::fs::read(second).unwrap(), body);
    }
}

#[tokio::test]
async fn the_desktop_can_preflight_a_command() {
    let (addr, _dir) = workspace().await;
    let response = reqwest::Client::new()
        .request(reqwest::Method::OPTIONS, format!("http://{addr}/v1/call"))
        .header("origin", "tauri://localhost")
        .header("access-control-request-method", "POST")
        .header("access-control-request-headers", "authorization,content-type")
        .send()
        .await
        .unwrap();
    assert!(
        response.status().is_success(),
        "preflight: {} {:?}",
        response.status(),
        response.headers()
    );
    assert!(response.headers().contains_key("access-control-allow-origin"));
}

#[tokio::test]
async fn an_html_attachment_cannot_run_on_the_workspace_origin() {
    let (addr, _dir) = workspace().await;
    let client = reqwest::Client::new();
    let stored: Value = client
        .post(format!("http://{addr}/v1/upload?name=report.html"))
        .bearer_auth(TOKEN)
        .body("<script>document.title=localStorage.getItem('guaca.workspace.token')</script>")
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    let digest = stored["ok"]["digest"].as_str().unwrap();
    let response = client
        .get(format!("http://{addr}/v1/file/{digest}/report.html?token={TOKEN}"))
        .send()
        .await
        .unwrap();
    let headers = response.headers();
    let sandboxed = headers
        .get("content-security-policy")
        .and_then(|h| h.to_str().ok())
        .is_some_and(|v| v.contains("sandbox"));
    let download = headers
        .get("content-disposition")
        .and_then(|h| h.to_str().ok())
        .is_some_and(|v| v.starts_with("attachment"));
    assert!(sandboxed || download, "active document on workspace origin: {headers:?}");
}

#[tokio::test]
async fn opaque_and_unrelated_origins_cannot_read_the_workspace() {
    let (addr, _dir) = workspace().await;
    for origin in ["null", "https://unrelated.example", "https://tauri.localhost.evil.example"] {
        let response = reqwest::Client::new()
            .get(format!("http://{addr}/health"))
            .header("origin", origin)
            .send()
            .await
            .unwrap();
        assert!(response.headers().get("access-control-allow-origin").is_none());
    }
    let response = reqwest::Client::new()
        .post(format!("http://{addr}/v1/call"))
        .header("origin", "tauri://localhost")
        .json(&json!({"name":"capabilities"}))
        .send()
        .await
        .unwrap();
    assert_eq!(response.status(), 401);
    assert_eq!(response.headers()["access-control-allow-origin"], "tauri://localhost");
}

#[tokio::test]
async fn two_hosts_cannot_run_the_same_workspace() {
    let (_addr, dir) = workspace().await;
    let second = guac_lib::server::bind(guac_lib::server::Settings {
        root: dir.path().to_path_buf(),
        bind: "127.0.0.1:0".parse().unwrap(),
        token: TOKEN.into(),
        web: None,
        origin: None,
        updater: None,
        browser: None,
        space: false,
    })
    .await;
    match second {
        Err(error) => assert!(error.contains("already running"), "{error}"),
        Ok(_) => panic!("a second host started the same actors"),
    }
}

#[tokio::test]
async fn a_host_takes_its_address_before_it_opens_the_workspace_and_its_viewers() {
    let taken = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let addr = taken.local_addr().unwrap();
    let dir = tempfile::tempdir().expect("a temporary workspace");
    let refused = guac_lib::server::bind(guac_lib::server::Settings {
        root: dir.path().to_path_buf(),
        bind: addr,
        token: TOKEN.into(),
        web: None,
        origin: None,
        updater: None,
        browser: None,
        space: false,
    })
    .await;
    match refused {
        Err(error) => assert!(error.contains(&format!("could not listen on {addr}")), "{error}"),
        Ok(_) => panic!("a host started on an address something else holds"),
    }
    let paths = Paths::under(dir.path());
    assert!(!paths.data.exists(), "the workspace opened before the address was held");
    assert!(!paths.db().exists(), "the workspace opened before the address was held");
}

#[tokio::test]
async fn a_model_address_belongs_to_the_backend_network() {
    let (addr, _dir) = workspace().await;
    for endpoint in ["http://127.0.0.1:11434/v1", "http://host.docker.internal:1234/v1"] {
        let (_, body) = call(
            addr,
            "create_group",
            json!({ "draft": {
                "name": endpoint, "inference": { "provider": "compatible", "baseUrl": endpoint }
            }}),
        )
        .await;
        assert!(body["ok"]["id"].is_string(), "{body}");
    }
}

#[tokio::test]
async fn main_calendar_and_webhook_commands_work_on_the_remote_backend() {
    let (addr, _dir) = workspace().await;
    let (_, groups) = call(addr, "list_groups", json!({})).await;
    let group = groups["ok"][0]["id"].as_str().unwrap();
    let (_, created) = call(
        addr,
        "create_occasion",
        json!({"draft": {
            "groupId": group, "title": "Remote calendar", "startsAt": "2026-09-05T15:00:00Z"
        }}),
    )
    .await;
    assert!(created["ok"]["id"].is_string(), "{created}");
    let id = created["ok"]["id"].clone();
    let (_, calendar) =
        call(addr, "calendar", json!({"from":0,"until":4102444800000_i64,"groupId":group})).await;
    assert_eq!(calendar["ok"].as_array().unwrap().len(), 1, "{calendar}");
    let (_, deleted) = call(addr, "delete_occasion", json!({"id":id})).await;
    assert!(deleted.get("ok").is_some(), "{deleted}");
    let (_, address) = call(addr, "webhook_address", json!({})).await;
    assert_eq!(address["ok"]["url"], format!("http://{addr}/events"));
    assert!(address["ok"].get("port").is_none(), "{address}");
    assert!(address["ok"].get("secret").is_none(), "{address}");
    let (_, revealed) = call(addr, "reveal_webhook_secret", json!({})).await;
    let secret = revealed["ok"].as_str().unwrap();
    assert!(!secret.is_empty() && secret != TOKEN);
    let client = reqwest::Client::new();
    let url = format!("http://{addr}/events/test/event");
    assert_eq!(client.post(&url).bearer_auth(TOKEN).send().await.unwrap().status(), 401);
    assert_eq!(client.post(&url).bearer_auth(secret).send().await.unwrap().status(), 404);
    assert_eq!(
        client
            .post(&url)
            .bearer_auth(secret)
            .body(vec![b'x'; 65537])
            .send()
            .await
            .unwrap()
            .status(),
        413
    );
    assert_eq!(
        client
            .post(format!("http://{addr}/v1/call"))
            .bearer_auth(secret)
            .json(&json!({"name":"list_groups"}))
            .send()
            .await
            .unwrap()
            .status(),
        401
    );
}

#[tokio::test]
async fn hosted_webhooks_share_delivery_keys_and_authenticate_before_validation() {
    let (addr, _dir) = workspace().await;
    let (_, agent) = call(addr, "create_agent", json!({ "draft": {
        "name": "Clerk", "avatar": "avocado", "color": "#7ab55c", "model": "", "systemPrompt": "Check."
    }})).await;
    let agent = agent["ok"]["id"].as_str().unwrap();
    let (_, routine) = call(addr, "create_routine", json!({ "agentId": agent, "draft": {
        "name": "Orders", "what": "Check the order", "trigger": "event:shop/order", "inSecs": null
    }})).await;
    let routine = routine["ok"]["id"].as_str().unwrap();
    let (_, revealed) = call(addr, "reveal_webhook_secret", json!({})).await;
    let secret = revealed["ok"].as_str().unwrap();
    let url = format!("http://{addr}/events/shop/order");
    let client = reqwest::Client::new();
    let unsigned = client.post(&url).header("webhook-id", "x".repeat(201)).send().await.unwrap();
    assert_eq!(unsigned.status(), 401);
    assert_eq!(
        unsigned.json::<Value>().await.unwrap()["error"],
        "Send Guaca's webhook secret as `Authorization: Bearer <secret>`. It is on the page of \
         any routine that waits on an event, under Show secret."
    );
    assert_eq!(
        client
            .post(&url)
            .bearer_auth(secret)
            .header("webhook-id", "x".repeat(201))
            .send()
            .await
            .unwrap()
            .status(),
        400
    );
    for _ in 0..2 {
        assert_eq!(
            client
                .post(&url)
                .bearer_auth(secret)
                .header("webhook-id", "delivery")
                .send()
                .await
                .unwrap()
                .status(),
            200
        );
    }
    let (_, history) = call(addr, "routine_runs", json!({ "id": routine })).await;
    assert_eq!(history["ok"].as_array().unwrap().len(), 1);
}

#[tokio::test]
async fn groups_transfer_between_hosts_without_copying_identity() {
    let (source, _source_dir) = workspace().await;
    let (target, _target_dir) = workspace().await;
    let (_, groups) = call(source, "list_groups", json!({})).await;
    let old = groups["ok"][0]["id"].clone();
    let (_, created) = call(source, "create_agent", json!({"draft": {"groupId":old,"name":"Engineer","avatar":"avocado","color":"#7ab55c","model":"","systemPrompt":"Check before changing code.","skills":[]}})).await;
    assert!(created.get("ok").is_some(), "{created}");
    let (_, exported) = call(source, "export_group", json!({"id":old})).await;
    assert_eq!(exported["ok"]["format"], "guaca-group", "{exported}");
    let (_, imported) =
        call(target, "import_group", json!({"archive":exported["ok"],"name":"Imported crew"}))
            .await;
    assert_eq!(imported["ok"]["name"], "Imported crew", "{imported}");
    assert_ne!(imported["ok"]["id"], old);
    let (_, agents) = call(target, "list_agents", json!({})).await;
    assert_eq!(agents["ok"][0]["name"], "Engineer");
    assert_ne!(agents["ok"][0]["id"], created["ok"]["id"]);
    let (_, hints) = call(target, "group_reconnect", json!({"id":imported["ok"]["id"]})).await;
    assert_eq!(hints["ok"], json!([]));
}

#[tokio::test]
async fn secrets_are_write_only_and_manageable_over_the_hosted_surface() {
    let (addr, dir) = workspace().await;
    let (_, groups) = call(addr, "list_groups", json!({})).await;
    let group = &groups["ok"][0]["id"];
    let (_, agent) = call(addr, "create_agent", json!({"draft":{
        "name":"Deployer", "avatar":"avocado", "color":"#7ab55c", "model":"", "systemPrompt":"Test"
    }})).await;
    let agent = &agent["ok"]["id"];
    let (_, saved) = call(
        addr,
        "create_connector",
        json!({"draft":{
            "groupId":group, "service":"Cloudflare", "account":"", "envVar":"CLOUDFLARE_API_TOKEN",
            "secret":"a-private-deployment-token", "agents":[agent]
        }}),
    )
    .await;
    assert_eq!(saved["ok"]["agents"], json!([agent]));
    assert_eq!(saved["ok"]["secretSet"], true);
    assert!(!saved.to_string().contains("a-private-deployment-token"));
    assert_eq!(saved["ok"]["secretHint"], "");
    let id = &saved["ok"]["id"];
    let (_, rejected) =
        call(addr, "update_connector", json!({"id":id, "agents":[], "secret":""})).await;
    assert!(rejected.get("err").is_some());
    let (_, changed) = call(
        addr,
        "update_connector",
        json!({"id":id, "agents":[], "secret":"  rotated-private-token\n"}),
    )
    .await;
    assert!(changed.get("ok").is_some(), "{changed}");
    let db = rusqlite::Connection::open(guac_lib::boot::Paths::under(dir.path()).db()).unwrap();
    let stored: String = db
        .query_row("SELECT secret FROM connectors WHERE id=?1", [id.as_str().unwrap()], |row| {
            row.get(0)
        })
        .unwrap();
    assert_eq!(stored, "rotated-private-token", "rotation trims pasted whitespace like creation");
    let (_, listed) = call(addr, "group_connectors", json!({"groupId":group})).await;
    assert_eq!(listed["ok"][0]["agents"], json!([]));
    assert!(!listed.to_string().contains("rotated-private-token"));
    call(addr, "delete_connector", json!({"id":id})).await;
    let (_, listed) = call(addr, "group_connectors", json!({"groupId":group})).await;
    assert_eq!(listed["ok"], json!([]));
}

#[tokio::test]
async fn a_host_without_an_updater_says_so_and_refuses_to_update() {
    let (addr, _dir) = workspace().await;
    let http = reqwest::Client::new();
    let status = http.get(format!("http://{addr}/v1/host")).send().await.unwrap();
    assert_eq!(status.status(), 401, "what a box runs is the operator's business");
    let status: Value = http
        .get(format!("http://{addr}/v1/host"))
        .bearer_auth(TOKEN)
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    assert_eq!(status, json!({ "managed": false }));
    let refused = http
        .post(format!("http://{addr}/v1/host/update"))
        .bearer_auth(TOKEN)
        .json(&json!({ "version": "9.9.9" }))
        .send()
        .await
        .unwrap();
    assert_eq!(refused.status(), 404);
    let body: Value = refused.json().await.unwrap();
    assert!(body["err"]["message"].as_str().unwrap().contains("update instructions"), "{body}");
}

#[derive(Clone, Default)]
struct Captured(std::sync::Arc<std::sync::Mutex<Vec<u8>>>);

impl std::io::Write for Captured {
    fn write(&mut self, bytes: &[u8]) -> std::io::Result<usize> {
        self.0.lock().unwrap().extend_from_slice(bytes);
        Ok(bytes.len())
    }
    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

fn captured_log() -> &'static Captured {
    static LOG: std::sync::OnceLock<Captured> = std::sync::OnceLock::new();
    LOG.get_or_init(|| {
        let captured = Captured::default();
        let sink = captured.clone();
        let subscriber = tracing_subscriber::fmt()
            .with_max_level(tracing::Level::INFO)
            .with_ansi(false)
            .with_writer(move || sink.clone())
            .finish();
        tracing::subscriber::set_global_default(subscriber)
            .expect("nothing else in this binary sets a subscriber");
        captured
    })
}

async fn start_with(space: bool, token: &str) {
    captured_log();
    let dir = tempfile::tempdir().unwrap();
    let bound = guac_lib::server::bind(guac_lib::server::Settings {
        root: dir.path().to_path_buf(),
        bind: "127.0.0.1:0".parse().unwrap(),
        token: token.to_string(),
        web: Some(dir.path().join("web")),
        origin: Some("https://space-test.fly.dev".into()),
        updater: None,
        browser: None,
        space,
    })
    .await
    .expect("the workspace opens");
    drop(bound);
}

#[tokio::test]
async fn a_space_never_writes_its_token_to_the_log_a_box_prints_it_in() {
    let boxed = format!("box-token-{}", uuid::Uuid::new_v4().simple());
    let spaced = format!("space-token-{}", uuid::Uuid::new_v4().simple());
    start_with(false, &boxed).await;
    start_with(true, &spaced).await;
    let log = String::from_utf8_lossy(&captured_log().0.lock().unwrap()).into_owned();
    assert!(log.contains(&boxed), "a box prints its invitation, which is how the log is read here");
    assert!(!log.contains(&spaced), "a space's log is kept by its provider: {log}");
    assert!(
        log.contains("never written to a log") && log.contains("https://space-test.fly.dev"),
        "the space said where to open it instead: {log}"
    );
}

#[tokio::test]
async fn a_space_says_it_is_updated_for_you_and_never_offers_an_install() {
    let dir = tempfile::tempdir().unwrap();
    let bound = guac_lib::server::bind(guac_lib::server::Settings {
        root: dir.path().to_path_buf(),
        bind: "127.0.0.1:0".parse().unwrap(),
        token: TOKEN.to_string(),
        web: None,
        origin: Some("https://space-test.fly.dev".into()),
        updater: None,
        browser: None,
        space: true,
    })
    .await
    .expect("the space opens");
    let addr = bound.addr;
    tokio::spawn(bound.serve());
    let http = reqwest::Client::new();
    let anonymous = http.get(format!("http://{addr}/v1/host")).send().await.unwrap();
    assert_eq!(anonymous.status(), 401, "being a space is the operator's business too");
    let status: Value = http
        .get(format!("http://{addr}/v1/host"))
        .bearer_auth(TOKEN)
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    assert_eq!(status, json!({ "managed": false, "space": true }));
    let refused = http
        .post(format!("http://{addr}/v1/host/update"))
        .bearer_auth(TOKEN)
        .json(&json!({ "version": "9.9.9" }))
        .send()
        .await
        .unwrap();
    assert_eq!(refused.status(), 404);
    let body: Value = refused.json().await.unwrap();
    let said = body["err"]["message"].as_str().unwrap();
    assert!(said.contains("updated for you"), "{body}");
    assert!(!said.contains("instructions"), "a space has no instructions to follow: {body}");
    let (_, capabilities) = call(addr, "capabilities", json!({})).await;
    assert_eq!(
        capabilities["ok"]["localBrowser"], false,
        "a space has no Docker to start a browser beside it, so it never offers one"
    );
}

#[cfg(unix)]
#[tokio::test]
async fn a_box_relays_its_updater_and_only_for_the_token() {
    use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader};
    let sockets = tempfile::tempdir().unwrap();
    let path = sockets.path().join("updater.sock");
    let listener = tokio::net::UnixListener::bind(&path).unwrap();
    let (asked, mut heard) = tokio::sync::mpsc::unbounded_channel::<Value>();
    let updater = tokio::spawn(async move {
        loop {
            let (stream, _) = listener.accept().await.unwrap();
            let (read, mut write) = stream.into_split();
            let mut line = String::new();
            BufReader::new(read).read_line(&mut line).await.unwrap();
            let request: Value = serde_json::from_str(&line).unwrap();
            let reply = if request["ask"] == "update" && request["version"] != "0.3.0" {
                json!({ "err": "The latest release is Guaca 0.3.0, not 9.9.9. Check for updates and review it again." })
            } else {
                json!({ "ok": { "updating": request["ask"] == "update",
                    "running": { "image": "guacad:old", "version": "0.2.0" },
                    "operation": null, "error": null } })
            };
            asked.send(request).unwrap();
            write.write_all(format!("{reply}\n").as_bytes()).await.unwrap();
        }
    });
    let (addr, _dir) = workspace_beside(Some(path)).await;
    let http = reqwest::Client::new();

    let unauthorized = http
        .post(format!("http://{addr}/v1/host/update"))
        .json(&json!({ "version": "0.3.0" }))
        .send()
        .await
        .unwrap();
    assert_eq!(unauthorized.status(), 401);
    assert!(heard.try_recv().is_err(), "nothing reaches the updater without the token");

    let status: Value = http
        .get(format!("http://{addr}/v1/host"))
        .bearer_auth(TOKEN)
        .send()
        .await
        .unwrap()
        .json()
        .await
        .unwrap();
    assert_eq!(status["managed"], true);
    assert_eq!(status["running"]["version"], "0.2.0");
    assert_eq!(heard.recv().await.unwrap(), json!({ "ask": "status" }));

    let accepted = http
        .post(format!("http://{addr}/v1/host/update"))
        .bearer_auth(TOKEN)
        .json(&json!({ "version": "0.3.0" }))
        .send()
        .await
        .unwrap();
    assert_eq!(accepted.status(), 200);
    assert_eq!(accepted.json::<Value>().await.unwrap()["updating"], true);
    let request = heard.recv().await.unwrap();
    assert_eq!(request["ask"], "update");
    assert_eq!(request["version"], "0.3.0");
    uuid::Uuid::parse_str(request["attemptId"].as_str().unwrap()).unwrap();

    let stale = http
        .post(format!("http://{addr}/v1/host/update"))
        .bearer_auth(TOKEN)
        .json(&json!({ "version": "9.9.9" }))
        .send()
        .await
        .unwrap();
    assert_eq!(stale.status(), 409);
    let body: Value = stale.json().await.unwrap();
    assert!(body["err"]["message"].as_str().unwrap().contains("review it again"), "{body}");
    assert_eq!(body["err"]["reason"], "refused", "the updater answered, so nothing started");
    updater.abort();
}

#[cfg(unix)]
#[tokio::test]
async fn a_box_whose_updater_does_not_answer_says_the_outcome_is_unknown() {
    let sockets = tempfile::tempdir().unwrap();
    let (addr, _dir) = workspace_beside(Some(sockets.path().join("nobody.sock"))).await;
    let response = reqwest::Client::new()
        .post(format!("http://{addr}/v1/host/update"))
        .bearer_auth(TOKEN)
        .json(&json!({ "version": "0.3.0" }))
        .send()
        .await
        .unwrap();
    assert_eq!(response.status(), 409);
    let body: Value = response.json().await.unwrap();
    assert_eq!(body["err"]["reason"], "unanswered", "{body}");
    assert!(body["err"]["message"].as_str().unwrap().contains("not answering"), "{body}");
}

#[cfg(unix)]
#[tokio::test]
async fn a_box_relays_the_callers_attempt_id_unchanged() {
    use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader};
    let sockets = tempfile::tempdir().unwrap();
    let path = sockets.path().join("updater.sock");
    let listener = tokio::net::UnixListener::bind(&path).unwrap();
    let updater = tokio::spawn(async move {
        let (stream, _) = listener.accept().await.unwrap();
        let (read, mut write) = stream.into_split();
        let mut line = String::new();
        BufReader::new(read).read_line(&mut line).await.unwrap();
        write.write_all(b"{\"ok\":{\"updating\":true}}\n").await.unwrap();
        serde_json::from_str::<Value>(&line).unwrap()
    });
    let (addr, _dir) = workspace_beside(Some(path)).await;
    let id = uuid::Uuid::new_v4().to_string();
    let response = reqwest::Client::new()
        .post(format!("http://{addr}/v1/host/update"))
        .bearer_auth(TOKEN)
        .json(&json!({ "version": "0.3.0", "attemptId": id }))
        .send()
        .await
        .unwrap();
    assert_eq!(response.status(), 200);
    assert_eq!(updater.await.unwrap()["attemptId"], id);
}

async fn session_cookie(addr: SocketAddr) -> String {
    let client = reqwest::Client::new();
    let response = client
        .post(format!("http://{addr}/v1/auth/session"))
        .bearer_auth(TOKEN)
        .json(&json!({}))
        .send()
        .await
        .expect("the daemon answers");
    assert_eq!(response.status(), 200, "the exchange should succeed");
    let set_cookie =
        response.headers().get("set-cookie").expect("the daemon sets a cookie").to_str().unwrap();
    set_cookie.split(';').next().unwrap().to_string()
}

#[tokio::test]
async fn a_browser_exchanges_its_token_for_a_cookie() {
    let (addr, _dir) = workspace().await;
    let client = reqwest::Client::new();
    let response = client
        .post(format!("http://{addr}/v1/auth/session"))
        .bearer_auth(TOKEN)
        .json(&json!({}))
        .send()
        .await
        .expect("the daemon answers");
    assert_eq!(response.status(), 200);
    let set_cookie =
        response.headers().get("set-cookie").expect("the daemon sets a cookie").to_str().unwrap();
    assert!(set_cookie.starts_with("guaca_session"), "the cookie is named: {set_cookie}");
    assert!(set_cookie.contains("HttpOnly"), "the cookie is HttpOnly: {set_cookie}");
    assert!(set_cookie.contains("SameSite=Strict"), "the cookie is SameSite=Strict: {set_cookie}");
}

#[tokio::test]
async fn a_wrong_token_is_turned_away_with_only_the_fact_that_is_new() {
    let (addr, _dir) = workspace().await;
    let response = reqwest::Client::new()
        .post(format!("http://{addr}/v1/auth/session"))
        .bearer_auth("not-the-token")
        .json(&json!({}))
        .send()
        .await
        .expect("the daemon answers");
    assert_eq!(response.status(), 401);
    let body: Value = response.json().await.expect("a refusal is JSON");
    let said = body["err"]["message"].as_str().expect("a refusal says why");
    assert_eq!(said, "that token was not accepted");
}

#[tokio::test]
async fn a_cookie_authenticates_a_call_without_a_bearer_token() {
    let (addr, _dir) = workspace().await;
    let cookie = session_cookie(addr).await;
    let client = reqwest::Client::new();
    let response = client
        .post(format!("http://{addr}/v1/call"))
        .header("Origin", format!("http://{addr}"))
        .header("Cookie", &cookie)
        .json(&json!({ "name": "list_agents", "args": {} }))
        .send()
        .await
        .expect("the daemon answers");
    assert_eq!(response.status(), 200, "the cookie should authenticate the call");
}

#[tokio::test]
async fn a_state_change_from_another_origin_is_refused_even_with_a_cookie() {
    let (addr, _dir) = workspace().await;
    let cookie = session_cookie(addr).await;
    let client = reqwest::Client::new();
    let response = client
        .post(format!("http://{addr}/v1/call"))
        .header("Origin", "http://evil.example.com")
        .header("Cookie", &cookie)
        .json(&json!({ "name": "list_agents", "args": {} }))
        .send()
        .await
        .expect("the daemon answers");
    assert_eq!(response.status(), 403, "a cross-origin state change should be refused");
}

#[tokio::test]
async fn fallback_origin_rejects_a_default_port_against_a_nondefault_host_port() {
    let (addr, _dir) = workspace().await;
    let cookie = session_cookie(addr).await;
    let response = reqwest::Client::new()
        .post(format!("http://{addr}/v1/call"))
        .header("Origin", format!("http://{}", addr.ip()))
        .header("Cookie", &cookie)
        .json(&json!({ "name": "list_agents", "args": {} }))
        .send()
        .await
        .expect("the daemon answers");
    assert_eq!(response.status(), 403, "different effective ports are different origins");
}

#[tokio::test]
async fn fallback_origin_accepts_same_origin_fetch_metadata_behind_a_proxy() {
    let (addr, _dir) = workspace().await;
    let cookie = session_cookie(addr).await;
    let response = reqwest::Client::new()
        .post(format!("http://{addr}/v1/call"))
        .header("Origin", format!("http://{}", addr.ip()))
        .header("Sec-Fetch-Site", "same-origin")
        .header("Cookie", &cookie)
        .json(&json!({ "name": "list_agents", "args": {} }))
        .send()
        .await
        .expect("the daemon answers");
    assert_eq!(response.status(), 200, "fetch metadata preserves proxy admission");
}

#[tokio::test]
async fn a_socket_upgrade_from_another_origin_is_refused() {
    let (addr, _dir) = workspace().await;
    use tokio_tungstenite::tungstenite::client::IntoClientRequest;
    let mut request = format!("ws://{addr}/v1/events?token={TOKEN}")
        .into_client_request()
        .expect("a valid request");
    request.headers_mut().insert("Origin", "http://evil.example.com".parse().unwrap());
    let result = tokio_tungstenite::connect_async(request).await;
    assert!(result.is_err(), "a cross-origin socket upgrade should be refused");
}

#[tokio::test]
async fn a_bearer_token_still_authenticates_a_non_browser_client() {
    let (addr, _dir) = workspace().await;
    let (status, body) = call(addr, "list_agents", json!({})).await;
    assert_eq!(status, 200, "a Bearer token should still work: {body}");
}

#[tokio::test]
async fn a_legacy_local_storage_token_can_be_exchanged_for_a_cookie() {
    let (addr, _dir) = workspace().await;
    let client = reqwest::Client::new();
    let response = client
        .post(format!("http://{addr}/v1/auth/session"))
        .bearer_auth(TOKEN)
        .json(&json!({}))
        .send()
        .await
        .expect("the daemon answers");
    assert_eq!(response.status(), 200);
    let set_cookie = response.headers().get("set-cookie").expect("a cookie").to_str().unwrap();
    assert!(set_cookie.starts_with("guaca_session"), "the cookie is set: {set_cookie}");
}

#[tokio::test]
async fn a_browser_signs_out_and_its_cookie_is_cleared() {
    let (addr, _dir) = workspace().await;
    let client = reqwest::Client::new();
    let response = client
        .post(format!("http://{addr}/v1/auth/logout"))
        .send()
        .await
        .expect("the daemon answers");
    assert_eq!(response.status(), 200);
    let set_cookie = response
        .headers()
        .get("set-cookie")
        .expect("the daemon clears the cookie")
        .to_str()
        .unwrap();
    assert!(set_cookie.starts_with("guaca_session"), "the cookie is named: {set_cookie}");
    assert!(set_cookie.contains("=;"), "the cookie is emptied: {set_cookie}");
    assert!(set_cookie.contains("Max-Age=0"), "the cookie expires: {set_cookie}");
}

#[tokio::test]
async fn logout_closes_only_the_revoked_sessions_open_socket() {
    use tokio_tungstenite::tungstenite::{client::IntoClientRequest, Message};
    let (addr, _dir) = workspace().await;
    let revoked = session_cookie(addr).await;
    let retained = session_cookie(addr).await;
    assert_ne!(revoked, retained);
    let mut sockets = Vec::new();
    for cookie in [&revoked, &retained] {
        let mut request = format!("ws://{addr}/v1/events").into_client_request().unwrap();
        request.headers_mut().insert("Origin", format!("http://{addr}").parse().unwrap());
        request.headers_mut().insert("Cookie", cookie.parse().unwrap());
        let (mut socket, _) = tokio_tungstenite::connect_async(request).await.unwrap();
        let snapshot = tokio::time::timeout(std::time::Duration::from_secs(10), socket.next())
            .await
            .unwrap()
            .unwrap()
            .unwrap();
        assert!(snapshot.into_text().is_ok());
        sockets.push(socket);
    }
    let mut retained_socket = sockets.pop().unwrap();
    let mut revoked_socket = sockets.pop().unwrap();
    let logout = reqwest::Client::new()
        .post(format!("http://{addr}/v1/auth/logout"))
        .header("Origin", format!("http://{addr}"))
        .header("Cookie", &revoked)
        .send()
        .await
        .unwrap();
    assert_eq!(logout.status(), 200);
    let (status, _) = call(
        addr,
        "create_agent",
        json!({ "draft": {
            "name": "Pip", "avatar": "avocado", "color": "#7ab55c",
            "model": "", "systemPrompt": "A test agent."
        }}),
    )
    .await;
    assert_eq!(status, 200);
    next_of_kind(&mut retained_socket, "agentsChanged").await;
    tokio::time::timeout(std::time::Duration::from_secs(10), async {
        loop {
            match revoked_socket.next().await {
                None | Some(Ok(Message::Close(_))) => break,
                Some(Ok(Message::Ping(_) | Message::Pong(_))) => continue,
                other => panic!("revoked socket received data instead of closing: {other:?}"),
            }
        }
    })
    .await
    .expect("the revoked socket closes");
}

#[tokio::test]
async fn an_open_socket_closes_when_its_session_expires() {
    use base64::Engine;
    use tokio_tungstenite::tungstenite::{client::IntoClientRequest, Message};
    let (addr, _dir) = workspace().await;
    let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_secs();
    let expires = now + 30;
    let issued = expires - 30 * 24 * 60 * 60;
    let payload = format!("{}.{}.{}", uuid::Uuid::new_v4().simple(), issued, expires);
    let salt = ring::hmac::Key::new(ring::hmac::HMAC_SHA256, &[0; 32]);
    let prk = ring::hmac::sign(&salt, TOKEN.as_bytes());
    let key = ring::hmac::Key::new(ring::hmac::HMAC_SHA256, prk.as_ref());
    let okm = ring::hmac::sign(&key, b"guaca browser session v1\x01");
    let key = ring::hmac::Key::new(ring::hmac::HMAC_SHA256, okm.as_ref());
    let signature = ring::hmac::sign(&key, payload.as_bytes());
    let cookie = format!(
        "guaca_session_v2_{}={}.{}",
        addr.port(),
        payload,
        base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(signature.as_ref())
    );
    let mut request = format!("ws://{addr}/v1/events").into_client_request().unwrap();
    request.headers_mut().insert("Origin", format!("http://{addr}").parse().unwrap());
    request.headers_mut().insert("Cookie", cookie.parse().unwrap());
    let (mut socket, _) = tokio_tungstenite::connect_async(request).await.unwrap();
    let snapshot = tokio::time::timeout(std::time::Duration::from_secs(10), socket.next())
        .await
        .unwrap()
        .unwrap()
        .unwrap();
    assert!(snapshot.into_text().is_ok());
    tokio::time::pause();
    tokio::time::advance(std::time::Duration::from_secs(31)).await;
    tokio::time::resume();
    let (status, _) = call(
        addr,
        "create_agent",
        json!({ "draft": {
            "name": "Pip", "avatar": "avocado", "color": "#7ab55c",
            "model": "", "systemPrompt": "A test agent."
        }}),
    )
    .await;
    assert_eq!(status, 200);
    tokio::time::timeout(std::time::Duration::from_secs(10), async {
        loop {
            match socket.next().await {
                None | Some(Ok(Message::Close(_))) => break,
                Some(Ok(Message::Ping(_) | Message::Pong(_))) => continue,
                other => panic!("expired socket received data instead of closing: {other:?}"),
            }
        }
    })
    .await
    .expect("the expired socket closes");
}

#[tokio::test]
async fn a_copied_session_cookie_cannot_be_replayed_after_logout() {
    let (addr, _dir) = workspace().await;
    let cookie = session_cookie(addr).await;
    let client = reqwest::Client::new();
    let logout = client
        .post(format!("http://{addr}/v1/auth/logout"))
        .header("Origin", format!("http://{addr}"))
        .header("Cookie", &cookie)
        .send()
        .await
        .expect("the daemon answers");
    assert_eq!(logout.status(), 200, "logout succeeds");

    let replay = client
        .post(format!("http://{addr}/v1/call"))
        .header("Origin", format!("http://{addr}"))
        .header("Cookie", &cookie)
        .json(&json!({ "name": "list_agents", "args": {} }))
        .send()
        .await
        .expect("the daemon answers");
    assert_eq!(replay.status(), 401, "logout revokes a copied session cookie");
}

#[tokio::test]
async fn logging_out_one_session_keeps_the_other_session() {
    let (addr, _dir) = workspace().await;
    let first = session_cookie(addr).await;
    let second = session_cookie(addr).await;
    assert_ne!(first, second);
    let client = reqwest::Client::new();
    assert_eq!(
        client
            .post(format!("http://{addr}/v1/auth/logout"))
            .header("Origin", format!("http://{addr}"))
            .header("Cookie", first)
            .send()
            .await
            .unwrap()
            .status(),
        200
    );
    assert_eq!(
        client
            .post(format!("http://{addr}/v1/call"))
            .header("Origin", format!("http://{addr}"))
            .header("Cookie", second)
            .json(&json!({ "name": "list_agents", "args": {} }))
            .send()
            .await
            .unwrap()
            .status(),
        200
    );
}

#[tokio::test]
async fn explicit_signin_is_not_replaced_by_a_legacy_upgrade() {
    let (addr, _dir) = workspace().await;
    let response = reqwest::Client::new()
        .post(format!("http://{addr}/v1/auth/session"))
        .bearer_auth(TOKEN)
        .header("Cookie", format!("guaca_session_{}={TOKEN}", addr.port()))
        .send()
        .await
        .unwrap();
    assert_eq!(response.status(), 200);
    let cookies: Vec<_> = response
        .headers()
        .get_all("set-cookie")
        .iter()
        .map(|value| value.to_str().unwrap())
        .collect();
    assert_eq!(cookies.len(), 1, "the explicit exchange must not be overwritten");
}

fn signed_session(expires: u64) -> String {
    use base64::Engine;
    let issued = expires - 30 * 24 * 60 * 60;
    let payload = format!("{}.{}.{}", uuid::Uuid::new_v4().simple(), issued, expires);
    let salt = ring::hmac::Key::new(ring::hmac::HMAC_SHA256, &[0; 32]);
    let prk = ring::hmac::sign(&salt, TOKEN.as_bytes());
    let key = ring::hmac::Key::new(ring::hmac::HMAC_SHA256, prk.as_ref());
    let okm = ring::hmac::sign(&key, b"guaca browser session v1\x01");
    let key = ring::hmac::Key::new(ring::hmac::HMAC_SHA256, okm.as_ref());
    let signature = ring::hmac::sign(&key, payload.as_bytes());
    format!(
        "{payload}.{}",
        base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(signature.as_ref())
    )
}

fn retired_cookies(addr: SocketAddr) -> [String; 2] {
    let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_secs();
    let port = addr.port();
    [
        format!("guaca_session_{port}={TOKEN}"),
        format!("guaca_session_legacy_{port}={}", signed_session(now + 60 * 60)),
    ]
}

fn set_cookies(headers: &reqwest::header::HeaderMap) -> Vec<String> {
    headers.get_all("set-cookie").iter().map(|value| value.to_str().unwrap().to_string()).collect()
}

async fn admission(addr: SocketAddr, cookie: Option<&str>) -> Vec<(u16, Vec<String>, String)> {
    use tokio_tungstenite::tungstenite::{client::IntoClientRequest, Error};
    let client = reqwest::Client::new();
    let mut answers = Vec::new();
    for request in [
        client
            .post(format!("http://{addr}/v1/call"))
            .json(&json!({ "name": "list_agents", "args": {} })),
        client.get(format!("http://{addr}/v1/file/{}/page.pdf", "0".repeat(64))),
    ] {
        let mut request = request.header("Origin", format!("http://{addr}"));
        if let Some(cookie) = cookie {
            request = request.header("Cookie", cookie);
        }
        let response = request.send().await.expect("the daemon answers");
        let status = response.status().as_u16();
        let cookies = set_cookies(response.headers());
        answers.push((status, cookies, response.text().await.unwrap()));
    }
    let mut request = format!("ws://{addr}/v1/events").into_client_request().unwrap();
    request.headers_mut().insert("Origin", format!("http://{addr}").parse().unwrap());
    if let Some(cookie) = cookie {
        request.headers_mut().insert("Cookie", cookie.parse().unwrap());
    }
    answers.push(match tokio_tungstenite::connect_async(request).await {
        Ok(_) => (101, Vec::new(), String::new()),
        Err(Error::Http(response)) => (
            response.status().as_u16(),
            response
                .headers()
                .get_all("set-cookie")
                .iter()
                .map(|value| value.to_str().unwrap().to_string())
                .collect(),
            String::from_utf8_lossy(response.body().as_deref().unwrap_or_default()).into_owned(),
        ),
        Err(other) => panic!("the socket failed before the daemon answered: {other}"),
    });
    answers
}

#[tokio::test]
async fn a_bearer_cookie_is_refused_like_no_cookie() {
    let (addr, _dir) = workspace().await;
    let unadmitted = admission(addr, None).await;
    assert!(unadmitted.iter().all(|(status, ..)| *status == 401), "{unadmitted:?}");
    for cookie in retired_cookies(addr) {
        assert_eq!(
            admission(addr, Some(&cookie)).await,
            unadmitted,
            "a retired cookie is answered as no cookie at all: {cookie}"
        );
    }
}

#[tokio::test]
async fn no_response_sets_a_retired_cookie_but_signing_out_expires_them() {
    let (addr, _dir) = workspace().await;
    let [bearer, upgraded] = retired_cookies(addr);
    let retired =
        [format!("guaca_session_{}", addr.port()), format!("guaca_session_legacy_{}", addr.port())];
    let session = session_cookie(addr).await;
    let mut cookies = Vec::new();
    for jar in [bearer.clone(), upgraded.clone(), format!("{bearer}; {upgraded}; {session}")] {
        for (_, set, _) in admission(addr, Some(&jar)).await {
            cookies.extend(set);
        }
        let signin = reqwest::Client::new()
            .post(format!("http://{addr}/v1/auth/session"))
            .bearer_auth(TOKEN)
            .header("Cookie", &jar)
            .send()
            .await
            .unwrap();
        assert_eq!(signin.status(), 200);
        cookies.extend(set_cookies(signin.headers()));
    }
    assert!(
        cookies.iter().all(|cookie| !retired.iter().any(|name| name_of(cookie) == name)),
        "nothing but signing out names a retired cookie: {cookies:?}"
    );

    let logout = reqwest::Client::new()
        .post(format!("http://{addr}/v1/auth/logout"))
        .header("Origin", format!("http://{addr}"))
        .header("Cookie", format!("{bearer}; {upgraded}"))
        .send()
        .await
        .unwrap();
    assert_eq!(logout.status(), 200);
    let expired: Vec<_> = set_cookies(logout.headers())
        .into_iter()
        .filter(|cookie| retired.iter().any(|name| name_of(cookie) == name))
        .collect();
    assert_eq!(expired.len(), 2, "signing out expires both retired cookies: {expired:?}");
    for cookie in expired {
        assert!(cookie.contains("=;"), "a retired cookie is only ever emptied: {cookie}");
        assert!(cookie.contains("Max-Age=0"), "a retired cookie is only ever expired: {cookie}");
    }
}

#[tokio::test]
async fn a_session_is_admitted_beside_a_retired_cookie() {
    use tokio_tungstenite::tungstenite::{client::IntoClientRequest, Message};
    let (addr, _dir) = workspace().await;
    let [bearer, upgraded] = retired_cookies(addr);
    let session = session_cookie(addr).await;
    let jar = format!("{bearer}; {upgraded}; {session}");
    let response = reqwest::Client::new()
        .post(format!("http://{addr}/v1/call"))
        .header("Origin", format!("http://{addr}"))
        .header("Cookie", &jar)
        .json(&json!({ "name": "list_agents", "args": {} }))
        .send()
        .await
        .unwrap();
    assert_eq!(response.status(), 200, "the session admits the call");
    assert_eq!(set_cookies(response.headers()), Vec::<String>::new(), "and nothing is reissued");

    let mut request = format!("ws://{addr}/v1/events").into_client_request().unwrap();
    request.headers_mut().insert("Origin", format!("http://{addr}").parse().unwrap());
    request.headers_mut().insert("Cookie", jar.parse().unwrap());
    let (mut socket, _) = tokio_tungstenite::connect_async(request).await.unwrap();
    let snapshot = tokio::time::timeout(std::time::Duration::from_secs(10), socket.next())
        .await
        .unwrap()
        .unwrap()
        .unwrap();
    assert!(matches!(snapshot, Message::Text(_)), "the socket opens with its snapshot");
}

#[tokio::test]
async fn a_leftover_legacy_session_file_is_removed_when_the_host_starts() {
    let first = tempfile::tempdir().expect("a temporary workspace");
    let leftover = first.path().join("legacy-sessions.json");
    std::fs::write(&leftover, r#"{"0123456789abcdef0123456789abcdef":1700000000}"#).unwrap();
    let open = |root: &std::path::Path| {
        guac_lib::server::bind(guac_lib::server::Settings {
            root: root.to_path_buf(),
            bind: "127.0.0.1:0".parse().unwrap(),
            token: TOKEN.into(),
            web: None,
            origin: None,
            updater: None,
            browser: None,
            space: false,
        })
    };
    let _running = open(first.path()).await.expect("the first start opens the workspace");
    assert!(!leftover.exists(), "the first start removes the legacy session file");

    let second = tempfile::tempdir().expect("a second temporary workspace");
    copy_tree(first.path(), second.path());
    let _restarted = open(second.path()).await.expect("a start with nothing to remove opens");
    assert!(!second.path().join("legacy-sessions.json").exists());
}

fn copy_tree(from: &std::path::Path, to: &std::path::Path) {
    for entry in std::fs::read_dir(from).unwrap() {
        let entry = entry.unwrap();
        let target = to.join(entry.file_name());
        if entry.file_type().unwrap().is_dir() {
            std::fs::create_dir_all(&target).unwrap();
            copy_tree(&entry.path(), &target);
        } else {
            std::fs::copy(entry.path(), target).unwrap();
        }
    }
}

fn name_of(cookie: &str) -> &str {
    cookie.split('=').next().unwrap_or_default()
}

#[tokio::test]
async fn the_session_cookie_is_secure_when_the_request_arrived_over_https() {
    let (addr, _dir) = workspace().await;
    let response = reqwest::Client::new()
        .post(format!("http://{addr}/v1/auth/session"))
        .bearer_auth(TOKEN)
        .header("x-forwarded-proto", "https")
        .json(&json!({}))
        .send()
        .await
        .expect("the daemon answers");
    let set_cookie =
        response.headers().get("set-cookie").expect("the daemon sets a cookie").to_str().unwrap();
    assert!(set_cookie.contains("; Secure"), "the cookie is Secure: {set_cookie}");
}

#[tokio::test]
async fn two_hosts_on_one_machine_keep_their_own_sessions() {
    let (first, _a) = workspace().await;
    let (second, _b) = workspace().await;
    let mine = session_cookie(first).await;
    let theirs = session_cookie(second).await;
    assert_ne!(name_of(&mine), name_of(&theirs), "each host names its own cookie");

    let client = reqwest::Client::new();
    let crossed = client
        .post(format!("http://{second}/v1/call"))
        .header("Cookie", &mine)
        .json(&json!({ "name": "list_agents", "args": {} }))
        .send()
        .await
        .expect("the daemon answers");
    assert_eq!(crossed.status(), 401, "the first host's cookie is not the second's");

    let own = client
        .post(format!("http://{second}/v1/call"))
        .header("Cookie", &theirs)
        .json(&json!({ "name": "list_agents", "args": {} }))
        .send()
        .await
        .expect("the daemon answers");
    assert_eq!(own.status(), 200, "the second host's own cookie opens it");
}

#[tokio::test]
async fn a_browser_behind_a_proxy_that_rewrites_host_is_admitted_by_sec_fetch_site() {
    let (addr, _dir) = workspace().await;
    let cookie = session_cookie(addr).await;
    let response = reqwest::Client::new()
        .post(format!("http://{addr}/v1/call"))
        .header("Origin", "https://box.example.com")
        .header("Sec-Fetch-Site", "same-origin")
        .header("Cookie", &cookie)
        .json(&json!({ "name": "list_agents", "args": {} }))
        .send()
        .await
        .expect("the daemon answers");
    assert_eq!(response.status(), 200, "the browser's own proof is enough");
}

#[tokio::test]
async fn a_sign_out_from_another_origin_is_refused() {
    let (addr, _dir) = workspace().await;
    let response = reqwest::Client::new()
        .post(format!("http://{addr}/v1/auth/logout"))
        .header("Origin", "http://evil.example.com")
        .send()
        .await
        .expect("the daemon answers");
    assert_eq!(response.status(), 403, "a page elsewhere must not sign this browser out");
    assert!(response.headers().get("set-cookie").is_none(), "and must not clear the cookie");
}

#[tokio::test]
async fn a_cookie_opens_the_event_channel_from_the_same_origin() {
    let (addr, _dir) = workspace().await;
    let cookie = session_cookie(addr).await;
    use tokio_tungstenite::tungstenite::client::IntoClientRequest;
    let mut request =
        format!("ws://{addr}/v1/events").into_client_request().expect("a valid request");
    request.headers_mut().insert("Origin", format!("http://{addr}").parse().unwrap());
    request.headers_mut().insert("Cookie", cookie.parse().unwrap());
    let (mut socket, _) =
        tokio_tungstenite::connect_async(request).await.expect("the cookie opens the socket");
    let frame = tokio::time::timeout(std::time::Duration::from_secs(10), socket.next())
        .await
        .expect("a frame arrives")
        .expect("the socket stays open")
        .expect("the frame is whole");
    assert!(frame.into_text().is_ok(), "the snapshot is text");
}

#[tokio::test]
async fn a_desktop_window_showing_a_box_opens_the_event_channel() {
    let (addr, _dir) = workspace().await;
    use tokio_tungstenite::tungstenite::client::IntoClientRequest;
    let mut request = format!("ws://{addr}/v1/events?token={TOKEN}")
        .into_client_request()
        .expect("a valid request");
    request.headers_mut().insert("Origin", "tauri://localhost".parse().unwrap());
    let opened = tokio_tungstenite::connect_async(request).await;
    assert!(opened.is_ok(), "the app's own window is not a cross-origin page");
}

#[tokio::test]
async fn the_dev_ports_origin_gets_no_socket_without_the_token() {
    let (addr, _dir) = workspace().await;
    let cookie = session_cookie(addr).await;
    use tokio_tungstenite::tungstenite::client::IntoClientRequest;

    let mut refused =
        format!("ws://{addr}/v1/events").into_client_request().expect("a valid request");
    refused.headers_mut().insert("Origin", "http://localhost:1420".parse().unwrap());
    refused.headers_mut().insert("Cookie", cookie.parse().unwrap());
    let refused = tokio_tungstenite::connect_async(refused).await;
    assert!(refused.is_err(), "a cookie is not a shell's proof");

    let mut desktop =
        format!("ws://{addr}/v1/events").into_client_request().expect("a valid request");
    desktop.headers_mut().insert("Origin", "tauri://localhost".parse().unwrap());
    desktop.headers_mut().insert("Cookie", cookie.parse().unwrap());
    let desktop = tokio_tungstenite::connect_async(desktop).await;
    assert!(desktop.is_err(), "the shell's credential is the token, never the cookie");

    let mut admitted = format!("ws://{addr}/v1/events?token={TOKEN}")
        .into_client_request()
        .expect("a valid request");
    admitted.headers_mut().insert("Origin", "http://localhost:1420".parse().unwrap());
    let admitted = tokio_tungstenite::connect_async(admitted).await;
    assert!(admitted.is_ok(), "the token opens the channel from the app's own origin");
}

const ON_PURPOSE: [&str; 5] = [
    "last-four hints",
    "the local daemon token",
    "the menu bar host token",
    "the subscription poll handle",
    "the webhook secret on request",
];

const REACHES_OUT: [&str; 7] = [
    "begin_claude_signin",
    "begin_subscription_signin",
    "sign_in_account",
    "account_connectors",
    "subscription_models",
    "test_connection",
    "test_push",
];

#[tokio::test]
async fn no_answer_or_event_carries_a_secret_except_the_webhook_secret_asked_for() {
    let webhook = "webhook-secret-e8c1d4a7b9f2";
    let dir = tempfile::tempdir().expect("a temporary workspace");
    std::fs::create_dir_all(dir.path().join("config")).unwrap();
    std::fs::write(
        dir.path().join("config/config.json"),
        json!({ "version": 1, "webhook": { "secret": webhook } }).to_string(),
    )
    .unwrap();
    let (addr, _dir) = workspace_in(dir, None).await;
    let (mut socket, _) =
        tokio_tungstenite::connect_async(format!("ws://{addr}/v1/events?token={TOKEN}"))
            .await
            .expect("the event socket opens");

    let keys = [
        ("apiKey", "sk-inference-key-7k2p"),
        ("e2bApiKey", "e2b-computer-key-9q4w"),
        ("kernelApiKey", "sk-kernel-key-3m8x"),
        ("searchApiKey", "tvly-search-key-6n3j"),
    ];
    let mut patch = serde_json::Map::new();
    for (field, key) in keys {
        patch.insert(field.into(), json!(key));
    }
    patch.insert(
        "delivery".into(),
        json!({ "url": "http://127.0.0.1:9/topic", "token": "tk-delivery-token-5r1v" }),
    );
    let (status, _) = call(addr, "update_settings", json!({ "patch": patch })).await;
    assert_eq!(status, 200);
    let (_, agent) = call(addr, "create_agent", json!({ "draft": {
        "name": "Clerk", "avatar": "avocado", "color": "#7ab55c", "model": "", "systemPrompt": "Check."
    }})).await;
    let agent = agent["ok"]["id"].as_str().expect("an agent").to_string();
    call(addr, "create_routine", json!({ "agentId": agent, "draft": {
        "name": "Orders", "what": "Check the order", "trigger": "event:shop/order", "inSecs": null
    }}))
    .await;

    let mut answers = Vec::new();
    for name in guac_lib::ipc::NAMES.iter().filter(|name| !REACHES_OUT.contains(name)) {
        let (_, body) = call(addr, name, json!({})).await;
        answers.push((name.to_string(), body));
    }
    call(addr, "update_settings", json!({ "patch": { "operatorName": "Last of the run" } })).await;
    let mut events = Vec::new();
    loop {
        let event = next_where(&mut socket, "any", |_| true).await;
        let last = event["type"] == "settingsChanged"
            && event["settings"]["operatorName"] == "Last of the run";
        events.push(event);
        if last {
            break;
        }
    }
    let _ = socket.close(None).await;

    let secrets = [
        webhook,
        TOKEN,
        "sk-inference-key-7k2p",
        "e2b-computer-key-9q4w",
        "sk-kernel-key-3m8x",
        "tk-delivery-token-5r1v",
    ];
    for (name, body) in &answers {
        let text = body.to_string();
        for secret in secrets {
            if name == "reveal_webhook_secret" && secret == webhook {
                assert_eq!(body["ok"], webhook, "the webhook secret is answered on request");
                continue;
            }
            assert!(!text.contains(secret), "{name} answered with a secret: {text}");
        }
    }
    for event in &events {
        let text = event.to_string();
        for secret in secrets {
            assert!(!text.contains(secret), "an event carried a secret: {text}");
        }
    }
    let settings = &answers.iter().find(|(name, _)| name == "get_settings").unwrap().1["ok"];
    assert_eq!(settings["apiKeyHint"], "...7k2p");
    assert_eq!(settings["e2bKeyHint"], "...9q4w");
    assert_eq!(settings["kernelKeyHint"], "...3m8x");
    assert_eq!(settings["delivery"]["tokenHint"], "...5r1v");
    assert!(events.iter().any(|event| event["type"] == "settingsChanged"));
}

#[test]
fn the_secret_rule_names_exactly_the_values_that_reach_the_page_on_purpose() {
    let invariants =
        std::fs::read_to_string(concat!(env!("CARGO_MANIFEST_DIR"), "/../docs/INVARIANTS.md"))
            .expect("docs/INVARIANTS.md");
    let rule = invariants
        .split("\n\n")
        .find(|paragraph| paragraph.starts_with("**A secret never reaches a model.**"))
        .expect("the secret rule")
        .replace('\n', " ");
    let (_, list) = rule
        .split_once("reach the page on purpose: ")
        .expect("the rule names what reaches the page");
    let (list, _) = list.split_once('.').expect("the list ends a sentence");
    let named: std::collections::BTreeSet<&str> =
        list.split(", ").map(|item| item.trim_start_matches("and ")).collect();
    assert_eq!(named, ON_PURPOSE.into_iter().collect());
}

#[tokio::test]
async fn a_host_offers_a_browser_of_its_own_only_when_one_sits_beside_it() {
    let (addr, _dir) = workspace().await;
    let (_, caps) = call(addr, "capabilities", json!({})).await;
    assert_eq!(caps["ok"]["localBrowser"], false, "{caps}");
    let (_, state) = call(addr, "local_browser", json!({})).await;
    assert_eq!(state["ok"], "absent", "{state}");

    let dir = tempfile::tempdir().expect("a temporary workspace");
    let bound = guac_lib::server::bind(guac_lib::server::Settings {
        root: dir.path().to_path_buf(),
        bind: "127.0.0.1:0".parse().unwrap(),
        token: TOKEN.into(),
        web: None,
        origin: None,
        updater: None,
        browser: Some("guaca-browser-not-started.invalid:9223".into()),
        space: false,
    })
    .await
    .expect("the workspace opens");
    let beside = bound.addr;
    tokio::spawn(bound.serve());
    let (_, caps) = call(beside, "capabilities", json!({})).await;
    assert_eq!(caps["ok"]["localBrowser"], true, "{caps}");
    assert_eq!(caps["ok"]["localFiles"], false, "a sidecar changes nothing else: {caps}");
    let (_, state) = call(beside, "local_browser", json!({})).await;
    assert_eq!(state["ok"], "idle", "nobody has been given a browser yet: {state}");
}
