use serde_json::{json, Value};

use crate::operator::{Agent, Ask, AskKind, State};

pub(super) const ASK_ACTION: &str = "guaca_ask";
pub(super) const AGENT_ACTION: &str = "guaca_agent";
pub(super) const LINK_LABEL: &str = "Open in Guaca";
pub(super) const REPLY_CHARS: usize = 3999;
const BUTTON_CHARS: usize = 75;
const SECTION_CHARS: usize = 2999;
const BUTTONS_PER_BLOCK: usize = 25;

pub(super) fn split(text: &str, size: usize) -> Vec<&str> {
    let mut chunks = Vec::new();
    let mut rest = text.trim();
    while let Some((boundary, _)) = rest.char_indices().nth(size) {
        let prefix = &rest[..boundary];
        let cut = prefix
            .rfind("\n\n")
            .or_else(|| prefix.rfind(char::is_whitespace))
            .filter(|at| *at > boundary / 2)
            .unwrap_or(boundary);
        chunks.push(rest[..cut].trim_end());
        rest = rest[cut..].trim_start();
    }
    if !rest.is_empty() {
        chunks.push(rest);
    }
    chunks
}

fn section(text: &str) -> Value {
    json!({"type":"section", "text":{"type":"plain_text", "text":text}})
}

fn action(label: &str, action_id: &str, value: &str) -> Value {
    let mut chars = label.chars();
    let mut label: String = chars.by_ref().take(BUTTON_CHARS).collect();
    if chars.next().is_some() {
        label.pop();
        label.push('…');
    }
    json!({
        "type":"button", "text":{"type":"plain_text", "text":label},
        "action_id":action_id, "value":value
    })
}

pub(super) fn question(ask: &Ask, name: &str) -> (String, Vec<Value>) {
    let headline = format!("{name} asks: {}", ask.text);
    let mut body = headline.clone();
    for line in &ask.context {
        body.push('\n');
        body.push_str(line);
    }
    if !ask.choices.is_empty() {
        let choices: Vec<_> = ask
            .choices
            .iter()
            .enumerate()
            .map(|(index, label)| format!("{}. {label}", index + 1))
            .collect();
        body.push_str("\n\n");
        body.push_str(&choices.join("\n"));
    }
    if !matches!(ask.kind, AskKind::Permission | AskKind::Settings) {
        body.push_str("\n\nYou can also reply in this thread.");
    }
    let mut blocks: Vec<_> = split(&body, SECTION_CHARS).into_iter().map(section).collect();
    if !ask.choices.is_empty() {
        let buttons: Vec<_> = ask
            .choices
            .iter()
            .enumerate()
            .map(|(index, label)| {
                action(
                    label,
                    &format!("{ASK_ACTION}:{index}"),
                    &format!("{}:{}:{index}", ask.id, ask.updated_at),
                )
            })
            .collect();
        blocks.push(json!({"type":"actions", "elements":buttons}));
    }
    (headline.chars().take(REPLY_CHARS).collect(), blocks)
}

pub(super) fn choose(state: &State, source: &str) -> Vec<Value> {
    let mut blocks = vec![section("Which agent should get your message?")];
    let selectable: Vec<_> = state.agents.iter().filter(|agent| !agent.name.is_empty()).collect();
    for agents in selectable.chunks(BUTTONS_PER_BLOCK) {
        let buttons: Vec<_> = agents
            .iter()
            .map(|agent| {
                action(
                    &label(state, agent),
                    &format!("{AGENT_ACTION}:{}", agent.id),
                    &format!("{source}:{}", agent.id),
                )
            })
            .collect();
        blocks.push(json!({"type":"actions", "elements":buttons}));
    }
    blocks
}

pub(super) fn label(state: &State, agent: &Agent) -> String {
    if state.agents.iter().filter(|other| other.name.eq_ignore_ascii_case(&agent.name)).count() > 1
    {
        if let Some(group) = state.groups.iter().find(|group| group.id == agent.group_id) {
            return format!("{}/{}", group.name, agent.name);
        }
    }
    agent.name.clone()
}

pub(super) fn with_link(text: &str, link: Option<&str>) -> Vec<Value> {
    let mut parts: Vec<_> = split(text, SECTION_CHARS).into_iter().map(section).collect();
    if let Some(link) = link.filter(|url| {
        reqwest::Url::parse(url).is_ok_and(|url| {
            matches!(url.scheme(), "http" | "https")
                && url.username().is_empty()
                && url.password().is_none()
        })
    }) {
        parts.push(json!({"type":"actions", "elements":[{
            "type":"button", "action_id":"open_guaca",
            "text":{"type":"plain_text", "text":LINK_LABEL}, "url":link
        }]}));
    }
    parts
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::operator::AgentId;

    #[test]
    fn a_long_choice_fits_the_button_and_is_kept_in_full_in_the_card() {
        let label = "é".repeat(120);
        let ask = Ask {
            id: "ask".into(),
            kind: AskKind::Decision,
            agent_id: AgentId::new(),
            run_id: None,
            conversation_id: None,
            text: "Which option?".into(),
            context: vec!["The whole label goes here.".into()],
            choices: vec![label.clone()],
            deadline: None,
            updated_at: 1,
        };
        let (_, blocks) = question(&ask, "Pip");
        assert!(blocks[0]["text"]["text"].as_str().unwrap().contains(&label));
        assert_eq!(
            blocks[1]["elements"][0]["text"]["text"].as_str().unwrap().chars().count(),
            BUTTON_CHARS
        );
        assert_eq!(blocks[1]["elements"][0]["value"], "ask:1:0");
    }
}
