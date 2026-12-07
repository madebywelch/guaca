# Hosting

Guaca is a native desktop client connected to a `guacad` host. The host runs
agents, schedules and plugins. It can run in Docker on the same
Mac or on an always-on remote machine. Closing the app stops no backend work.
A container on a sleeping laptop still sleeps; unattended work needs a host
that stays awake.

## What self-hosting guarantees

Guaca is one product with one build. These are the five promises that build
makes to someone who runs it themselves.

- **The same open-source build.** There is no edition a self-hoster cannot
  have. `install.sh` installs the app from this source and the same
  `Dockerfile` runs the daemon, with no feature withheld from a workspace that
  is not ours. The differences between a desktop and a box are facts about a
  machine — a box has no operator's Downloads folder — and
  [Resources belong to the backend](#resources-belong-to-the-backend) names
  each one.
- **No account.** Signing in to a Guaca account is optional and is about
  connectors, not about Guaca. A workspace opens, takes turns, keeps its
  schedules and its memory, and answers its settings pane with no account file
  at all and with `guaca.bot` unreachable.
- **Nothing in the runtime depends on that service except its connectors.**
  Gmail, Calendar and Drive can instead use a connector you run with your own
  Google OAuth client, as described below. GitHub access through the existing
  account still uses that account's service. Everything else runs on the
  operator's own keys and the operator's own machine. Where a self-hoster has
  not signed in, or has signed in and the service has since gone away, the
  connector refuses in its own pane with a sentence naming what to fix rather
  than holding a turn, a boot or the page.
- **Your groups are yours to move.** A group exports to a versioned file and
  imports into another workspace
  ([Moving an existing workspace](#moving-an-existing-workspace)), and a whole
  workspace is a directory and a volume anyone can copy. Nothing asks this
  project's service for permission to exist, and nothing stops working because
  an address changed.
- **What leaves the host is what you set up, and nothing else.** Turns go to
  the provider you chose. The other destinations are each a key or a switch you
  can see: E2B and Kernel for computers and browsers, connectors, the push
  address, the update feed, and the web. An agent's web search goes to the
  provider that answers its turns (OpenAI for a ChatGPT plan, Anthropic through
  the `claude` program, OpenRouter), or, for any other endpoint, to Brave Search
  or Tavily only once you paste that service's key in **Settings → Provider**,
  which names the destination under the field. A page an agent reads with
  `read_page` is fetched by the host itself, straight from the site at that
  address: the site sees the host's address and a request for that page, and
  nothing else of the workspace. That fetch never reaches the host's own
  network, its own public address or anything else on the networks it is
  directly connected to, or a cloud metadata address, and each agent's **Web
  reading** switch
  turns both off. There is no telemetry.

[`src-tauri/tests/unreachable.rs`](../src-tauri/tests/unreachable.rs) holds the
second and third as a test: it starts a host with every `guaca.bot` route
pointed at a port that refuses connections, creates a group and an agent,
takes a turn against a scripted model, fires a routine, reads the settings
pane, and holds every call to a deadline so a workspace that waited on the
service fails as that test rather than as a timeout. It also asserts the
refusal a connector gives when the account is absent, and that a workspace
signed in to a service that has since vanished still takes a turn.
`./scripts/ci.sh` runs it in the daemon phase.

## Your own Google connector

You can run the connector beside your host with your own Google OAuth client.
The connector keeps the Google grant on your machine and does not need a Guaca
account. It uses the same connector implementation as the existing service.

1. In Google Cloud Console, create or choose a project and enable the Gmail API,
   Google Calendar API, and Google Drive API. Configure the OAuth consent
   screen with an app name, support email, and audience. For an external app in
   testing, add your Google address as a test user. Google expires refresh
   tokens for these scopes after seven days in testing, so you must authorize
   again; publishing and verification have separate requirements.
2. Create an OAuth client of type **Web application**. Register the exact
   redirect URI `https://YOUR-CONNECTOR-ORIGIN/api/auth/callback/google`. Use a
   stable HTTPS origin reachable by your browser and by the host. Google permits
   HTTP for localhost testing, but not an arbitrary remote HTTP origin.
3. Add the scopes you intend to use to the consent screen: `openid`, `email`,
   `profile`, `https://www.googleapis.com/auth/gmail.readonly`,
   `https://www.googleapis.com/auth/gmail.send`,
   `https://www.googleapis.com/auth/calendar`,
   `https://www.googleapis.com/auth/drive.file`, and
   `https://www.googleapis.com/auth/drive.readonly`. The connector requests
   only the capabilities you select. Gmail and Drive include restricted scopes;
   Google may require verification or a security assessment for broader use.
4. In `connectors/google`, copy `.dev.vars.example` to `.dev.vars`, restrict
   the file to your user, and fill in the origin, Google client ID and secret,
   and two different random secrets for `BETTER_AUTH_SECRET` and
   `SELFHOST_BEARER`. `openssl rand -hex 32` makes a suitable value for each.
   Keep this file and the `connector-data` volume private and backed up: losing
   the auth secret makes stored Google tokens unreadable.
5. Run `docker compose -f compose.yml up -d --build` in that directory. The
   connector listens on loopback port 8788. Put a TLS reverse proxy in front of
   it for the registered HTTPS origin; disable access logs, or configure them to
   omit query strings, because the browser handoff contains a short-lived code.
   Do not expose the loopback port directly to the network.
6. Set `GUACA_ACCOUNT_ORIGIN` on the host to the connector's HTTPS origin and
   `GUACA_BROKER_BEARER` to the same value as `SELFHOST_BEARER`, then restart
   the host. The root `docker-compose.yml` forwards both variables; for that
   setup, put them in a private `.env` beside the file before restarting.
   Open the connector from Settings, choose the Google capabilities, and
   complete Google's consent screen. The sign-out control explains how to
   remove the configured bearer; it cannot remove an environment variable.

### Updating the connector to store labels instead of identity tokens

Run these commands from `connectors/google`. First build the new image and
apply its compatible schema and label backfill while the old connector still
serves requests:

```sh
docker compose -f compose.yml build connector
docker compose -f compose.yml run --rm --no-deps connector pnpm exec wrangler d1 migrations apply guaca-connectors --local --config wrangler.selfhost.jsonc --persist-to /data
```

The migrations preserve identity tokens. If building or replacing the container
fails, the old code can still read every existing connection label. Do not
finalize while the old code is serving requests.

Replace the running container with the new image, then finalize only after that
command succeeds:

```sh
docker compose -f compose.yml up -d --no-deps --wait --wait-timeout 120 connector &&
docker compose -f compose.yml exec -T connector sh -eu <<'SH'
cat migrations/0006_account_label_from_id_token.sql finalize-account-labels.sql > /tmp/connection-labels.sql
pnpm exec wrangler d1 execute guaca-connectors --local --config wrangler.selfhost.jsonc --persist-to /data --file /tmp/connection-labels.sql
pnpm exec wrangler d1 execute guaca-connectors --local --config wrangler.selfhost.jsonc --persist-to /data --json --command "SELECT count(*) AS stored FROM account WHERE idToken IS NOT NULL" |
  node -e 'const [r] = JSON.parse(require("node:fs").readFileSync(0, "utf8")); if (r.results[0].stored !== 0) process.exit(1)'
rm /tmp/connection-labels.sql
SH
```

Finalization backfills any account created or updated by the old code between
migration and replacement, then clears its identity token. A token is
authoritative over an older label during this transition. The SQL backfill is
reused, not duplicated, and rows with no token keep their labels. Finalization
is one bounded operation and is safe to repeat; it is not a CI rerun.

## The runtime runs in the host, and every window is a client

The native client no longer constructs `Runtime`, opens the live database or
starts schedulers. `app.rs` wires the window, notifications, menu bar, local
file forwarding, Docker setup and read-only exports from the previous desktop
workspace. `server/mod.rs` and `boot.rs` own runtime startup.

The desktop and browser use the same HTTP commands and WebSocket events.
Tauri remains an optional Cargo feature. Build the backend with
`--no-default-features --features server`; it requires no native webview.
`Deployment::Desktop` remains for library compatibility and tests, not as an
alternative startup mode in the downloadable application.

## Portable hosts now, managed compute spaces next

This change delivers the native desktop client, local Docker setup, explicit
remote-host connections, and group export/import. Both local Docker and a VPS
run the same server runtime. `Deployment::Desktop` remains for compatibility;
managed hosting does not need another runtime variant.

The next phase is a managed Guaca product with persistent compute spaces.
The user signs in, creates or selects a space, and the app discovers its
connection. Provisioning, ownership, billing, and workspace discovery belong
to the managed service. They are not implemented by this change.

`guaca.bot` remains the central identity and integration service for providers
such as Google, serving Gmail, Calendar, and Drive tools. Its account and
provider grants must be separate from the lifecycle and address of a compute
space. The intended authorization boundary is described in
[The account](ACCOUNT.md#managed-compute-is-the-next-phase).

Self-hosting remains supported without a Guaca account unless an integration
requires it. Explicit host addresses are part of that option. SSH tunnels and
Tailscale can support testing or private deployments; a particular Tailnet
hostname is not part of the managed product's sign-in contract. Managed users
should not configure host addresses, Docker, or callback URLs.

## One list, three readers

`ipc.rs` lists the backend commands, generates their HTTP dispatcher and
exports the names checked by `ipc.contract.test.ts`. Both desktop and browser
call that surface. Native commands are a separate, small list in `app.rs` for
operations on the client machine. No Tauri wrapper holds `AppState`.

The contract suite compares frontend calls to both lists and prevents runtime
construction from returning to desktop startup.

## The operator contract and Slack

The operator is the person the agents answer to. An ask is a question or
permission waiting for that person. Adapters in this host use the Rust
contract in `src-tauri/src/operator.rs`. The state read returns
`operatorApi: 1`, groups, agents and their status, open asks, unseen results,
and a feed cursor. The saved wire shapes are checked by Rust and TypeScript.
[Operator API fixture](../src/lib/mirrors/operator.json)

The four commands take a key supplied by the caller. `say` takes an agent,
text, and an opaque conversation ID and returns the message and run IDs.
`answer` takes an ask ID, the `updatedAt` the operator saw, and a choice
index or text. An ask that has been answered, expired, or changed has its
own result. A decision's answer can name the conversation for subsequent
work. `stop` names a run and `seen` names the results the operator has read.
A command's effect does not depend on returning a response to a button.

Read the numbered feed after the last applied sequence. Each entry carries a
stable ID. A reply contains the complete text and the agent's identity. Ask
entries open, update or close an ask. Notification entries carry facts from
the outbox or urgent news in a specific conversation. The message, ask,
and notification entries commit with the records they describe. The host
keeps seven days of feed entries. An expired cursor requires another state
read and the new cursor. Consumers may ignore kinds they do not recognize.

### Connect a Slack app

Open **Settings → Interfaces** and follow the Slack setup steps. Slack is off
until you connect your own app. The default manifest uses Slack's Agent
messaging experience. **Try the other manifest** offers a version with the
plain Messages tab. A workspace can require an administrator to approve the
installation. [Slack's messaging experience](https://docs.slack.dev/changelog/2026/06/30/agent-messages-tab/)

The host uses Slack Socket Mode, so a Mac or a managed host can connect over
outbound HTTPS and WebSocket connections. Pair by sending the six-digit code
in a direct message to the Slack app. The code expires in ten minutes and
works once. Guaca saves the paired workspace, member and direct message
alongside the two tokens in the host settings file, where it keeps the model
key. Disconnect removes the tokens and closes the connection. Slack stores
the answers agents send there.

Start a message with an agent's name and a colon or choose an agent using the
buttons. Continue in the same Slack thread. Questions can also take a typed
reply in their thread. Permission questions have Allow and Deny buttons.
Slack receives requested replies there and uses the same outbox decision as
Guaca for other notifications. Finished work away from Guaca is gathered for
ten minutes. The adapter checks recent messages after reconnecting and keeps a
record of messages it sent. [What interrupts the operator](ATTENTION.md#what-interrupts-the-operator)

## Opening a workspace is one act

`boot.rs` opens the database, runs all migrations, expires stale approvals,
loads settings and starts the runtime, scheduler, sign-in sweep, compost and
viewers. Once the HTTP listener can answer, the host loads the recall model
and starts indexing cards in the background. Recall uses word search while the
model loads. Only the backend invokes this startup. Opening, closing or
switching desktop windows does not start another copy of these loops. Work in
flight is put down when the backend stops and picked up when it starts; what
could not be put down is reported interrupted and never replayed.

## Resources belong to the backend

A hosted workspace resolves model addresses on the backend. `localhost` means
the backend; for a model on a Docker
host, use `host.docker.internal` (the compose file supplies the Linux mapping).
A model running on a sleeping laptop will still stop answering, even when
Guaca itself runs on a VPS.

A connector run as a program (`stdio:`) runs on the backend too, inside the
container on a Docker host: its command is typed as it would be in a terminal
there. The image has `node`, so `npx` servers run as they are; a `uvx` server
needs `uv` installed in it first.

The backend may run the official Claude CLI under its own user, for turns paid
for by a Claude plan. Guaca does not import the laptop's credentials. Sign the
program in from **Settings → Provider** or the first run, in any browser that
reaches the host, or the Mac app connected to it: the host starts the program's
own sign-in, the page links to Claude's sign-in page, and the code Claude shows
there is pasted back into the page and handed to that same program, which keeps
the credential in the host's home directory. Nothing of it passes through
guaca.bot. **Programs inside the container** below has the same sign-in from a
terminal. This applies to an operator-controlled
workspace; offering consumer subscription routing as a managed service is a
separate product and policy question.

A push to the operator's phone is sent by the backend as well (Settings →
Notifications, and *Reaching the operator with every window closed* in
docs/ATTENTION.md), so the box is what has to reach the address: an ntfy server
on the same private network works as well as ntfy.sh. Set the link to the
address the browser opens the box at, and tapping a push opens Guaca there;
leave it empty when the phone cannot reach the box. With no browser open on a
box nobody is at a window, so everything that would notify the operator is
pushed until a window has focus again.

This client-local capability remains unavailable:

- **A path on the operator's disk.** Attachments named by path, and a saved
  copy landing in the downloads folder. On a server both become the browser's
  own upload and download; the capability is gone and the ability to hand a
  document over is not.

Each refusal names an alternative, because a refusal that only says no
gets reworded and retried by a model and reported as a bug by a person:
`every_refusal_says_what_to_do_instead` in `deployment.rs` fails the build on
one that does not.

`Capabilities` is read by the command boundary and by the frontend. Local
model endpoints are available on every host, interpreted on the backend. File
paths and credentials on the client do not transfer to the server.
`claude_program` reports whether the backend has the `claude` program
installed, for the provider row.

## A browser is admitted by a token, and the token arrives by fragment

A hosted workspace holds inference keys, plugin refresh tokens and every
transcript a group has written, and it runs commands on the box: a connector
run as a program, and the `claude` program for a turn on a Claude plan. So
there is no anonymous mode and no read-only mode, and the token
is a password to the backend's user: a caller is the operator or it is
nobody. One bearer token per
workspace, compared in constant time on every route but `/health`, generated
on the first run and written beside the settings with mode 0600 so a first run
needs nothing prepared.

The token is not in `config.json`. That file is rewritten wholesale whenever
the operator presses Save, and a credential in it would be one a settings
change could drop. The same argument `subscription.rs` makes.

How a browser gets it is the seam most operators never see. The daemon prints
an invitation on every start, `http://addr:port/#token=…`, and `TokenEntry`
takes the token out of the fragment before the first render decides anything,
exchanges it for a session cookie, and puts the address back without it. A
fragment because it is the one part of a URL a browser never sends: not to the
daemon, not to a proxy in front of it, and not to whatever logs either keeps.

The exchange is a request to `/v1/auth/session`, and the daemon answers with
`Set-Cookie: guaca_session_v2_<port>=…; HttpOnly; SameSite=Strict; Max-Age=…;
Secure` when the origin is https, which is to say when `X-Forwarded-Proto` or
the page's `Origin` says so. The name carries the daemon's port because a
cookie is not scoped by one: a daemon and a container beside it on the same
machine keep two sessions instead of replacing each other. The browser client
never keeps the token in script-readable storage again: a script on the
daemon's origin cannot read the cookie, and a token an older build left in
localStorage is exchanged once and deleted so nobody already signed in gets
locked out.

Each cookie contains a random session ID and a signed issue time and expiry.
Sessions expire after 30 days, and rotating the workspace token invalidates
them all. Signing out revokes only that session in the host data directory;
other sessions remain active. Older hosts cannot read the new session
cookies, so a rollback requires signing in again.

That session cookie is the only cookie that admits a browser. Builds before
sessions admitted a browser by a cookie that carried the token itself, and
hosts before 0.4.0 still accepted it and upgraded it to a shared session
cookie, `guaca_session_legacy_<port>`. A host from 0.4.0 reads neither. A
browser that holds only one of them is answered exactly as a browser with no
cookie: it sees the token screen, so a browser last admitted before sessions
has to enter the token once more, or open the invitation again. No answer
sets either cookie, except that signing out still expires both, so a browser
that kept the one carrying the token loses it. On start, a host deletes the
`legacy-sessions.json` an older host kept beside its revocations, because
nothing reads the session it named.

The socket authenticates by the same cookie. A WebSocket handshake is not
subject to CORS, so it is held to the same proof as a state-changing request.
The app's own origins are the only exception to that proof, and none to the
credential: a desktop window showing a box connects from `tauri://localhost`
with the token in the query string, and an upgrade from one of those origins is
never admitted by the cookie. It must not be: ports do not count toward a site,
so a page served on the dev port — 1420, which Tauri and Vite share with
anything else on the machine that wants it — is handed this host's cookie, and
would otherwise be handed the live stream with it. The Authorization header
keeps working for non-browser clients: the desktop app pointed at a box,
scripts, and tests.

A state-changing request authenticated by cookie alone must prove it came from
here, or the daemon answers `403`. `Sec-Fetch-Site` is read first, because a
page cannot set it and it is the answer that survives a proxy rewriting `Host`:
`same-origin` is this app's own client, and `none` is a navigation the operator
started. A browser too old to send it falls back to the `Origin` header, whose
authority has to match the request's `Host` or `X-Forwarded-Host`. That is why
a proxy in front of a box should pass the browser's `Host` through, or set
`X-Forwarded-Host`: otherwise an older browser cannot prove where it came from.
An omitted port means the default port for the Origin's scheme, not any port.
A request carrying an Authorization header or a query token is not subject to
that check, because the token itself is the proof. Signing out is a request to
`/v1/auth/logout`, which revokes the session and clears the cookie and is held to
the same proof so a page elsewhere cannot sign the operator out.

A reload has no script-readable credential to look at, so the screen asks the
daemon before it draws anything: the form is what a refusal draws, never a
first guess at one. The form is for the other cases: a token rotated on the
box, a browser whose storage was cleared, an address typed by hand. It checks
a pasted token with `capabilities()`, the cheapest call there is and the one
the app reads first anyway, so a wrong token is refused on that screen rather
than forty times by the reads the app would make. A token the box stops
accepting mid-session is one event on the window, raised by the transport the
moment any call comes back `unauthorized`; `TokenEntry` unmounts the app and
asks again, because every read the app would make is the same refusal.

On a desktop `TokenEntry` renders its children and nothing else. The window
keeps the token for the host it was pointed at, and the runtime underneath
reads with it.

## One bundle, and the host is read at runtime

The daemon serves the same frontend bundle that Tauri embeds. `HostSetup`
runs before the workspace mounts. On a first launch it is also where the first
task is written: once On this Mac is chosen, the onboarding steps run while the
host is set up, and the workspace mounts when it answers (*A first task comes
before a first group* in `docs/WORKSPACE.md`). A saved local connection starts the managed
Docker container and retrieves its token automatically; a saved remote
connection is probed before the UI opens. The saved host is named while it is
being checked, and another host can be chosen immediately. Setup gives the
whole probe 15 seconds even if a fetch does not settle when aborted; failure
opens the chooser and offers a retry without discarding the saved credentials.
Opening the chooser prevents a late answer from switching the window underneath
the operator.

`Settings → Host` exposes the same On this Mac / Remote host choices.
Changing hosts probes the new connection, saves it and reloads the UI. Groups
stay on their own host; switching is not migration. Remote addresses require
HTTPS, except loopback connections. Credentials are never sent to a nonlocal
plain HTTP address entered through this form.

## A browser hands a document over as bytes

Tauri hands the desktop window the path of a dropped file, and the native
side reads it and posts the bytes to the host's `POST /v1/upload?name=…`: a
document never enters the renderer. A browser is the renderer, and it has
bytes rather than a path, so it posts them to the same route, one file per
request, into the same store by the same digest. `stageUploads` and the
native forward both collect refusals one line per file in the store's own
words, so the composer sees one answer shape from either door. The drop is
DOM events in a browser and Tauri's in a window, decided by `desktop` and
never by `hosted`, which is true for both; `onFileDrop` hides which. Both
also get an attach button, because a drop is not the only way a person has
a file.

The body limit on the route is four times the store's, on purpose. Under it a
file the store refuses is refused with the store's sentence, which names the
file, its size and the limit; over it is the framework's bare 413, which
nobody reaches by dropping the wrong thing.

The desktop app pointed at a box is the third case. The drop is still a path
on this disk, and the box has never seen this disk, so `forward_files` reads
the path in this process and posts the bytes to the box's route. Same answer
shape, same sentences.

## A sign-in comes back through the origin the browser used

Account sign-in and OAuth-enabled MCP plugins use authorization code with
PKCE. The original embedded runtime bound a loopback port before naming the
redirect. The server runtime uses `/v1/oauth/callback` on the origin through
which the operator reaches the workspace. Plan sign-ins never redirect to this
route: ChatGPT's is a device code the host polls for, and Claude's is a code the
person pastes back.

`Landing` is the seam. `Loopback` binds the port; `Served` files the flow
under its `state` in a map the daemon holds, and names the route on the
origin. Everything after the landing (PKCE, the state, the issuer check, the
exchange) is one path, because `read_answer` is one function and both
waiters call it. The route hands what arrives to the flow waiting on that
state and waits for the flow to say which page to show, so a browser is told
"Connected" by the code that checked the state and the issuer, never by a
route that could only guess. A callback nobody is waiting for is a stale tab
or a guess, and gets a 404.

The origin is the one thing the daemon cannot know at boot: a box is behind
a tunnel whose name is the operator's. `Reach` remembers the origin of the
last call that arrived, read off `X-Forwarded-*` first and `Host` second,
because a proxy terminates TLS and the browser saw the proxy's name.
`GUACA_ORIGIN` overrides it for a box that is called by more than one name.
A sign-in started before either is known is refused with the sentence that
says which to do.

The browser is asked to open the page. `open_url` on a server used to refuse,
which was honest and useless; now it emits `OpenUrl` on the event socket, the
page opens a tab, and draws the same URL as a link in a banner, because a
window opened from an event rather than a click is one a browser may refuse
and a sign-in that opened nothing looks exactly like one that hung. The banner
goes when the flow behind it ends, either way.

Plugin sign-in registers its callback dynamically, subject to the vendor's
redirect rules. HTTPS reverse proxies provide an HTTPS callback; an SSH port
forward provides the local HTTP callback described below.

Account sign-in from a loopback callback uses the fixed `guaca-desktop`
client at guaca.bot, as it always has. A host whose callback is anywhere else
signs in as `guaca-remote`, whose only registered callback is guaca.bot's own
`/remote` page. That page names the host's address, and only when the person
presses Connect does it send the browser on to `/v1/oauth/callback` with the
code, which is worthless without the verifier the host kept. No host address
is ever registered with guaca.bot. [The account](ACCOUNT.md#a-host-on-another-computer)
has the reasoning; `tests/account.rs` checks the host half against a scripted
service, and guaca-bot's `scripts/remote-signin.mjs` runs the whole flow
against a real `guacad` and the Worker in wrangler's local mode.

## The desktop app can show a box, and the menu bar follows

The desktop shows exactly one host at a time. Its menu bar icon reads the
presence fed by the connected frontend, and the panel under the icon is a
second client of the same host, told which one by the tray once the window has
reported it. It has no local runtime to fall back to. Closing the window hides
it; quitting the app ends the client and leaves the host running.

The webview policy admits HTTPS/WSS and loopback HTTP/WS for Docker. Scripts
remain restricted to the bundled application. Host setup and Docker errors
appear before any workspace-dependent screen mounts.

## Two loopback origins reach a browser through the daemon

The host serves two things from loopback ports inside its own process: a page
an agent wrote (`artifact.rs`, an origin so the page's script may run under a
policy of its own) and a computer's live screen (`proxy.rs`, a relay that
attaches the sandbox token the webview must never hold). A client's
`127.0.0.1` is never the host's, whether the host is a box or a container on
the same Mac, and both drew a blank rectangle that passed every test. Each is
also a route on the daemon, in front of the same loopback server.

A page is the simpler one. `/v1/artifact/{id}` answers from `page_for`,
which the loopback server answers from too, with every header
`artifact.rs` argues for. The token is in the query, the trade the file
route makes, because a frame cannot carry a header. `frame-ancestors 'self'`
now names the daemon's origin, which is what frames it, and the frame's
`sandbox` keeps the page's origin opaque exactly as before.

The screen is a relay one hop out from the relay. `/v1/screen/{ticket}/
{sandbox}/{port}/…` rewrites the head and copies everything after it, the
shape `proxy.rs` has; an upgrade is taken over from hyper once the handshake
is answered and spliced with the viewer's socket, which is how noVNC's RFB
transport gets through, and an ordinary request is read to the end and
answered whole. The credential is a path segment rather than a query,
because noVNC resolves its own scripts and its socket relative to the page
it was served from and a query string does not survive that. It is a ticket
for that one sandbox, `sha256(token ":" sandbox)`, checkable without being
stored and worth nothing but the right to watch that screen through this
daemon; `referer` and `cookie` are dropped on the way in so it never reaches
the machine on the far side. `AppState::screened` rewrites a computer's
address to the route, which it does on every host because every host has a
workspace token, and the page resolves the relative address against the
origin it reached.

## One image, and the build it says it is

`Dockerfile` builds the daemon without Tauri and the page with the same
`pnpm build` CI runs, and puts both in a `debian:bookworm-slim` with TLS roots
and `curl` for the health check, running as an unprivileged user with
`/var/lib/guaca` as the one volume. `docker-compose.yml` publishes it to
`127.0.0.1` only, and `deploy/guacad.service` is the same daemon under systemd
for a box without a container runtime, with `DynamicUser` and one
`StateDirectory`. The desktop app is not in the image and cannot be, for the
reason `docs/ARCHITECTURE.md` gives under *Why there is no Docker image for the
app*; the daemon is a service, and this is its container.

The image binds every interface *inside the container*, because that is the
only way a published port reaches it, and the container's network namespace
is the boundary the loopback default draws on bare metal. The invitation the
daemon prints knows this: an unspecified bind is printed as `localhost`,
which is right for the operator who published the port to their own machine,
and the line beside it says to substitute a tunnel's address for a box.

The build context has no `.git` in it, on purpose, so the commit is an
argument. `GUACA_COMMIT` reaches `vite.config.ts` for the page's About and
`option_env!` in `server/mod.rs` for `/health`, and `scripts/image.sh` asserts
the container reports the build it was asked for. That string is the
answer to the first question about any bug that reproduces on one machine
and not another: a box and a laptop that disagree about it are running
different code. The desktop reads its commit from the repository it was built
in, so the two hosts answer the same question the same way.

`scripts/image.sh` is the gate. It builds the image, starts it on a random
port, waits for `/health`, and checks the four things a box fails silently:
the build string, a 401 without the token, the server's capabilities with it,
and the page at `/`. Then it stops the container and checks that it stopped.
It needs Docker and nothing else, spends nothing, and is not in `ci.sh`
because `ci.sh` runs inside a container that has no daemon to hand.

```sh
./scripts/image.sh              # build, run, check, remove
KEEP=1 ./scripts/image.sh       # and leave it on http://127.0.0.1:8787
```

### Running the image, the compose file and the service

Built and run by hand, the commit is the one argument the image needs:

```sh
docker build --build-arg GUACA_COMMIT=$(git rev-parse --short=7 HEAD) -t guacad .
docker run --rm -p 127.0.0.1:8787:8787 -v guaca:/var/lib/guaca guacad
```

`docker-compose.yml` is the same daemon, and the same file serves this machine
and a box:

```sh
GUACA_COMMIT=$(git rev-parse --short=7 HEAD) docker compose up -d
docker compose logs guacad | grep 'open this'
```

It publishes the port to `127.0.0.1` only. A box is reached through a tunnel,
and a default that exposed every interface would be one firewall away from a
public workspace holding somebody's keys and transcripts. The variables it
forwards from the environment it is started in:

- `GUACA_TOKEN`: the workspace token. Left out, the daemon generates one on its
  first run and prints it.
- `TZ`: the zone that routines, the 9:00 and 16:00 reminders and an agent's
  date keep, by its IANA name (`America/New_York`). Left out, the host keeps
  UTC.
- `ANTHROPIC_API_KEY`: read by the `claude` program, separately from the model
  key in Settings. Set, it bills the API instead of the plan `claude` is
  signed in to.
- `OPENAI_API_KEY`, `OPENROUTER_API_KEY`: the key for that endpoint when
  Settings stores none for it. A key saved in Settings wins; a blank or
  whitespace-only value counts as unset. Settings shows the key as configured
  by the host environment and never shows its value.

A host whose settings were never changed starts paying with one of these at
once: OpenRouter if its key is set, which is already the default endpoint, else
the `claude` program with `ANTHROPIC_API_KEY`, else OpenAI. The first run then
skips the provider step.

`host.docker.internal` reaches the machine the container runs on. Docker
Desktop supplies that name, and the compose file maps it to `host-gateway` so
Linux has it too.

`deploy/guacad.service` runs the daemon under systemd on a box without a
container runtime:

```sh
install -m 755 guacad /usr/local/bin/guacad
mkdir -p /usr/share/guaca && cp -r dist /usr/share/guaca/web
install -m 644 deploy/guacad.service /etc/systemd/system/
systemctl enable --now guacad
journalctl -u guacad | grep 'open this'
```

The bind stays on loopback, the daemon's own default, because a box is reached
through a tunnel on the same machine. Anything else the operator sets
(`GUACA_BIND`, `GUACA_TOKEN`, `GUAC_LOG`) goes in `/etc/guaca/guacad.env`,
one `NAME=value` per line.

## What is not built

Said here rather than discovered. A hosted workspace today is the whole
runtime, every command, the transcript, the desk, the flow board, the
schedule, the compost and the plugins that were signed in before the move.
What it does not have yet:

- **Managed compute spaces.** Provisioning, billing, ownership, automatic
  connection discovery, and account-to-workspace authorization are next-phase
  work. Registering individual VPS or Tailnet callbacks is not the planned
  managed onboarding flow. Google provider callbacks stay at guaca.bot;
  changing a compute host must not require changing those registrations.

## Connecting a desktop to a VPS over SSH

A VPS can be tested without a domain or a public HTTP port. Install Docker,
Compose and Buildx on the server, check out the desired Guaca revision, and
run `GUACA_COMMIT=$(git rev-parse --short=7 HEAD) docker compose up -d --build --wait`.
The supplied Compose file publishes only `127.0.0.1:8787`. Docker restarts the
service after a host reboot; the named volume holds the workspace. Keep the
same Compose project name when updating so it reuses that volume.

On the Mac, open a tunnel, substituting the SSH key and host:

```sh
ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 \
  -o ServerAliveCountMax=3 -o IdentitiesOnly=yes -i ~/.ssh/your_key \
  -L 127.0.0.1:18787:127.0.0.1:8787 root@your-host
```

In **Settings → Host → Remote host**, enter `http://127.0.0.1:18787`.
Retrieve the access key on the server with
`docker compose exec -T guacad cat /var/lib/guaca/config/token`, then paste it
into the app's Access key field. Treat that value as a password. HTTP here
crosses only loopback interfaces; SSH encrypts the network connection. The
backend runs on the VPS even though the client uses a loopback address.

Closing the tunnel disconnects the interface and prevents browser callbacks
from arriving. It does not stop the VPS, its schedules or its conversations. Reopen
the tunnel at the same local port and the app reconnects. This is an operator
setup for testing or private access; the desktop does not manage SSH tunnels.
A normal HTTPS deployment uses a TLS reverse proxy on the server and the
host's HTTPS address in the app. Register its exact account callback before
using the optional Guaca-account sign-in. WebSocket proxying must remain
enabled, and proxy logs must omit query strings because the event socket
carries an access token there.

Provider CLI sign-ins belong to the backend user on this server, independently
of sign-ins on the Mac. See **Programs inside the container** below.

## Browser isolation and desktop access

The daemon admits cross-origin requests from the packaged Tauri origins and
local development origins on port 1420. The workspace token is still required;
opaque origins and unrelated sites receive no CORS access to workspace APIs.

Screen documents carry `sandbox allow-scripts` in their response policy as
well as on the hosted iframe. This keeps sandbox-served code away from the
workspace's DOM and storage even when its URL is opened directly. Screen
assets allow CORS so noVNC's JavaScript modules load from that opaque origin.
The screen ticket authorizes those assets and its socket, never workspace APIs.
The deliberate difference is that viewer settings cannot persist in browser
storage. The remote computer's files, sign-ins and clipboard remain its own.

HTML attachments download when opened directly and remain readable as text in
the transcript. File responses prohibit script, disable MIME sniffing and carry
no referrer. Browser downloads request attachment disposition on the server.
The native client fetches attachments with header authentication and writes them
to the operator's Downloads folder, then shows the saved path. This decision
uses the client type, not the backend's `localFiles` capability: a container has
no operator Downloads folder, but its desktop client does. Native downloads
never navigate the webview. They verify the content digest and size limit before
writing, and reserve a new filename without overwriting existing files.

An artifact URL carries a ticket for that document, not the workspace token:
script can read its own URL even with an opaque origin. Artifact policies admit
the desktop origins as ancestors, while retaining their opaque sandbox.

## Reconnecting is a snapshot followed by events

Each socket begins with the current activity and unfinished reply text.
Capturing that snapshot and subscribing to subsequent events share a
lock with emission, so a delta cannot be omitted or applied twice. A slow
client whose feed overflows reconnects for another snapshot. Heartbeats retire
connections that disappeared without a close frame.

A page redials with a doubling backoff to fifteen seconds, and each wait is
half the backoff plus a random share of the rest: every window on a host loses
its socket at the same moment when the host restarts, and without the random
half they redial in step. The browser's `online` event redials at once, because
a laptop waking is when the host is most likely to answer. A page still closes
on the `streamLagged` event older hosts send, so a newer page resynchronizes
against one.

Every call names its page (`client.id`), and the host keeps it for the length
of that call. A sign-in the host cannot open itself becomes an `openUrl` event
addressed to that page, so the window that asked opens the consent page and
the others do not. An event from an older host names no page, and every window
opens it as before.

On every connection, including the first, the page refreshes the roster,
settings, decisions, usage and selected transcript. It keeps the window and
composer mounted. A transcript refresh merges messages arriving during the
read. A new snapshot removes obsolete streams and restores Stop for live runs.
Thinking and past live tool chips are not replayed; completed tool records
remain in the transcript. Live reply snapshots hold at most 512 KiB per turn;
the completed message remains authoritative for larger replies.

## A stopping host puts its work down, and the next one picks it up

Closing or disconnecting a client never stops the daemon's actors or
schedules. Stopping the daemon does, and an update stops it every time:
on a box that follows `main`, several times a day.

So the daemon drains before it exits. On the stop signal it starts nothing
more (no turn, no routine firing) and keeps serving while every
turn in flight reaches its next boundary, the same boundaries the operator's
stop uses. A model call in the air is dropped rather than waited out, because
it has no effect outside the process. A tool call already running is let
finish. Each turn then writes down what it did in its own channel and puts its
messages down with that record (`put_down`). A
message that arrives meanwhile is put down as it arrives. `Runtime::drain`,
bounded by `DRAIN_WINDOW` in `server/mod.rs`, inside the thirty seconds every
way the daemon is run allows before a kill.

The next host picks all of it up before its scheduler starts. Each message is
delivered again on its own conversation, against the budget that conversation
had already spent. A turn that had made calls is told each one and how it came
out, because its history cannot tell it: a message projects to its text, and a
call is a part the projection skips (`prompt::resumed`).

What a drain cannot vouch for is reported exactly as a restart always was,
unless no turn had started on it. Every accepted conversation records its first
delivery in `pending_runs`, in the same SQLite transaction as the message, and
the turn that first takes any of it up marks it started (`started_at`) before
the model reads it. Settlement removes that entry; an operator stop also removes
it without releasing the in-memory bookings. A conversation is picked up if all
of it was put down (`put_down_runs`), or if it was never started: a message that
was written and never read, whether it waited behind a busy turn, was held by a
paused agent or was an answer from For you, is delivered again as though it had
just arrived, after as many restarts in a row as it takes. Anything else the
next host finds, whether a crash in the middle of a turn or a turn still inside
a tool call when the window closed, becomes a durable interruption notice on the
conversation's first message, once, before actors start, with **Try again**.

This is a deliberate recovery policy: an external action can succeed just
before the process dies, so nothing interrupted in the middle of an action is
ever repeated automatically. It is why the drain waits for a boundary instead
of checkpointing anything. Pending approvals expire because their waiting
turns no longer exist; a turn put down while it waited asks again when it is
picked up. A conversation the operator stopped is never picked up: `put_down`
reads the stops under the same lock its commit is written under, so a stop that
lands while a turn is being put down, or a stop of a message that turn had taken
in, keeps that conversation off the next host. A message the turn had acted on
is put down inside the turn's own row, never as a row of its own, so the next
host gives it back to that same turn together with the record of what was done
for it. When the turn's own conversation is the one stopped, before or after
the restart, the message is reported interrupted at once, with Try again. A turn whose start mark cannot be written is put down
rather than run, so its message stays owed and the next host delivers it; the
conversation says so at once, and that notice does not count as the turn having
started, so a crash before the next host delivers it still delivers it.
Completed messages, attachments, memories and working notes remain on the volume. Back up the volume before deploying; SQLite migrations are
forward-only.

The database runs in WAL mode with `synchronous = NORMAL` (`Store::open`), so a
crash of the host process loses nothing it committed, but an event the host
acknowledged in the last moments before a power loss or an operating system
crash can be rolled back.

A workspace also holds a process lock for its runtime's lifetime. A second
host pointed at the same data folder refuses to start, rather than running
a second scheduler or treating the first process's work as interrupted.


## Programs inside the container

The image includes a pinned release of the `claude` program, which a turn paid
for by a Claude plan runs, plus Node 22 and Python 3 for connectors run as
programs on the host. `docker-compose.yml` explicitly forwards the optional
`ANTHROPIC_API_KEY` environment variable, which that program reads; the
inference key entered in Guaca Settings is separate and is never silently
reused by it.

Settings and the first run sign the program in from any browser, as above. From
a terminal on a personally operated backend, sign in as the container's `guaca`
user (the default), after starting it:

```sh
docker compose exec guacad claude auth login
docker compose exec guacad claude auth status
```

Claude's CLI can print a login URL and accept the code when its callback cannot
reach the container. These operations belong to the official program. Its home
is `/var/lib/guaca`, on the persistent volume; never sign in as root and expect
the daemon user to find that session. The provider row in Settings reports
whether the program is installed.

Claude's noninteractive CLI prioritizes `ANTHROPIC_API_KEY` over subscription
OAuth. Leave that variable unset when intending to use a CLI-owned subscription;
otherwise turns can incur API charges. `claude setup-token` also supports the
CLI's `CLAUDE_CODE_OAUTH_TOKEN` environment variable for personally operated
headless scripts; it is not a Guaca OAuth client or a token field in Settings.
The compose file does not import a laptop's OAuth credentials automatically.
See [Claude authentication](https://code.claude.com/docs/en/authentication) and
[Claude's usage terms](https://code.claude.com/docs/en/legal-and-compliance).
A managed service must use a permitted API/provider authentication arrangement;
CLI availability alone is not authorization to route users' consumer plans.

A container does not inherit the host's installed dependencies, login sessions,
or unmounted files. Do not mount the Docker socket. A connector run as a
program that needs another toolchain (for example Rust, Go or Java) needs an
image derived from `guacad` with the versions it needs installed. Keep those
versions in the derived Dockerfile so the environment can be rebuilt.

The compose service runs with an init process to reap child processes and uses
a named volume for settings, credentials, SQLite, attachments and memories. A
container on your laptop still sleeps with that laptop. Use this same image on
an always-on host to keep agents working while it is shut.

## A host keeps the operator's time zone

A routine set for 9:00 every weekday, the decision reminders at 9:00 and 16:00
and the date an agent is told are all on the host's local clock, not the
clock of whichever window is open. A container has no zone of its own: the
image keeps UTC, so a host that is not told otherwise fires "9:00" at 4:00 in
New York, judges a Friday evening routine by Saturday's date, and moves every
daily routine by an hour at each daylight saving change.

The host is told by `TZ`, an IANA zone name such as `America/New_York`.

- **On this Mac.** The desktop gives the container this Mac's zone when it
  makes it. A host made before it did, or a Mac that has moved zones since,
  keeps the old one until the container is made again: Settings > Host names
  the Host's zone, says when it differs from this Mac's, and offers
  **Restart Host**, which replaces the container by the same backup and
  checks as an update.
- **Compose.** `docker-compose.yml` passes `TZ` through and defaults it to
  UTC. Set it in the shell or in `.env` beside the file
  (`TZ=America/New_York`), then recreate the service.
- **systemd.** `guacad` takes the machine's zone, or `Environment=TZ=...`
  in the unit.
- **A box the installer made.** Put `TZ=America/New_York` in
  `/etc/guaca/guaca.env` and run the installer again. Like every setting
  there, the host takes it the next time it is made.

`guacad` logs the zone and its current offset once at boot, as
`keeping local time`. Changing the zone does not move what is already
scheduled: a routine keeps the instant it is next due, and holds its wall
time in the new zone from then on.

## Verifying the host boundary

Run `./scripts/ci.sh` for desktop and daemon lint, builds and offline suites.
`./scripts/image.sh` builds a container, checks the programs it bundles, then
verifies settings and the token survive a restart on its temporary volume. The script removes its container and volume afterward.
Rust 1.99 or newer is required; `rust-toolchain.toml` pins that version for a laptop and both containers build with it.

For a real browser check, build the frontend and daemon, then run:

```sh
pnpm build
cargo build --manifest-path src-tauri/Cargo.toml --no-default-features --features server --bin guacad
GUACAD=src-tauri/target/debug/guacad CHROME_BIN=/path/to/chrome node scripts/hosting-browser.mjs
```

The browser check uses a fresh Chrome profile, a temporary workspace and an
offline streaming model. It verifies partial-reply recovery, completion with
no client, artifact isolation and answer delivery, and crash recovery without
automatic replay. No account or provider credential is used. `./scripts/ci.sh e2e`
runs it on every pull request with the Chromium the scenarios use. Chrome's macOS
installation is the default when `CHROME_BIN` is absent. Live provider sign-ins
and a real E2B desktop remain separate integration checks requiring accounts.

## Moving an existing workspace

Use **Import / export** in a group’s settings to export that group. Import is
also available under **Settings → Host**. The desktop can list and export
groups left by the previous native version without starting those agents or
migrating the old database. Quit the old app before exporting so memory files
stop changing while the snapshot is taken.

The versioned `.guaca.json` format includes the group’s nonsecret model and
limit settings, agents, instructions, memory, transcripts, attachments, working
notes, usage history, calendar entries, routines and firing history. Database
reads use one transaction. Files are checked by their SHA-256 content address.
The current limits are 64 MB per archive and 32 MB of attachment bytes.

Imports create a new group and new IDs. Routines arrive paused. Pending
approvals, remote computers, browser sessions, API keys and stored sign-in
credentials are not copied. Service names remain in a reconnection checklist
under the imported group’s Import / export pane. Connect plugins and configure
providers before resuming work. Never resume the
same schedule in both copies unless duplicate execution is intended.

Exports contain conversation content and memories, which may themselves hold
private information. Native exports are saved to Downloads with mode 0600.
The archive is not encrypted. Import validates its format, field allowlists,
identifiers and group boundaries before inserting. A failed import rolls back
the database and removes new memories; already installed content-addressed
attachment bytes may remain unreferenced. No import executes code or contacts
a service. Raw volume backup remains the operator’s disaster-recovery option,
not the migration flow in the app.

## Installing after the hosting changes

`./scripts/install.sh` builds and installs the native macOS application. It
fast-forwards the current branch when possible; `--no-pull` uses the checkout
as it stands. It preserves the original workspace. When Docker is ready, it
embeds the host image for that commit in the app: the main channel's digest
when the commit is published, which any Docker can download, or else a local
build tagged `guacad:<commit>`, which only exists on the Mac that built it. The
built-in browser is embedded the same way: the digest in `GUACA_BROWSER_IMAGE`
when one is exported, or else a local build of `deploy/browser` tagged
`guaca-browser:<commit>`. It does not start a backend during installation. Without Docker, installation
still produces a client for remote hosts.

On first launch choose **On this Mac** or **Remote host**. Local setup detects
Docker and, while Docker cannot be used, offers installation, an action that
opens or starts the engine, and retry. While that setup screen is showing
and Docker cannot be used, it also reads Docker's status by itself every three
seconds, one read at a time, so starting Docker Desktop is enough: on a first
launch the setup moves on as soon as Docker answers, unless Docker turns out to
hold an earlier host, which is left to the person to choose. The reads stop
when the screen is left or another host is chosen, and a window already
connected to a host never polls. Once On this Mac starts, the first task
and the provider are chosen while the image downloads and the host starts;
`local_host_progress` reports which of the three the setup is in, from memory
and without asking Docker, so the line above the steps can be polled every
second. Guaca creates
an unprivileged container, binds a free loopback port, generates an access key
and connects without exposing the key. The named volume survives app and
container restarts. Existing containers are reused rather than silently
replaced while work is running. Preview bundle IDs use separate containers
and volumes. A remote Docker context is refused for On this Mac.

A Mac can run more than one Docker engine (Docker Desktop, Colima, OrbStack,
Rancher Desktop), and the `docker` command talks to whichever one its current
context names. Other programs change that context: starting Docker Desktop
switches it to `desktop-linux`. So the app records which engine its host is in
(the context's name, its socket, and the engine's ID) in `host-engine.json`
in its data directory, and addresses that socket on every Docker command from
then on. A host set up before the record existed is looked for once across the
local contexts, and recorded where it is found; found in two engines, the
person chooses. While the recorded engine is down, opening the app says which
engine it is waiting for, offers to start or open that engine, and reconnects
by itself when it answers, starting the host container if it is stopped.
Reconnecting never pulls an image or creates a container or volume. A volume
without its container is not a host, and a host Guaca cannot find is reported
as missing, with a new host offered only as an explicit choice.

When the recorded engine is gone for good, a person is not left with a remote
host as the only way out. Under Choose another host, and once the wait gives up,
the screen offers a new host in another Docker engine that is running. It is
never offered while the wait is still going. It names the engine the current
host is recorded in, says its agents and conversations are not moved and that
it and its data are left untouched, says so when the other engine already holds
Guaca data of the same name, and needs a ticked confirmation before it does
anything. The confirmation is a screen of its own, and Cancel returns to the
screen it was opened from. Setting it up never addresses the old engine. Afterwards the record
points at the new engine and keeps the old one as `previous`; once that engine
answers with the host still in it, Host settings offer to go back to it, which
moves nothing and deletes nothing.

Setup looks for the pinned host image on this Mac first, then for the same
build under another name (a local `guacad:<commit>` alias matched by its
revision label), and downloads only a name that carries a registry. A refused
download offers a rebuild to an app built from a checkout, and the downloads
page to a release.

For downloadable releases, `GUACA_BACKEND_IMAGE` must name the published image
for that build, ideally by digest. The fallback is the versioned GHCR image;
that image must be published and publicly pullable before releasing the app.
`pnpm app` overrides it for source development: `scripts/app.sh` builds this
checkout's image, compiles its name in, and runs the app under its own bundle
identifier from `src-tauri/tauri.dev.conf.json`, so its On this Mac is a
different container and volume from an installed app's. App and backend
publishing are separate from merging this branch.

## Upgrading databases from the hosting branch

Main used migrations 45–47 for browser consent, the calendar and the author
message index. Earlier hosting builds used 45 for repository remotes and 46
for the interrupted-run journal. The combined build retains main's history and
assigns the hosting additions to 48 and 49. It recognizes the old hosting
schema, fills the missing main additions under the migration write lock, and
preserves existing URLs and pending runs while advancing their new slots.
Tests cover fresh databases and upgrades from both histories, including a
second startup. Back up before upgrading; never run either older branch on an
upgraded database.

Main's calendar and browser-consent commands are available on both transports.
Hosted event routines receive POSTs at `/events/service/topic` on the backend's
public origin. The routine panel prints that address and its dedicated webhook
secret. That secret cannot call the workspace API, and the workspace token
cannot post a routine event. Every host has the event route, and the panel
prints its address whenever the host knows the origin it was reached at
(`docs/ROUTINES.md`).


## Updating the local host

The desktop compares the managed container's image reference with the one
built into the application. It offers **Back up and update host** when they
differ. Updating is explicit because it stops the host: work pauses and
carries on once it restarts, and a command still running when it stops is
reported for review. The manager downloads
the image first and refuses, with the old host still running, an image whose
version label is not the app's own version. Then it stops the container, copies the whole volume to a new backup
volume, and only then replaces the container. The running port and token are
preserved. A failed backup cancels the upgrade. A failure after the new binary
has touched the database is undone: the workspace it left is copied to a
`-failed-` volume, the backup is restored into the workspace volume, and the
previous image is started on it. An old binary never runs on a database a newer
one migrated. Backup volume names begin with the container name followed by
`-backup-`. One is kept: the one the latest update took. Once it is recorded,
every earlier backup of the host and every `-failed-` copy goes, so a workspace
costs its own size twice on disk, and three times only while an update copies
it. This is a recovery backup, not an automatic migration between hosts.

`./scripts/release-candidate.sh` runs the gates, builds and exercises a local
image, and builds its matching native candidate without publishing anything.
For distribution, first publish a multi-architecture backend image and verify
it can be pulled without registry credentials. Run the candidate script with
`GUACA_BACKEND_IMAGE=...@sha256:...` to pin the app to that image. macOS signing
and notarization remain release prerequisites for a public download. Test on a
clean Mac and on the remote host before merging or publishing the release.


## Updating a self-hosted backend

Settings > Host reports the installed release, compatibility, the latest
published stable release, and when the check last succeeded. `guacad` reads the
public GitHub release manifest at most once per six hours after a successful
automatic check. Explicit checks and failed checks have a one-minute minimum
retry interval. Set `GUACA_UPDATE_CHECKS=off` to disable automatic release
lookups; an explicit Check for updates still works. No workspace contents,
access keys or Guaca account credentials are sent to the release service.
The cache lasts for the backend process; a restart starts a fresh check.

The desktop app and its host are updated separately, so either can be ahead.
When their versions differ the notice says which runs what and which one to
update, before any news of a newer published release: a skew breaks commands,
and a release is only news. A desktop also learns of a release newer than
itself, even from a source-built host that is never claimed to be behind.
Every call names the client's version and build in its JSON body, so a host
that cannot answer a command says which side is older instead of "whichever is
older". A source build carries the version of the last release, so when the
versions tie the two commits are named instead, in that message and in the
Host pane, which stops calling the pair compatible. It is not a header,
because an older host's CORS refuses a header it does not know and every call
from a newer client would fail its preflight.

A browser whose frontend and backend are both old can detect a new release.
A stale open page offers to preserve its current text and uploaded attachment
references in session storage before reloading. An incompatible API stops the
workspace from opening and leaves update instructions available. Legacy hosts
without API metadata are marked unverified; an operator can explicitly continue.
Custom builds are never ordered by their commit hashes or claimed to be current.

For a source-based Compose deployment, get the desired revision and build it
before interrupting the running service. Keep the original Compose project
name, environment, bind address, and volume. Stop the service and make a
complete copy of its stopped data volume before recreating it. Then run the
existing deployment command with `--build --wait` from that revision. Do not
use `docker compose down -v`: it removes the workspace volume. For a deployment
that uses a published image, set the verified release's immutable digest in
that deployment's configuration, pull it, then follow the same stop, backup
and recreate process. For systemd, stop the service, copy its state directory,
replace the binary and matching served frontend, then restart it.

Verify `/health` reports the intended build, version and API generation, and
that authenticated workspace access succeeds. Work the stop put down carries
on by itself; review any interruption notice before retrying what could not.
A plain container restart does not change the image. This app does not hold
SSH or Docker privileges on an externally managed server; its update panel
provides instructions for one. A box installed as below is not externally
managed, and gets a button.

After a failed update, preserve the failed volume. Restore the complete backup
into a separate volume and run the recorded previous image on that restored
copy. Never run an old binary on a database a newer binary may have migrated.
Restoring a backup drops changes made after that backup, so inspect its age
before proceeding.

The native local manager records its update stages and recovery backup in
`host-update.json` under the app's application-support directory. It serializes
operations across app processes and prevents ordinary app exit while a local
host operation runs. An update interrupted partway is settled the next time the
host starts: before the swap, the old container is started again; after it,
the new container is kept if it verifies and restored from the backup if it
does not. Only a restore that itself failed leaves **Recovery needed**, which
keeps automatic startup blocked until the journal is archived after a manual
restore by the procedure above. Do not erase an unreadable journal merely to
get past the error.

### A box that updates from the app

`deploy/box/install.sh` installs a box whose operator never logs in to it:

```sh
curl -fsSL https://raw.githubusercontent.com/madebywelch/guaca/main/deploy/box/install.sh | sudo sh
```

`sh deploy/box/install.sh --help` lists every setting it reads. It needs
Docker Engine and nothing else. It makes `guaca-updater`, which holds
the Docker socket and runs nothing else, and the updater makes `guacad`, which
is published to `127.0.0.1:8787` and never sees the socket. Put a tunnel in
front of that port (`tailscale serve --bg http://127.0.0.1:8787`, or a TLS
reverse proxy) and give the operator that address and the key the installer
prints. Settings for the host go in `/etc/guaca/guaca.env`, one `NAME=value`
per line, mode 0600; the names are `HOST_ENV` in `src-tauri/src/updater.rs`.
Running the installer again applies changed settings to the updater and keeps
the workspace; the host picks them up the next time it is made, which is the
next update. `docker rm -f guacad` followed by `docker restart guaca-updater`
applies them now.

From then on Settings > Host offers **Back up and update host** whenever a
newer signed release is out, in the desktop app and in a browser alike. The
host's workspace token authorizes it. Why the updater is a second container,
what it can be asked and why that list is short are in
[Updates](UPDATES.md#updating-a-remote-or-externally-managed-host).

A box that should follow `main` instead of releases is installed with
`GUACA_CHANNEL=main`:

```sh
curl -fsSL https://raw.githubusercontent.com/madebywelch/guaca/main/deploy/box/install.sh | sudo GUACA_CHANNEL=main sh
```

It is offered every build of `main` a few minutes after CI finishes it, named
by commit (**Update this host to main at `c5bf1f7`**), and installs only builds
signed with the key CI holds. Running the installer again with the other value
moves a box between channels. The channel is the installer's to set and nothing
else's: [The main channel](UPDATES.md#the-main-channel) says why.

To move a Compose host onto the updater, keep its volume and adopt it:

```sh
docker compose stop guacad && docker compose rm -f guacad   # the volume stays
docker volume ls | grep guaca                               # <project>_guaca
GUACA_VOLUME=<project>_guaca sh deploy/box/install.sh
```

The workspace, its token and the tunnel in front of port 8787 are unchanged.

`./scripts/box.sh` is the gate, beside `image.sh`: it installs a box from a
local image on this machine's Docker and checks what a fake Docker cannot. The
updater makes the host, reaches it at its bridge address and shares the socket
with it read-only; the host never gets the Docker socket; the host relays the
updater only behind the token; the release on GitHub is refused, while the host
keeps running, unless this build's key signed it; and installing again replaces
the updater without touching the host.

```sh
IMAGE=guacad:$(git rev-parse --short=7 HEAD) ./scripts/box.sh
```

Finishing an operation explicitly unlocks its file before closing it, so a
descriptor inherited by a concurrently forked child cannot keep the completed
operation locked.

A failed download leaves the old host running. A failed backup restarts the old
container and reports separately if that restart fails. Completion requires a
matching version, image revision (where provided), API generation and successful
authenticated workspace call. Update progress remains outside the container
being replaced. The UI installs the image embedded in its desktop build, and
refuses to downgrade a host with a newer labeled release. The latest update's
backup is kept and every earlier one removed; on a box the updater also removes
host images other than the running one and the one before it, which is what
that backup restores with.

## A Guaca space on Fly

A space is one Fly Machine (a small virtual machine on Fly.io) running the
published `guacad` image, pinned by digest, with one 10 GB volume at
`/var/lib/guaca`. It is a Fly app of its own, created on a private network
of its own: Fly's private network otherwise spans the whole organization,
and one space must never reach another. Nothing is shared between spaces.
It stays on with nobody at a window, and answers at `https://<name>.fly.dev`
in a browser, on a phone, and in the Mac app as a remote host.

`deploy/space/space.sh` makes and keeps one, through the Fly Machines API:

```sh
export FLY_API_TOKEN=...          # fly tokens create org; left out, the flyctl login is used
deploy/space/space.sh create my-space --dry-run    # every call, and none made
deploy/space/space.sh create my-space              # prints the invitation on the terminal
deploy/space/space.sh invite my-space              # the invitation again, on this terminal only
deploy/space/space.sh status my-space
deploy/space/space.sh update my-space              # newest main; --release 0.5.1 for a release
deploy/space/space.sh destroy my-space --confirm my-space
```

`create` checks the signature of the build it installs with the key the
updater uses (`main-keys.pub`, or `release-keys.pub` with `--release`),
saves a generated token as a Fly secret, not in the machine's config, and
can be run again: it makes no second machine or volume and never replaces
the token. The invitation is the space's password and is shown on the
terminal only; with no terminal it is not shown, and `invite` shows it later.
A Fly app name is global, so a name another organization owns is refused as
taken.
`GUACA_SPACE=1` on the machine is the one setting that makes a host a space.
It keeps the token out of the log, which on Fly is kept by Fly, and the Host
panel says the space is updated for you instead of offering an update or
instructions that cannot work there. A space without `GUACA_TOKEN` refuses to
start rather than print one.

The machine starts as root only to give the volume to `guaca`, then runs
`guacad` as `guaca` through `setpriv`: a fresh Fly volume may be owned by root,
and the image runs as an unprivileged user.

**Updates.** There is no Docker socket on Fly, so `guaca-updater` cannot run
there. `update` cordons the machine so Fly Proxy cannot wake it on a request,
then stops it (the host puts its work down) and snapshots the volume. It checks
that the machine is still stopped before replacing the image by digest. If
the old image has started again, the update stops there and leaves it running.
After starting the new image, `update` turns routing back on and waits for
`/health` to report the new build. If the update exits early or is interrupted
by a signal it can catch, it turns routing back on. `status` gives the recovery
command if wake-ups are still off. `--force` also updates to the image already running.
If the new build does not answer, the workspace the new build left is kept, the snapshot
is restored into a new volume, and the previous image runs on that copy: an
older build never runs on a volume a newer one may have migrated, which
`guacad` itself also refuses. An update to an older version than the running
one is refused before anything stops.

After an update, look in the host log for `local recall model loaded` and then
`recall index caught up`, which reports how many cards the host indexed.
A missing line means that step is still pending or could not complete, and a
recall model warning ending in `using word search` means recall uses words only.

**The space's browser.** `create` also makes the built-in browser the Mac
runs beside its host: `deploy/browser` on a second Machine, in an app of its
own, `<name>-browser`, created on the space's private network. It has no
volume, no public address and no token; its only address is a private one on
that network, `<name>-browser.flycast`, which the host is given as
`GUACA_BROWSER`. Nothing outside the network can reach it, and the network
holds only the space. `--no-browser` leaves it out, and `create` run again
without it adds it to a space that has none: it snapshots the volume and
restarts the host once to tell it the address.

It is a separate app, not a second Machine in the space's app, because a
Fly service is offered on every address an app has, and the space's app has
public ones: a browser there would be on the internet. In an app with only a
private address, Fly's proxy still starts and stops it: it stops the
Machine when no connection has been open for a few minutes, and starts it on
the host's next connection. So the host holds no Fly credential at all, and
nothing in the space can start, stop or change any Machine.

The host waits for a stopped browser instead of saying it is being set up:
`GUACA_SPACE=1` makes the browser at `GUACA_BROWSER` one that wakes on demand,
so a `browse` keeps trying for up to 45 seconds while it starts, and asking
whether it is ready does not wake it. Everywhere else a browser that does not
answer is refused at once, as before.

Fly's kernel has no `owner` match for iptables, which the browser's rules
are written with. Where that match is missing the entrypoint writes the same
rules for nftables, which matches on the user natively; where it works, as on
a Mac, nothing changes. A Firecracker virtual machine stands in for the
container's seccomp profile, and Chromium still builds its own sandbox. It
resolves names through public resolvers (`1.1.1.1`, `8.8.8.8`), not the
private network's, so it cannot even name another Machine.

The browser image is not published yet, so `create` and `update` build
`deploy/browser` from the checkout for `linux/amd64` with Docker and push it
to the browser app's repository on Fly's registry, by digest.
`GUACA_SPACE_BROWSER` names a built image instead. `update` rebuilds it after
the host answers, which is how Chromium gets its security fixes, and
`destroy` deletes both apps.

Account sign-in works from a space as from any host
reached over the network: guaca.bot shows the space's `fly.dev` address on its
approval page and sends the browser back only after the person agrees.
Plan sign-ins work in a space as on any host reached over the network, and
neither goes through guaca.bot. The ChatGPT plan shows a one-time code, the
person enters it on OpenAI's own page from any device, and the host collects the
sign-in itself. The Claude plan links to Claude's own page, and the code Claude
shows there is pasted back into Guaca and handed to the `claude` program on the
host. The `deploy/space/prove.py` run does not sign in to either; the
`chatgptremote` and `clauderemote` scenarios in `scripts/e2e/scenarios.py` drive
both against stand-ins for the providers.

### Measured, and the size chosen

Measured on 2026-11-27 with Docker 29.7 on a 4 vCPU, 8 GB amd64 Linux host,
for the newest main build (`7ec6763`, digest `ab7179ef…`) and release 0.5.1
(digest `1701f4ea…`); the two agree within noise.

| | main `7ec6763` | 0.5.1 |
|---|---|---|
| Compressed image, amd64 and arm64 | 212 and 211 MiB | 212 and 211 MiB |
| Unpacked file system | 545 MiB | 544 MiB |
| Start to a passing `/health`, fresh volume, three runs | 0.35 to 0.76 s | 0.43 to 1.03 s |
| `guacad` resident memory, idle | 11.8 MiB | 11.6 MiB |
| Five agents hired, idle | 12.8 MiB | 12.5 MiB |
| After one turn each for five agents, scripted model | 16.2 MiB | 16.1 MiB |
| One `claude -p` with no sign-in, container peak | 139 MiB | 139 MiB |
| Installing and starting one `npx` connector, container peak | 251 MiB | not run |

A turn against a real model was not measured: the OpenRouter key this was
measured with had expired. The daemon's own memory hardly moves with a turn,
since a turn is network I/O; what grows is the programs it starts, the
`claude` program and connectors run with `npx`, which are a few hundred MiB
each while they run. So a space is `shared-cpu-1x` with 1 GB and 512 MB of
swap, not the 2 GB first guessed: the daemon fits in 256 MB, but one `claude`
turn and two connectors would not fit in 512 MB.

On Fly on 2026-11-28, a space idle in `iad` with an empty workspace used 148 to
156 MiB of the 965 MiB Fly's metrics report, the kernel and Fly's init
included, with `guacad` at 11 MiB resident: the measured size holds.

At Fly's prices on 2026-11-27 (`iad`, 30 days always on), that is $6.70 for
the machine and $1.50 for the volume (10 GB at $0.15), $8.20 a month. Shared
IPv4 and IPv6 are free, snapshots are free up to 10 GB stored, and outbound
data is $0.02 a GB.

**The browser's size.** Measured on 2026-11-29 in Docker with the Mac's flags,
Chromium idle held 182 MiB. With a memory limit, 256 MB was killed opening a
second heavy page, 384 MB lost a renderer, and 512 MB held BBC News, GitHub
and Wikipedia open together with nothing killed. So the browser is
`shared-cpu-1x` with 512 MB. On Fly the virtual machine sees 472 MB and
guesses at overcommit, so with no swap V8 could not reserve its code range
and every renderer died; 512 MB of swap, as the host has, fixed that. On Fly,
opening a page used at most 197 MiB by Fly's metrics.

On Fly in `iad`, from stopped, Chromium answers in about 18 seconds and the
first page arrives in 23 to 26; the next page takes under a second. An agent's
first `browse` from stopped took 25.7 seconds. Fly stopped an idle browser 5
to 6 minutes after its last connection.

At Fly's prices on 2026-11-29 (`iad`), the browser costs $3.69 for 30 days
running, about half a cent an hour, and $0.15 a GB a month for its rootfs
while stopped (about 0.8 GB, so about $0.12). With the host and volume
($8.20): about $8.32 a month idle, about $8.47 at half an hour of use a day
(counting the 5 minutes after each use, say an hour a day), and $11.89 always
on. Private addresses and Fly's registry cost nothing today.

### Proving a space without Fly

`deploy/space/space.test.py`, in `ci.sh scripts`, runs the script against a
stand-in for the Machines API: every `--dry-run`, an idempotent `create`, the
masked token, the refusal when a token reaches several organizations, a Fly
error said plainly, an update that is undone, and `destroy`.

`deploy/space/prove.py` runs an image in Docker configured exactly as
`create` configures the Machine, read from its `--dry-run`: the same
environment, entry point and user, memory and swap, volume path and port, a
volume that starts owned by root, and no Docker socket, behind a TLS proxy
for `space-proof.fly.dev`. It checks `/health`, a wrong token, the invitation
in headless Chromium with a Secure cookie and a live event socket, the Mac
app's calls and event socket from `tauri://localhost`, a first task finished
under For you, a log with no token, the Host panel, and the work still there
after the container is replaced. A space created with `--no-browser` tells an
agent that a browser is unavailable. In a space with a browser, an agent reads
a page through it. The browser cannot reach the host's port or volume, and
the front door, the model relay and another container on the space's network
cannot reach the browser.

The proof needs Docker and Chromium. `./scripts/ci.sh space` builds the daemon
and browser images from the checkout and runs the proof. CI runs this as the
space job. To use images already built, pass their tags to `prove.py`.

```sh
./scripts/ci.sh space
IMAGE=guacad:$(git rev-parse --short=7 HEAD) BROWSER_IMAGE=guaca-browser:dev deploy/space/prove.py
```

What only Fly can show, `prove.py --live <name>` checks on a running space:
the certificate, `/health` through Fly's proxy and Fly's own check, `guacad`
running as `guaca`, a wrong token refused and the space's own admitted, the
event socket over wss, the volume mounted and owned by `guaca`, data kept
through a restart and an `update --force`, no token in Fly's logs, and no reach
to or from another app in the organization, tried with a throwaway app it
destroys at once. It needs the token `space.sh` uses, and leaves the workspace
as it found it. Then the browser: a stopped one started by the host's first
request and the time to that first page, the host's port and volume out of its
reach, its firewall and Chromium's sandbox up, no public name, no reach from
the throwaway app, and Fly stopping it once idle. `--agent` also has an agent
read a page through it, on a throwaway space only.
