mod blocks;
mod socket;
mod trust;
mod web;

use std::sync::Arc;
use std::time::Duration;

use serde_json::Value;
use tokio::sync::Notify;
use tokio::time::{sleep, Instant};
use tracing::instrument::WithSubscriber;
use tracing::subscriber::NoSubscriber;

use crate::operator::{InterfaceLinks, Operator};

pub use trust::Identity;
pub use web::{Fault, Web};

use self::trust::{Dm, Input};

mod session;
use session::Session;

const FIRST_RETRY: Duration = Duration::from_millis(500);
const LAST_RETRY: Duration = Duration::from_secs(30);
const POLL: Duration = Duration::from_millis(250);

pub enum Pair {
    Paired,
    Refused,
    Ignore,
}

pub trait Control: Send + Sync {
    fn identity(&self) -> Option<Identity>;
    fn pair(&self, dm: &Identity, text: &str) -> Option<Pair>;
    fn connected(&self, connected: bool);
    fn problem(&self, problem: Option<&'static str>);
}

pub struct Slack {
    operator: Operator,
    links: InterfaceLinks,
    web: Web,
    control: Arc<dyn Control>,
    install: String,
    team: String,
    bot: String,
    initial: Option<String>,
    ready: Notify,
    redialed: Notify,
}

impl Slack {
    pub fn new(
        operator: Operator,
        web: Web,
        control: Arc<dyn Control>,
        installation: (String, String, String),
        initial: Option<String>,
    ) -> Self {
        let (install, team, bot) = installation;
        let links = operator.interface_links();
        Self {
            operator,
            links,
            web,
            control,
            install,
            team,
            bot,
            initial,
            ready: Notify::new(),
            redialed: Notify::new(),
        }
    }

    fn scope(&self, label: &str) -> String {
        format!("slack:{}:{label}", self.install)
    }

    fn stage(&self, input: &Input) -> bool {
        let key = input.key();
        let result = self.links.link(&self.scope("received"), &key).and_then(|received| {
            if received.is_none() {
                let data = serde_json::to_string(input).expect("Slack input serializes");
                self.links.stage(&self.scope("inbox"), &key, &data)?;
                self.ready.notify_one();
            }
            Ok(())
        });
        result.is_ok()
    }

    fn envelope(&self, value: &Value) -> bool {
        let Some(input) = Input::read(value, &self.team, &self.web) else { return true };
        if input.sender().user == self.bot {
            return true;
        }
        self.stage(&input)
    }

    async fn read_socket(&self) {
        let mut first = self.initial.clone();
        let mut retry = FIRST_RETRY;
        loop {
            let url = match first.take() {
                Some(url) => Ok(url),
                None => self.web.open().await,
            };
            match url {
                Ok(url) => {
                    let opened = Instant::now();
                    socket::receive(
                        &url,
                        || {
                            self.control.connected(true);
                            if self.control.identity().is_some() {
                                self.redialed.notify_one();
                            }
                        },
                        |frame| self.envelope(frame),
                    )
                    .with_subscriber(NoSubscriber::new())
                    .await;
                    self.control.connected(false);
                    if opened.elapsed() > LAST_RETRY {
                        retry = FIRST_RETRY;
                    }
                }
                Err(Fault::InvalidAuth | Fault::Rejected) => {
                    self.control
                        .problem(Some("Slack refused the app token. Check it or reconnect."));
                }
                Err(Fault::Retry(wait)) => {
                    sleep(wait).await;
                }
                Err(_) => {}
            }
            sleep(retry).await;
            retry = (retry * 2).min(LAST_RETRY);
        }
    }

    async fn backfill(&self, owner: Identity) {
        let Ok(history) = self.web.history(&owner.channel, None).await else { return };
        let mut incoming = Vec::new();
        let threads = history
            .iter()
            .filter(|item| item["reply_count"].as_u64().is_some_and(|count| count > 0));
        for item in threads.take(web::HISTORY) {
            let Some(ts) = item["ts"].as_str() else { continue };
            if self.links.link(&self.scope("thread"), ts).is_ok_and(|name| name.is_some()) {
                if let Ok(replies) = self.web.history(&owner.channel, Some(ts)).await {
                    incoming.extend(replies);
                }
            }
        }
        incoming.extend(history);
        let floor = self.links.link(&self.scope("session"), "pairedAt").ok().flatten();
        let Some(floor) = floor else { return };
        let mut messages: Vec<_> = incoming
            .iter()
            .filter_map(|event| Dm::read(event, &owner.team, &owner.channel, &self.web))
            .filter(|dm| dm.sender == owner && dm.ts > floor)
            .collect();
        messages.sort_unstable_by(|a, b| a.ts.cmp(&b.ts));
        for dm in messages.into_iter().rev().take(web::HISTORY).rev() {
            self.stage(&Input::Message(dm));
        }
    }

    async fn work(&self) {
        let session = Session::new(self);
        loop {
            if session.tick().await.is_err() {
                self.control.problem(Some("Slack could not take a message. Guaca will try again."));
                sleep(FIRST_RETRY).await;
            }
            tokio::select! {
                _ = self.ready.notified() => {}
                _ = sleep(POLL) => {}
            }
        }
    }

    async fn refuse_strangers(&self) {
        let session = Session::new(self);
        loop {
            let _ = session.refuse_strangers().await;
            sleep(POLL).await;
        }
    }

    async fn catch_up(&self) {
        loop {
            self.redialed.notified().await;
            if let Some(owner) = self.control.identity() {
                self.backfill(owner).await;
            }
        }
    }
}

impl super::Adapter for Slack {
    async fn run(self) {
        tokio::join!(self.read_socket(), self.work(), self.catch_up(), self.refuse_strangers());
    }
}
