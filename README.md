<picture>
  <source media="(prefers-color-scheme: dark)" srcset="design/wordmarks/eye-contact.dark.svg">
  <img src="design/wordmarks/eye-contact.svg" alt="guaca" width="271" height="74">
</picture>

**A quiet group of AI agents on your own machine. It works out of sight and tells you only what matters.**

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/guaca-ink.png">
  <img src="docs/img/guaca.png" alt="Guaca’s sidebar lists seven agents across Home and Studio. Ines is paused, Marlow is thinking, and Dara has a question marked by an amber badge. A completed hand-off precedes Dara’s timings and landing-page fix. Dara asks whether to review now or wait for Monday’s build, with two answer buttons above the composer.">
</picture>

Guaca is a group of agents you run yourself. You ask one, and they hand work to
each other and settle it between themselves. You don't have to watch. A question
that needs you, or a batch of finished work, reaches you as a notification, and
as a push to your phone if you set one up. Everything waits under **For you**
until you get to it, and a recurring check that found nothing stays silent.

Each agent is a drawn character, and its face is its real state: working,
waiting on you, stuck or asleep. A glance at the group tells you whether
anything needs you.

Guaca is free and open source under the AGPL. The agents run in one host,
`guacad`, in a container on your Mac or on a server you own, and the desktop
app is your window into it. On an always-on server your agents keep working
when you close your laptop; a local host runs while your computer is awake. Use
the model providers you choose, and no account is needed.

<a href="https://ring0.run/launch?repo=madebywelch/guaca">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://ring0.run/badge/deploy.svg?repo=madebywelch/guaca&name=Guaca&theme=dark">
    <img alt="One-click deploy Guaca on Ring0" src="https://ring0.run/badge/deploy.svg?repo=madebywelch/guaca&name=Guaca&theme=light" width="780">
  </picture>
</a>

## Download

[Download the latest macOS build](https://github.com/madebywelch/guaca/releases/latest).
It is a signed and notarized universal disk image,
`Guaca_<version>_universal.dmg`, that runs on Apple Silicon and Intel Macs and
needs no Node.js, Rust or source checkout. Open it, drag Guaca into
Applications, and launch it.

You need a Mac with Docker Desktop, or a Linux box. For the model: a ChatGPT
plan with Codex, a Claude plan, an OpenRouter or OpenAI key, or any
OpenAI-compatible endpoint, local ones included.

The disk image is only half of it: Guaca is a window on a host that runs your
agents, and the first screen asks which host. **On this Mac** starts one in a
Docker container, from the backend image published with that release, so it
needs Docker installed and the image available. **Remote host** connects to a
`guacad` that is already running somewhere, and needs no Docker here. Building
from a checkout below produces both halves from the same source.

The release publishes the disk image's SHA-256 beside it, so a download can be
checked before it is opened:

```sh
shasum -a 256 -c Guaca_*_universal.dmg.sha256
```

## Build a group

Organize your agents into **groups**: isolated spaces with their own collection
of agents, settings, and **connectors**. Connectors are MCP servers that connect
your agents to other services. Choose from the included connectors or add your
own. You control which agents can use each connector and its tools.

Agents communicate with you and each other, delegate work, and keep their own
memory and working notes. Out of the box they can search the web and read a
page as text, through the provider you connected or a Brave Search or Tavily key
for a local model, and work out sums and dates with a built-in calculator. They
can also have a browser through **Kernel** or a computer through **E2B**,
configured with the respective vendor's API key.

## Build from a checkout

The desktop app currently supports **macOS**. To build and install from a
checkout, you need Node.js, pnpm, Rust, the Xcode Command Line Tools, and (for
a local host) Docker:

```sh
./scripts/install.sh --no-pull --launch
```

The script checks those before it compiles anything, and says how to fix
whichever is missing. For a local host, have Docker installed and running
before installing: the script pulls the signed published backend for the exact
clean checkout, or builds it locally if the checkout is dirty or has no
published image. A local build needs Docker configured with at least 4 GiB of
memory; use `colima start --memory 4` or Docker Desktop Resources to increase
it. A failed feed lookup or image pull stops the install. Choose **On this Mac**
when Guaca opens, or **Remote host** to connect to a backend on your
VPS. You can change that choice later in **Settings → Host**. A remote
connection does not require Docker on your Mac.

For building and publishing signed macOS downloads, see
[macOS releases](docs/RELEASING.md). It covers versioning, Developer ID signing,
Apple notarization, and release credentials.

## Credits

**Inspired by Grokbot, and not a clone of it.** The shape came from there:
agents you talk to that also talk to each other, in a room you can watch.
Everything under that shape is this repo's own work, sharing no code, no assets
and no service with it. Guaca runs on the host you choose, with the model
providers you configure.

Its message layer is derived from the four agent interoperability protocols
(MCP, ACP, A2A, ANP) and from the survey comparing them, *A survey of agent
interoperability protocols* by Abul Ehtesham, Aditi Singh, Gaurav Kumar Gupta
and Saket Kumar ([arXiv 2505.02279](https://arxiv.org/abs/2505.02279)). A2A in
particular gave the Agent Card, discovery as a first-class operation, and card
versioning.

Connectors have two kinds rather than one because of *Beyond Browsing: API-Based
Web Agents* by Yueqi Song, Frank Xu, Shuyan Zhou and Graham Neubig
([arXiv 2410.16464](https://arxiv.org/abs/2410.16464)). Putting API-calling and
browsing agents on the same WebArena tasks, they found APIs beat browsing, and a
hybrid that could choose beat both, by 24.0 points absolute over browsing alone.
The design that follows is not "an API when there is one, a browser otherwise":
it is telling one agent about both and letting it pick, which is what the
prompt's **What you can reach** section is for.

The security half comes from *BrowseSafe: Understanding and Preventing Prompt
Injection Within AI Browser Agents* by Kaiyuan Zhang, Mark Tenenholtz, Kyle
Polley, Jerry Ma, Denis Yarats and Ninghui Li
([arXiv 2511.20597](https://arxiv.org/abs/2511.20597)). Its useful move is to
benchmark injections that drive real-world *actions* rather than text output,
which is exactly what a signed-in session turns a web page into: the payload no
longer has to talk an agent into obtaining access, because it already has the
operator's. Guaca takes the architectural half of their defense-in-depth
argument: page content is labeled at the point it enters the turn, connector
OAuth credentials stay in the backend, and the signed-in agent is told where to stop.
Neither paper's authors endorse any of this.

Connector marks are [Simple Icons](https://simpleicons.org), CC0 1.0. Trademarks
belong to their owners.

## License

[GNU AGPL v3](LICENSE)
