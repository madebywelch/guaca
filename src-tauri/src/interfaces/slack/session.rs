use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};

use crate::operator::{
    AgentId, Answer, Answered, Ask, AskChange, AskKind, ConversationId, Event, Fact, Feed, Notice,
    NoticeKind, Response, RunId, Say, State,
};

use super::blocks::{self, AGENT_ACTION, ASK_ACTION, LINK_LABEL, REPLY_CHARS};
use super::trust::{Click, Dm, Identity, Input};
use super::{Fault, Pair, Slack};

const WORKING: &str = "hourglass_flowing_sand";
const PAIRED: &str = "Paired with Guaca. Write an agent’s name followed by a colon and your message, or reply in a thread.";
const STRANGER: &str = "This Guaca app takes messages from its paired Slack user. Pair it in Guaca if this is your app.";
const PICK: &str = "Which agent should get your message?";
const OPEN_GUACA: &str = "Open Guaca to see the file or page.";

type Result<T> = std::result::Result<T, ()>;

pub(super) struct Session<'a>(&'a Slack);

#[derive(Clone, Copy)]
struct Destination<'a> {
    channel: &'a str,
    thread: Option<&'a str>,
}

#[derive(Deserialize, Serialize)]
struct Card {
    ts: String,
    thread: String,
    version: i64,
    closed: bool,
}

impl<'a> Session<'a> {
    pub fn new(slack: &'a Slack) -> Self {
        Self(slack)
    }

    pub async fn tick(&self) -> Result<()> {
        for (key, data) in self.0.links.list(&self.0.scope("inbox")).map_err(|_| ())? {
            if self.get("received", &key)?.is_none() {
                let input: Input = serde_json::from_str(&data).map_err(|_| ())?;
                self.input(&key, input).await?;
                self.put("received", &key, "yes")?;
            }
            self.0.links.forget(&self.0.scope("inbox"), &key).map_err(|_| ())?;
        }
        if let Some(owner) = self.0.control.identity() {
            let after =
                self.get("session", "cursor")?.and_then(|data| data.parse().ok()).unwrap_or(0);
            match self.0.operator.feed(after).map_err(|_| ())? {
                Feed::Events { events, .. } => {
                    for event in events {
                        self.event(&owner, &event).await?;
                        self.put("session", "cursor", &event.seq.to_string())?;
                    }
                }
                Feed::Expired { .. } => {
                    let state = self.state()?;
                    for (id, raw) in self.0.links.list(&self.0.scope("cards")).map_err(|_| ())? {
                        let card: Card = serde_json::from_str(&raw).map_err(|_| ())?;
                        if !card.closed && !state.asks.iter().any(|ask| ask.id == id) {
                            self.close(&owner, &id, Answered::AlreadyAnswered).await?;
                        }
                    }
                    for ask in &state.asks {
                        if ask.conversation_id.is_some() || self.card(&ask.id)?.is_some() {
                            self.show_ask(&owner, ask, &state, None).await?;
                        }
                    }
                    self.put("session", "cursor", &state.cursor.to_string())?;
                }
            }
        }
        Ok(())
    }

    async fn input(&self, key: &str, input: Input) -> Result<()> {
        match self.0.control.identity() {
            Some(owner) if &owner == input.sender() => match input {
                Input::Message(dm) => self.message(key, dm).await,
                Input::Click(click) => self.click(key, click).await,
            },
            paired => {
                let Input::Message(dm) = input else { return Ok(()) };
                if paired.is_none() && code_like(&dm) {
                    let cursor = self.state()?.cursor;
                    self.put("session", "cursor", &cursor.to_string())?;
                    self.put("session", "pairedAt", &dm.ts)?;
                    match self.0.control.pair(&dm.sender, &dm.text).ok_or(())? {
                        Pair::Paired => return self.confirm_pair(&dm.sender).await,
                        Pair::Ignore => return Ok(()),
                        Pair::Refused => {}
                    }
                }
                let tag = format!("stranger:{}:{}", dm.sender.team, dm.sender.user);
                if self.get("posted", &tag)?.is_none() {
                    self.0
                        .links
                        .stage(&self.0.scope("refusals"), &tag, &dm.sender.channel)
                        .map_err(|_| ())?;
                }
                Ok(())
            }
        }
    }

    pub async fn refuse_strangers(&self) -> Result<()> {
        use futures_util::stream::{self, StreamExt};
        const CHANNELS: usize = 8;
        let refusals = self.0.links.list(&self.0.scope("refusals")).map_err(|_| ())?;
        stream::iter(refusals)
            .for_each_concurrent(CHANNELS, |(tag, channel)| async move {
                let destination = Destination { channel: &channel, thread: None };
                if self.post(&tag, destination, STRANGER, &[], None).await.is_ok() {
                    let _ = self.0.links.forget(&self.0.scope("refusals"), &tag);
                }
            })
            .await;
        Ok(())
    }

    async fn confirm_pair(&self, owner: &Identity) -> Result<()> {
        let destination = Destination { channel: &owner.channel, thread: None };
        self.post("paired", destination, PAIRED, &[], None).await?;
        Ok(())
    }

    async fn message(&self, key: &str, dm: Dm) -> Result<()> {
        if code_like(&dm) {
            if self.get("session", "pairedAt")?.as_deref() == Some(&dm.ts) {
                self.confirm_pair(&dm.sender).await?;
            }
            return Ok(());
        }
        let thread = dm.thread.as_deref().unwrap_or(&dm.ts);
        let destination = Destination { channel: &dm.sender.channel, thread: Some(thread) };
        let state = self.state()?;
        if dm.thread.is_some() {
            let mut open = Vec::new();
            for ask in state.asks.iter().filter(|ask| ask.kind != AskKind::Settings) {
                if self.card(&ask.id)?.is_some_and(|card| !card.closed && card.thread == thread) {
                    open.push(ask);
                }
            }
            if let [ask] = open.as_slice() {
                if matches!(ask.kind, AskKind::Permission) {
                    self.post(
                        &format!("buttons:{key}"),
                        destination,
                        "Use the buttons to answer this question.",
                        &[],
                        None,
                    )
                    .await?;
                    return Ok(());
                }
                let response = dm
                    .text
                    .parse::<usize>()
                    .ok()
                    .filter(|number| (1..=ask.choices.len()).contains(number))
                    .map_or_else(
                        || Response::Text { text: dm.text.clone() },
                        |number| Response::Choice { index: number - 1 },
                    );
                return self.answer(key, &ask.id, ask.updated_at, response, destination).await;
            }
            if !open.is_empty() {
                self.post(
                    &format!("buttons:{key}"),
                    destination,
                    "Use the buttons for the question you want to answer.",
                    &[],
                    None,
                )
                .await?;
                return Ok(());
            }
            if let Some(agent) = self.thread_agent(thread)? {
                return self.say(key, &dm, agent, &dm.text).await;
            }
        }
        if let Some((agent, text)) = recipient(&state, &dm.text) {
            return self.say(key, &dm, agent, text).await;
        }
        if state.agents.is_empty() {
            self.post(
                &format!("no-agents:{key}"),
                destination,
                "Add an agent in Guaca first.",
                &[],
                None,
            )
            .await?;
        } else {
            self.put("choices", &dm.ts, &serde_json::to_string(&dm).map_err(|_| ())?)?;
            let choices = blocks::choose(&state, &dm.ts);
            self.post(&format!("choose:{}", dm.ts), destination, PICK, &choices, None).await?;
        }
        Ok(())
    }

    async fn click(&self, key: &str, click: Click) -> Result<()> {
        if click.action.starts_with(ASK_ACTION) {
            let mut value = click.value.split(':');
            let (Some(id), Some(stamp), Some(index), None) =
                (value.next(), value.next(), value.next(), value.next())
            else {
                return Ok(());
            };
            let (Ok(stamp), Ok(index)) = (stamp.parse(), index.parse()) else { return Ok(()) };
            let Some(card) = self.card(id)? else { return Ok(()) };
            if card.ts != click.message {
                return Ok(());
            }
            let destination =
                Destination { channel: &click.sender.channel, thread: Some(&card.thread) };
            return self.answer(key, id, stamp, Response::Choice { index }, destination).await;
        }
        if click.action.starts_with(AGENT_ACTION) {
            let Some((ts, id)) = click.value.split_once(':') else { return Ok(()) };
            let Ok(agent) = id.parse::<AgentId>() else { return Ok(()) };
            if self.get("posted", &format!("choose:{ts}"))?.as_deref() != Some(&click.message) {
                return Ok(());
            }
            let Some(data) = self.get("choices", ts)? else { return Ok(()) };
            let dm: Dm = serde_json::from_str(&data).map_err(|_| ())?;
            if dm.sender != click.sender {
                return Ok(());
            }
            let original = Input::Message(Dm {
                sender: dm.sender.clone(),
                ts: dm.ts.clone(),
                thread: None,
                text: String::new(),
            })
            .key();
            self.say(&original, &dm, agent, &dm.text).await?;
            self.update(&click.sender.channel, &click.message, "Message sent.", &[]).await?;
            self.0.links.forget(&self.0.scope("choices"), ts).map_err(|_| ())?;
        }
        Ok(())
    }

    async fn say(&self, key: &str, dm: &Dm, agent: AgentId, text: &str) -> Result<()> {
        let root = dm.thread.as_deref().unwrap_or(&dm.ts);
        let conversation_id = self.conversation(&dm.sender.channel, root);
        let said = self.0.operator.say(Say {
            key: key.into(),
            agent_id: agent,
            conversation_id,
            text: text.to_owned(),
        });
        let said = match said {
            Ok(said) => said,
            Err(error) if error.kind == "storage" => return Err(()),
            Err(_) => {
                let destination = Destination { channel: &dm.sender.channel, thread: Some(root) };
                self.post(
                    &format!("refused:{key}"),
                    destination,
                    "Guaca could not send that. Check that the agent is available and try again.",
                    &[],
                    None,
                )
                .await?;
                return Ok(());
            }
        };
        self.put("thread", root, &agent.to_string())?;
        self.put("source", &said.run_id.to_string(), &dm.ts)?;
        self.reaction(&dm.sender.channel, &dm.ts, true).await;
        Ok(())
    }

    async fn answer(
        &self,
        key: &str,
        ask: &str,
        version: i64,
        response: Response,
        destination: Destination<'_>,
    ) -> Result<()> {
        let sent = self.0.operator.answer(Answer {
            key: key.into(),
            ask_id: ask.into(),
            updated_at: version,
            conversation_id: destination
                .thread
                .map(|ts| self.conversation(destination.channel, ts)),
            response,
        });
        let status = match sent {
            Ok(Answered::Accepted) => return Ok(()),
            Ok(status) => status,
            Err(error) if error.kind == "storage" => return Err(()),
            Err(_) => {
                self.post(
                    &format!("answer:{key}"),
                    destination,
                    "Guaca could not use that answer. Try the buttons or open Guaca.",
                    &[],
                    None,
                )
                .await?;
                return Ok(());
            }
        };
        self.post(&format!("answer:{key}"), destination, resolution(status), &[], None).await?;
        Ok(())
    }

    async fn event(&self, owner: &Identity, event: &Event) -> Result<()> {
        match &event.fact {
            Fact::Reply { agent_name, run_id, conversation_id, text, has_files, .. } => {
                let Some(thread) = self.thread(owner, conversation_id.as_ref()) else {
                    return Ok(());
                };
                let destination = Destination { channel: &owner.channel, thread: Some(thread) };
                for (index, text) in blocks::split(text, REPLY_CHARS).iter().enumerate() {
                    self.post(
                        &format!("{}:{index}", event.id),
                        destination,
                        text,
                        &[],
                        Some(agent_name),
                    )
                    .await?;
                }
                if *has_files {
                    self.post(
                        &format!("{}:files", event.id),
                        destination,
                        OPEN_GUACA,
                        &[],
                        Some(agent_name),
                    )
                    .await?;
                }
                self.finish_reaction(owner, *run_id).await?;
            }
            Fact::Ask { change: AskChange::Opened { ask } } => {
                if self.thread(owner, ask.conversation_id.as_ref()).is_some() {
                    let state = self.state()?;
                    if let Some(current) = state.asks.iter().find(|current| current.id == ask.id) {
                        self.show_ask(owner, current, &state, None).await?;
                    }
                }
            }
            Fact::Ask { change: AskChange::Closed { ask_id, resolution } } => {
                self.close(owner, ask_id, resolution.clone()).await?;
            }
            Fact::Notify { items, link, in_conversation } if *in_conversation => {
                for item in items {
                    let Some(thread) = self.thread(owner, item.conversation_id.as_ref()) else {
                        continue;
                    };
                    let destination = Destination { channel: &owner.channel, thread: Some(thread) };
                    self.notice(
                        &event.id,
                        destination,
                        std::slice::from_ref(item),
                        link.as_deref(),
                    )
                    .await?;
                    if item.kind == NoticeKind::Failed {
                        if let Some(run_id) = item.run_id {
                            self.finish_reaction(owner, run_id).await?;
                        }
                    }
                }
            }
            Fact::Notify { items, link, .. } => {
                self.notify(owner, &event.id, items, link.as_deref()).await?;
            }
            Fact::Unknown => {}
        }
        Ok(())
    }

    async fn finish_reaction(&self, owner: &Identity, run: RunId) -> Result<()> {
        if let Some(ts) = self.get("source", &run.to_string())? {
            self.reaction(&owner.channel, &ts, false).await;
        }
        Ok(())
    }

    async fn notify(
        &self,
        owner: &Identity,
        tag: &str,
        items: &[Notice],
        link: Option<&str>,
    ) -> Result<()> {
        let state = self.state()?;
        let mut unseen = Vec::new();
        for item in items.iter().filter(|item| item.conversation_id.is_none()) {
            if let Some(id) = &item.ask_id {
                if let Some(ask) = state.asks.iter().find(|ask| &ask.id == id) {
                    self.show_ask(owner, ask, &state, link).await?;
                }
            } else if !matches!(item.kind, NoticeKind::Finished | NoticeKind::Failed)
                || state.unseen_results.iter().any(|result| Some(result.run_id) == item.run_id)
            {
                unseen.push(item.clone());
            }
        }
        let destination = Destination { channel: &owner.channel, thread: None };
        if !unseen.is_empty() {
            self.notice(tag, destination, &unseen, link).await?;
        }
        Ok(())
    }

    async fn notice(
        &self,
        tag: &str,
        destination: Destination<'_>,
        items: &[Notice],
        link: Option<&str>,
    ) -> Result<()> {
        let text = items
            .iter()
            .map(|item| format!("{}: {}", item.title, item.text))
            .collect::<Vec<_>>()
            .join("\n");
        let text = format!("{text}\n\n{LINK_LABEL}");
        let shown = blocks::split(&text, REPLY_CHARS);
        for (index, chunk) in shown.iter().enumerate() {
            let actions =
                if index + 1 == shown.len() { blocks::with_link(chunk, link) } else { vec![] };
            self.post(&format!("{tag}:{index}"), destination, chunk, &actions, None).await?;
        }
        Ok(())
    }

    async fn show_ask(
        &self,
        owner: &Identity,
        ask: &Ask,
        state: &State,
        link: Option<&str>,
    ) -> Result<()> {
        if ask.kind == AskKind::Settings
            || ask.kind != AskKind::Decision
                && ask.deadline.is_some_and(|deadline| deadline <= now())
        {
            return Ok(());
        }
        let agent = state
            .agents
            .iter()
            .find(|agent| agent.id == ask.agent_id)
            .map_or("An agent", |agent| agent.name.as_str());
        let (text, mut blocks) = blocks::question(ask, agent);
        if link.is_some() {
            blocks.extend(blocks::with_link(LINK_LABEL, link));
        }
        if let Some(mut card) = self.card(&ask.id)? {
            if !card.closed && card.version < ask.updated_at {
                self.update(&owner.channel, &card.ts, &text, &blocks).await?;
                card.version = ask.updated_at;
                self.save_card(&ask.id, &card)?;
            }
            return Ok(());
        }
        let thread = self.thread(owner, ask.conversation_id.as_ref());
        if ask.conversation_id.is_some() && thread.is_none() {
            return Ok(());
        }
        let destination = Destination { channel: &owner.channel, thread };
        let ts = self.post(&format!("ask:{}", ask.id), destination, &text, &blocks, None).await?;
        let card = Card {
            thread: thread.unwrap_or(&ts).to_owned(),
            ts,
            version: ask.updated_at,
            closed: false,
        };
        self.0
            .links
            .stage(&self.0.scope("thread"), &card.thread, &ask.agent_id.to_string())
            .map_err(|_| ())?;
        self.save_card(&ask.id, &card)?;
        Ok(())
    }

    async fn close(&self, owner: &Identity, id: &str, status: Answered) -> Result<()> {
        let Some(mut card) = self.card(id)? else { return Ok(()) };
        if !card.closed {
            self.update(&owner.channel, &card.ts, resolution(status), &[]).await?;
            card.closed = true;
            self.save_card(id, &card)?;
        }
        Ok(())
    }

    async fn update(&self, channel: &str, ts: &str, text: &str, blocks: &[Value]) -> Result<()> {
        let data = json!({ "channel": channel, "ts": ts, "text": text, "blocks": blocks, "mrkdwn": false });
        match self.0.web.write("chat.update", channel, &data).await {
            Ok(_) | Err(Fault::MissingMessage) => Ok(()),
            Err(_) => Err(()),
        }
    }

    async fn reaction(&self, channel: &str, ts: &str, add: bool) {
        let data = json!({ "channel": channel, "timestamp": ts, "name": WORKING });
        let method = if add { "reactions.add" } else { "reactions.remove" };
        let _ = self.0.web.write(method, channel, &data).await;
    }

    async fn post(
        &self,
        tag: &str,
        dst: Destination<'_>,
        text: &str,
        blocks: &[Value],
        agent: Option<&str>,
    ) -> Result<String> {
        let id = effect_id(&self.0.install, tag);
        if let Some(saved) = self.get("posted", tag)? {
            if saved != "pending" {
                return Ok(saved);
            }
            if let Some(ts) = self.find(dst, &id).await? {
                self.put("posted", tag, &ts)?;
                return Ok(ts);
            }
        } else {
            self.put("posted", tag, "pending")?;
        }
        let mut data = json!({
            "channel":dst.channel, "text":text, "mrkdwn":false, "parse":"none",
            "unfurl_links":false, "unfurl_media":false, "client_msg_id": id,
            "metadata":{"event_type":"guaca_post", "event_payload":{"id":id}},
        });
        if let Some(thread) = dst.thread {
            data["thread_ts"] = json!(thread);
        }
        if !blocks.is_empty() {
            data["blocks"] = json!(blocks);
        }
        if let Some(agent) = agent {
            data["username"] = json!(agent);
        }
        let ts = match self.0.web.write("chat.postMessage", dst.channel, &data).await {
            Ok(sent) => super::web::string(&sent, "ts").map_err(|_| ())?,
            Err(Fault::Duplicate) => self.find(dst, &id).await?.ok_or(())?,
            Err(Fault::Rejected | Fault::InvalidAuth) => {
                self.0.control.problem(Some(
                    "Slack refused a message. Check the bot token and the app’s permissions.",
                ));
                return Err(());
            }
            Err(_) => return Err(()),
        };
        self.put("posted", tag, &ts)?;
        Ok(ts)
    }

    async fn find(&self, dst: Destination<'_>, id: &str) -> Result<Option<String>> {
        let history = self.0.web.history(dst.channel, dst.thread).await.map_err(|_| ())?;
        Ok(history
            .iter()
            .find(|message| {
                message["client_msg_id"] == id
                    || (message["metadata"]["event_type"] == "guaca_post"
                        && message["metadata"]["event_payload"]["id"] == id)
            })
            .and_then(|message| message["ts"].as_str())
            .map(str::to_owned))
    }

    fn conversation(&self, channel: &str, thread: &str) -> ConversationId {
        ConversationId(format!("slack:{}:{channel}:{thread}", self.0.install))
    }

    fn thread<'c>(&self, owner: &Identity, id: Option<&'c ConversationId>) -> Option<&'c str> {
        id?.0.strip_prefix(&format!("slack:{}:{}:", self.0.install, owner.channel))
    }

    fn thread_agent(&self, thread: &str) -> Result<Option<AgentId>> {
        self.get("thread", thread)?.map(|agent| agent.parse().map_err(|_| ())).transpose()
    }

    fn card(&self, id: &str) -> Result<Option<Card>> {
        self.get("cards", id)?.map(|card| serde_json::from_str(&card).map_err(|_| ())).transpose()
    }

    fn save_card(&self, id: &str, card: &Card) -> Result<()> {
        self.put("cards", id, &serde_json::to_string(card).map_err(|_| ())?)
    }

    fn state(&self) -> Result<State> {
        self.0.operator.state().map_err(|_| ())
    }

    fn get(&self, scope: &str, key: &str) -> Result<Option<String>> {
        self.0.links.link(&self.0.scope(scope), key).map_err(|_| ())
    }

    fn put(&self, scope: &str, key: &str, value: &str) -> Result<()> {
        self.0.links.remember(&self.0.scope(scope), key, value).map_err(|_| ())
    }
}

fn resolution(status: Answered) -> &'static str {
    match status {
        Answered::Accepted | Answered::AlreadyAnswered => "Already answered.",
        Answered::Lapsed => "This question expired. Open Guaca to see what is waiting.",
        Answered::Changed => "This question changed. Use the latest buttons.",
    }
}

fn code_like(dm: &Dm) -> bool {
    dm.thread.is_none() && dm.text.len() == 6 && dm.text.bytes().all(|c| c.is_ascii_digit())
}

fn recipient<'a>(state: &State, text: &'a str) -> Option<(AgentId, &'a str)> {
    if let Some((name, message)) = text.split_once(':') {
        let matched: Vec<_> = state
            .agents
            .iter()
            .filter(|agent| {
                agent.name.eq_ignore_ascii_case(name.trim())
                    || blocks::label(state, agent).eq_ignore_ascii_case(name.trim())
            })
            .collect();
        if let [agent] = matched.as_slice() {
            return Some((agent.id, message.trim()));
        }
    }
    if let [agent] = state.agents.as_slice() {
        return Some((agent.id, text));
    }
    None
}

fn effect_id(installation: &str, tag: &str) -> String {
    let hash = Sha256::digest(format!("{installation}:{tag}"));
    let mut bytes = [0; 16];
    bytes.copy_from_slice(&hash[..16]);
    uuid::Builder::from_custom_bytes(bytes).into_uuid().to_string()
}

fn now() -> i64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis() as i64
}
