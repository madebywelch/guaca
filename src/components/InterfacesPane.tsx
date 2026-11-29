import { type FormEvent, useEffect, useRef, useState } from "react";
import { api, openExternal } from "../lib/ipc";
import agentManifest from "../lib/slack/agent.json?raw";
import messagesManifest from "../lib/slack/messages.json?raw";
import { errorMessage, type SlackStatus } from "../lib/types";

const STATUS_MS = 1500;
const SLACK_APPS = "https://api.slack.com/apps";

export function InterfacesPane() {
  const [status, setStatus] = useState<SlackStatus>();
  const [readError, setReadError] = useState("");
  const [actionError, setActionError] = useState("");
  const [busy, setBusy] = useState(false);
  const [other, setOther] = useState(false);
  const [copied, setCopied] = useState(false);
  const [showManifest, setShowManifest] = useState(false);
  const revision = useRef(0);
  const saving = useRef(false);
  const manifest = other ? messagesManifest : agentManifest;

  useEffect(() => {
    let mounted = true;
    let timer: ReturnType<typeof setTimeout>;
    const refresh = async () => {
      const before = revision.current;
      if (!saving.current) {
        try {
          const next = await api.interfaceStatus();
          if (mounted && before === revision.current) {
            setStatus(next);
            setReadError("");
          }
        } catch (err) {
          if (mounted && before === revision.current) setReadError(errorMessage(err));
        }
      }
      if (mounted) timer = setTimeout(refresh, STATUS_MS);
    };
    void refresh();
    return () => {
      mounted = false;
      clearTimeout(timer);
    };
  }, []);

  const change = async (apply: () => Promise<SlackStatus>) => {
    saving.current = true;
    revision.current += 1;
    setBusy(true);
    setActionError("");
    try {
      setStatus(await apply());
    } catch (err) {
      setActionError(errorMessage(err));
    } finally {
      saving.current = false;
      setBusy(false);
    }
  };

  const connect = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    void change(async () => {
      const next = await api.interfaceConnect(
        String(fields.get("bot-token") ?? ""),
        String(fields.get("app-token") ?? ""),
      );
      form.reset();
      return next;
    });
  };

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(manifest);
      setCopied(true);
      setShowManifest(false);
    } catch {
      setShowManifest(true);
    }
  };

  const identity = status?.pairedAs;
  const connection = status?.enabled
    ? status.connected
      ? "Connected"
      : "Connecting to Slack"
    : "Off";

  return (
    <>
      <h3 className="settings__title">Interfaces</h3>
      <section className="slack-settings" aria-label="Slack">
        <div className="slack-settings__head">
          <h4 className="field__label">Slack</h4>
          {status && (
            <span className="field__hint slack-settings__status" role="status">
              {connection}
            </span>
          )}
        </div>
        <p className="settings__lede">
          Slack stores the answers your agents send there once you connect.
        </p>

        {status?.enabled === false && (
          <>
            <ol className="slack-settings__steps">
              <li>Copy the manifest below.</li>
              <li>
                In Slack, choose Create New App, then From a manifest. Pick your workspace, paste
                the manifest, and choose Create.
              </li>
              <li>Choose Install to Workspace, then Allow.</li>
              <li>In OAuth &amp; Permissions, copy the Bot User OAuth Token.</li>
              <li>
                In Basic Information, open App-Level Tokens. Generate a token with{" "}
                <code>connections:write</code> and copy it.
              </li>
              <li>Paste both tokens below and choose Connect.</li>
              <li>In your Slack app’s Messages tab, send the six-digit code Guaca shows.</li>
            </ol>
            <div className="slack-settings__actions">
              <button className="btn" type="button" onClick={() => void copy()}>
                {copied ? "Manifest copied" : "Copy manifest"}
              </button>
              <button
                className="btn"
                type="button"
                onClick={() =>
                  void openExternal(SLACK_APPS).catch((err) => setActionError(errorMessage(err)))
                }
              >
                Open Slack app settings
              </button>
            </div>
            <button
              type="button"
              className="slack-settings__link"
              onClick={() => {
                setOther(!other);
                setCopied(false);
                setShowManifest(false);
              }}
            >
              {other ? "Use the default manifest" : "Try the other manifest"}
            </button>
            {other && (
              <p className="field__hint">
                This manifest uses the plain Messages tab. Try it if the default app does not open a
                conversation in your workspace.
              </p>
            )}
            {showManifest && (
              <label className="field">
                <span className="field__label">Select and copy this manifest</span>
                <textarea
                  className="input"
                  readOnly
                  value={manifest}
                  rows={7}
                  onFocus={(event) => event.currentTarget.select()}
                />
              </label>
            )}

            <form className="slack-settings__form" onSubmit={connect}>
              <label className="field">
                <span className="field__label">Bot token</span>
                <input
                  className="input"
                  type="password"
                  name="bot-token"
                  placeholder="xoxb-…"
                  autoComplete="off"
                  spellCheck={false}
                  required
                />
              </label>
              <label className="field">
                <span className="field__label">App token</span>
                <input
                  className="input"
                  type="password"
                  name="app-token"
                  placeholder="xapp-…"
                  autoComplete="off"
                  spellCheck={false}
                  required
                />
              </label>
              <div className="slack-settings__actions">
                <button type="submit" className="btn btn--primary" disabled={busy}>
                  {busy ? "Connecting…" : "Connect"}
                </button>
              </div>
            </form>
          </>
        )}

        {status?.enabled && (
          <div className="slack-settings__form">
            {identity ? (
              <>
                <p className="field__label">Paired as {identity.user}</p>
                <p className="field__hint">
                  Write an agent’s name followed by a colon and your message. You can keep talking
                  to that agent in the same thread.
                </p>
              </>
            ) : (
              <>
                <p className="field__label">Pair with Slack</p>
                <p className="field__hint">
                  In your Slack app’s Messages tab, send the six-digit code Guaca shows.
                </p>
                {!status.connected ? (
                  <p className="field__hint">The code will appear when Slack connects.</p>
                ) : status.pairingCode ? (
                  <>
                    <output className="slack-settings__code" aria-label="Pairing code">
                      <code>{status.pairingCode}</code>
                    </output>
                    <p className="field__hint">The code works once and expires after 10 minutes.</p>
                  </>
                ) : (
                  <p className="field__hint">Get a new code to pair your Slack account.</p>
                )}
              </>
            )}
            <div className="slack-settings__actions">
              {identity && (
                <button
                  type="button"
                  className="btn btn--primary"
                  onClick={() => {
                    const url = `https://app.slack.com/client/${encodeURIComponent(identity.team)}/${encodeURIComponent(identity.channel)}`;
                    void openExternal(url).catch((err) => setActionError(errorMessage(err)));
                  }}
                >
                  Open Slack conversation
                </button>
              )}
              {!identity && (
                <button
                  type="button"
                  className="btn"
                  disabled={busy}
                  onClick={() => void change(api.interfacePairingCode)}
                >
                  New pairing code
                </button>
              )}
              <button
                type="button"
                className="btn"
                disabled={busy}
                onClick={() => void change(api.interfaceDisconnect)}
              >
                Disconnect
              </button>
            </div>
          </div>
        )}

        {!status && !readError && <p className="field__hint">Checking Slack…</p>}
        {(actionError || readError || status?.problem) && (
          <p role="alert" className="banner banner--error">
            {actionError || readError || status?.problem}
          </p>
        )}
      </section>
    </>
  );
}
