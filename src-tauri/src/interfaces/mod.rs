pub(crate) mod slack;

use std::future::Future;
use std::sync::{Arc, Weak};

use parking_lot::Mutex;
use serde::Serialize;
use tokio::task::JoinHandle;

use crate::commands::{CommandError, Reply};
use crate::config::SlackConfig;
use crate::domain::now_ms;
use crate::operator::Operator;
use crate::runtime::Runtime;
use crate::secrets::Secret;

use self::slack::{Control, Fault, Identity, Pair, Slack, Web};

const DEFAULT_API: &str = "https://slack.com/api";
const PAIR_MS: i64 = 10 * 60 * 1000;
const CODE_SPACE: u32 = 1_000_000;
const GUESS_LIMIT: u8 = 10;
const TOKEN_BYTES: usize = 512;

trait Adapter {
    fn run(self) -> impl Future<Output = ()> + Send;
}

#[derive(Clone, Debug, Default, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Status {
    pub enabled: bool,
    pub connected: bool,
    pub pairing_code: Option<String>,
    pub pairing_expires_at: Option<i64>,
    pub paired_as: Option<Identity>,
    pub problem: Option<&'static str>,
}

struct Code {
    value: String,
    expires_at: i64,
    wrong: u8,
}

impl Code {
    fn new() -> Reply<Self> {
        use ring::rand::{SecureRandom, SystemRandom};

        let random = SystemRandom::new();
        let mut bytes = [0; 4];
        loop {
            random
                .fill(&mut bytes)
                .map_err(|_| problem("Guaca could not make a pairing code. Try again."))?;
            let number = u32::from_ne_bytes(bytes);
            if number < u32::MAX - u32::MAX % CODE_SPACE {
                return Ok(Self {
                    value: format!("{:06}", number % CODE_SPACE),
                    expires_at: now_ms() + PAIR_MS,
                    wrong: 0,
                });
            }
        }
    }

    fn usable(&self, now: i64) -> bool {
        self.expires_at > now && self.wrong < GUESS_LIMIT
    }
}

#[derive(Default)]
struct Running {
    installation: Option<String>,
    task: Option<JoinHandle<()>>,
    connected: bool,
    paired: Option<Identity>,
    code: Option<Code>,
    problem: Option<&'static str>,
}

impl Drop for Running {
    fn drop(&mut self) {
        if let Some(task) = self.task.take() {
            task.abort();
        }
    }
}

pub struct Interfaces {
    runtime: Runtime,
    api: String,
    run: Mutex<Running>,
    change: tokio::sync::Mutex<()>,
}

impl Interfaces {
    pub fn open(runtime: Runtime) -> Arc<Self> {
        let api = std::env::var("GUACA_SLACK_API").unwrap_or_else(|_| DEFAULT_API.into());
        Self::at(runtime, api)
    }

    pub fn at(runtime: Runtime, api: String) -> Arc<Self> {
        let saved = runtime.config().interfaces.slack;
        let control = Arc::new(Self {
            runtime,
            api,
            run: Mutex::new(Running::default()),
            change: tokio::sync::Mutex::new(()),
        });
        if let Some(saved) = saved {
            if let Some(web) = control.web(&saved.bot_token, &saved.app_token) {
                let code = if saved.paired.is_none() { Code::new().ok() } else { None };
                control.start(&mut control.run.lock(), saved, web, code, None);
            } else {
                let mut run = control.run.lock();
                run.installation = Some(saved.installation);
                run.paired = saved.paired;
                run.problem = Some("Check the Slack address on the host, then reconnect.");
            }
        }
        control
    }

    pub fn status(&self) -> Status {
        status(&self.run.lock(), now_ms())
    }

    pub async fn connect(self: &Arc<Self>, bot_token: String, app_token: String) -> Reply<Status> {
        let _change = self.change.lock().await;
        if self.run.lock().installation.is_some() {
            return Err(problem("Disconnect Slack before connecting another app."));
        }
        let bot = token(&bot_token, "xoxb-", "Paste the bot token that starts with xoxb-.")?;
        let app = token(&app_token, "xapp-", "Paste the app token that starts with xapp-.")?;
        let web = self
            .web(&bot, &app)
            .ok_or_else(|| problem("Check the Slack address on the host, then try again."))?;
        let (team, bot_user) = web.auth().await.map_err(|fault| match fault {
            Fault::InvalidAuth | Fault::Rejected => {
                problem("Slack refused the bot token. Check OAuth & Permissions and try again.")
            }
            _ => problem("Slack did not answer. Check the connection and try again."),
        })?;
        let url = web.open().await.map_err(|fault| match fault {
            Fault::InvalidAuth | Fault::Rejected => problem("Slack refused the app token. Check Socket Mode and the connections:write permission."),
            _ => problem("Slack did not open Socket Mode. Try again."),
        })?;
        let code = Code::new()?;
        let saved = SlackConfig {
            installation: uuid::Uuid::new_v4().simple().to_string(),
            team,
            bot_user,
            bot_token: bot,
            app_token: app,
            paired: None,
        };
        let mut run = self.run.lock();
        self.runtime.change_config::<CommandError>(|config| {
            config.interfaces.slack = Some(saved.clone());
            Ok(())
        })?;
        self.start(&mut run, saved, web, Some(code), Some(url));
        Ok(status(&run, now_ms()))
    }

    pub async fn disconnect(&self) -> Reply<Status> {
        let _change = self.change.lock().await;
        let mut run = self.run.lock();
        if run.installation.is_some() {
            self.runtime.change_config::<CommandError>(|config| {
                config.interfaces.slack = None;
                Ok(())
            })?;
            *run = Running::default();
        }
        Ok(status(&run, now_ms()))
    }

    pub fn new_code(&self) -> Reply<Status> {
        let mut run = self.run.lock();
        if run.installation.is_none() || run.paired.is_some() {
            return Err(problem("Connect an unpaired Slack app to make a pairing code."));
        }
        let code = loop {
            let next = Code::new()?;
            if run.code.as_ref().is_none_or(|code| code.value != next.value) {
                break next;
            }
        };
        run.code = Some(code);
        Ok(status(&run, now_ms()))
    }

    fn web(&self, bot: &Secret, app: &Secret) -> Option<Web> {
        Web::new(&self.api, bot.expose().to_owned(), app.expose().to_owned())
    }

    fn start(
        self: &Arc<Self>,
        run: &mut Running,
        saved: SlackConfig,
        web: Web,
        code: Option<Code>,
        url: Option<String>,
    ) {
        let installation = saved.installation;
        let hooks =
            Arc::new(Hooks { host: Arc::downgrade(self), installation: installation.clone() });
        let slack = Slack::new(
            Operator::new(self.runtime.clone()),
            web,
            hooks,
            (installation.clone(), saved.team, saved.bot_user),
            url,
        );
        *run = Running {
            installation: Some(installation),
            paired: saved.paired,
            code,
            task: Some(tokio::spawn(slack.run())),
            ..Running::default()
        };
    }
}

struct Hooks {
    host: Weak<Interfaces>,
    installation: String,
}

impl Hooks {
    fn with<T>(&self, apply: impl FnOnce(&Interfaces, &mut Running) -> T) -> Option<T> {
        let host = self.host.upgrade()?;
        let mut run = host.run.lock();
        (run.installation.as_ref() == Some(&self.installation)).then(|| apply(&host, &mut run))
    }
}

impl Control for Hooks {
    fn identity(&self) -> Option<Identity> {
        self.with(|_, run| run.paired.clone()).flatten()
    }

    fn pair(&self, dm: &Identity, text: &str) -> Option<Pair> {
        self.with(|host, run| {
            if run.paired.is_some() {
                return Some(Pair::Ignore);
            }
            let Some(code) = run.code.as_mut().filter(|code| code.usable(now_ms())) else {
                return Some(Pair::Refused);
            };
            if code.value != text {
                code.wrong = code.wrong.saturating_add(1);
                return Some(Pair::Refused);
            }
            host.runtime
                .change_config::<CommandError>(|config| {
                    let saved = config
                        .interfaces
                        .slack
                        .as_mut()
                        .filter(|saved| {
                            saved.installation == self.installation && saved.team == dm.team
                        })
                        .ok_or_else(|| problem("Slack was disconnected. Connect it again."))?;
                    saved.paired = Some(dm.clone());
                    Ok(())
                })
                .ok()?;
            run.paired = Some(dm.clone());
            run.code = None;
            Some(Pair::Paired)
        })
        .unwrap_or(Some(Pair::Ignore))
    }

    fn connected(&self, connected: bool) {
        self.with(|_, run| {
            run.connected = connected;
            if connected {
                run.problem = None;
            }
        });
    }

    fn problem(&self, problem: Option<&'static str>) {
        self.with(|_, run| run.problem = problem);
    }
}

fn status(run: &Running, now: i64) -> Status {
    let code = run.code.as_ref().filter(|code| code.usable(now));
    Status {
        enabled: run.installation.is_some(),
        connected: run.connected,
        pairing_code: code.map(|code| code.value.clone()),
        pairing_expires_at: code.map(|code| code.expires_at),
        paired_as: run.paired.clone(),
        problem: run.problem,
    }
}

fn token(raw: &str, prefix: &str, message: &str) -> Reply<Secret> {
    let raw = raw.trim();
    if raw.strip_prefix(prefix).is_none_or(str::is_empty)
        || raw.len() > TOKEN_BYTES
        || !raw.bytes().all(|byte| byte.is_ascii_alphanumeric() || byte == b'-')
    {
        return Err(problem(message));
    }
    Ok(Secret::from(raw))
}

fn problem(message: &str) -> CommandError {
    CommandError::new("interface", message)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_code_stops_accepting_guesses_at_its_deadline_or_guess_limit() {
        let mut code = Code::new().unwrap();
        assert!(code.usable(code.expires_at - 1));
        assert!(!code.usable(code.expires_at));
        code.wrong = GUESS_LIMIT;
        assert!(!code.usable(code.expires_at - 1));
    }
}
