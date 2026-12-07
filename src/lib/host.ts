import { VERSION } from "./build";
import type { Channel, Health, Skew } from "./releases";
import { attached, desktop, invokeLocal, type Remote, savedHostMode } from "./transport";

export interface HostOperation {
  stage: string;
  backup: string | null;
  previousImage: string;
  targetImage: string;
  targetVersion?: string;
  preserved?: string | null;
  error: string | null;
}
export interface DockerStatus {
  state: "missing" | "unavailable" | "ready" | "running" | "stopped";
  message: string;
  updateAvailable: boolean;
  updating?: boolean;
  origin?: string | null;
  targetImage?: string;
  targetVersion?: string;
  operation?: HostOperation | null;
  engine?: Engine | null;
  previous?: Engine | null;
}

export interface Elsewhere {
  from: Engine | null;
  to: Engine | null;
  toEngine: string | null;
  data: boolean;
}

export interface Engine {
  context: string;
  label: string;
  action: string | null;
}

export type Stall =
  | { kind: "engine"; message: string; engines: Engine[] }
  | { kind: "choose"; message: string; engines: Engine[] }
  | { kind: "missing"; message: string }
  | { kind: "image"; message: string }
  | { kind: "failed"; message: string };

const STALLS = new Set(["engine", "choose", "missing", "image", "failed"]);

export function asStall(value: unknown): Stall | null {
  if (!value || typeof value !== "object") return null;
  const said = value as Record<string, unknown>;
  if (typeof said.kind !== "string" || !STALLS.has(said.kind) || typeof said.message !== "string")
    return null;
  if ((said.kind === "engine" || said.kind === "choose") && !Array.isArray(said.engines))
    return null;
  return said as unknown as Stall;
}

export type UpdateFailure = "refused" | "unanswered";

export interface Manager {
  channel?: Channel;
  updating: boolean;
  running: { image: string; version: string | null } | null;
  operation: HostOperation | null;
  error: string | null;
}
export function parseManager(value: unknown): Manager | null {
  const unreadable = () => new Error("The host returned unreadable update information.");
  if (!value || typeof value !== "object") throw unreadable();
  const data = value as Record<string, unknown>;
  if (data.managed === false) return null;
  const op = data.operation as Record<string, unknown> | null;
  if (
    data.managed !== true ||
    !(data.channel === undefined || data.channel === "release" || data.channel === "main") ||
    typeof data.updating !== "boolean" ||
    !(data.error === null || typeof data.error === "string") ||
    !(op === null || (typeof op === "object" && typeof op.stage === "string"))
  )
    throw unreadable();
  return data as unknown as Manager;
}
export type HostPhase = "preparing" | "downloading" | "starting";
export interface ExistingHost {
  name: string;
  label: string;
  origin: string;
}
export const localHost = {
  existing: () => invokeLocal<ExistingHost[]>("local_hosts"),
  connect: (name: string) => invokeLocal<Remote>("connect_local_host", { name }),
  status: () => invokeLocal<DockerStatus>("local_host_status"),
  update: (origin?: string) => invokeLocal<Remote>("local_host_update", { origin }),
  start: () => invokeLocal<Remote>("local_host_start"),
  progress: () => invokeLocal<HostPhase | null>("local_host_progress"),
  browserDownloadFailed: () => invokeLocal<boolean>("local_browser_download_failed"),
  resume: () => invokeLocal<Remote>("local_host_resume"),
  choose: (context: string) => invokeLocal<Remote>("local_host_choose", { context }),
  elsewhere: () => invokeLocal<Elsewhere>("local_host_elsewhere"),
  startElsewhere: (context: string, engine: string) =>
    invokeLocal<Remote>("local_host_start_elsewhere", { context, engine }),
  openDocker: (context?: string) => invokeLocal<void>("open_docker", { context: context ?? null }),
};
export interface AppSource {
  checkout: string | null;
  unavailable: string | null;
  branch: string | null;
  upstream: string | null;
  running: boolean;
  stage: string | null;
  failure: string | null;
  log: string;
}
export const thisApp = {
  source: () => invokeLocal<AppSource>("app_source"),
  rebuild: () => invokeLocal<void>("rebuild_app"),
};
export function hostMode() {
  return savedHostMode();
}

export function unreachableHint(): string {
  if (!desktop) return "Check that the host is up, and that this address still answers from here.";
  if (hostMode() === "existing") return "Check that the host is still running on this Mac.";
  if (hostMode() === "remote" && attached())
    return "Check that the box is up, and that its address or tunnel still reaches it.";
  return "Check that Docker is running: Guaca runs in a container on this Mac.";
}

export type Place = "thisMac" | "remote" | "browser";

export function hostPlace(): Place {
  if (!desktop) return "browser";
  if (!attached()) return "thisMac";
  return hostMode() === "remote" ? "remote" : "thisMac";
}

const PLACES: Record<Place, string> = {
  thisMac: "This Mac",
  remote: "Remote host",
  browser: "This host",
};

export function hostAt(place: Place): string {
  return place === "thisMac" ? "this Mac" : "your host";
}

export function clientKeeps(facts: { desktop: boolean; attached: boolean }): string {
  if (!facts.desktop) {
    return "This page keeps your display preferences. Its session is a cookie the host sets, which this page cannot read, and the host's token is not stored here.";
  }
  if (facts.attached) {
    return "This app keeps the host's address, its token, and your display preferences.";
  }
  return "This app keeps your display preferences. Its runtime is its own, so it has no address and no token to keep.";
}

export interface HostLabel {
  text: string;
  title: string;
  drift: boolean;
}

export function hostLabel(facts: {
  place: Place;
  drift: Skew;
  host: Health | null;
  appVersion?: string;
  lastHeard?: number | null;
}): HostLabel {
  const { place, drift, host } = facts;
  const app = facts.appVersion ?? VERSION;
  const where = PLACES[place];
  const version = host?.version;
  if (facts.lastHeard != null) {
    const clock = new Date(facts.lastHeard).toLocaleTimeString([], {
      hour: "numeric",
      minute: "2-digit",
    });
    return {
      text: `${where} · last heard ${clock}`,
      title: `${where} has not answered since ${clock}, so this page is not live. It catches up when the host does.`,
      drift: false,
    };
  }
  const said =
    drift === "otherBuild"
      ? " · other build"
      : drift === "clientBehind"
        ? " · app older"
        : drift === "hostBehind"
          ? " · host older"
          : "";
  let title: string;
  if (!version) {
    title = "Which host this window shows. Open Host settings for its updates.";
  } else if (drift === "same") {
    title = `${where} runs Guaca ${version}, the same build as this app.`;
  } else if (drift === "otherBuild") {
    title = `${where} runs Guaca ${version}, a different build from this app. Open Host settings to see which.`;
  } else if (drift === "clientBehind") {
    title = `${where} runs Guaca ${version} and this app is ${app}. Update this app.`;
  } else if (drift === "hostBehind") {
    title = `${where} runs Guaca ${version} and this app is ${app}. Open Host settings to update the host.`;
  } else {
    title = `${where} runs Guaca ${version}. Open Host settings for its updates.`;
  }
  return { text: `${where}${said}`, title, drift: said !== "" };
}

export interface Ring0 {
  region: string | null;
}

const REGION = /^[a-z]{2}-[a-z]+(-\d+)?$/;

export function ring0Of(origin: string | null | undefined): Ring0 | null {
  if (!origin) return null;
  let name: string;
  try {
    name = new URL(origin).hostname.toLowerCase();
  } catch {
    return null;
  }
  if (name !== "ring0.run" && !name.endsWith(".ring0.run")) return null;
  const region = name.split(".").find((part) => REGION.test(part)) ?? null;
  return { region };
}

export type HostHealth = "healthy" | "checking" | "drift" | "unreachable";

export interface HostPill {
  name: string;
  health: HostHealth;
  word: string;
  text: string;
}

const HEALTH_WORDS: Record<HostHealth, string> = {
  healthy: "healthy",
  checking: "checking",
  drift: "other build",
  unreachable: "unreachable",
};

export function hostPill(facts: {
  place: Place;
  origin: string | null;
  link: "up" | "down";
  health: Health | null;
  error: string;
  drift: string | null;
  lastHeard?: number | null;
}): HostPill {
  const ring0 = ring0Of(facts.origin);
  const name = ring0 ? (ring0.region ? `Ring0 · ${ring0.region}` : "Ring0") : PLACES[facts.place];
  const health: HostHealth =
    facts.link === "down" || (facts.error !== "" && !facts.health)
      ? "unreachable"
      : !facts.health
        ? "checking"
        : facts.drift !== null
          ? "drift"
          : "healthy";
  const word =
    health === "unreachable" && facts.link === "down" && facts.lastHeard != null
      ? `last heard ${new Date(facts.lastHeard).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}`
      : health === "drift" && facts.drift
        ? facts.drift
        : HEALTH_WORDS[health];
  return { name, health, word, text: `${name} · ${word}` };
}

function tokenIn(params: string): string {
  return new URLSearchParams(params).get("token")?.trim() ?? "";
}

export function splitPairLink(value: string): { origin: string; token: string } | null {
  let url: URL;
  try {
    url = new URL(value.trim());
  } catch {
    return null;
  }
  if (url.protocol !== "https:" && url.protocol !== "http:") return null;
  const token = tokenIn(url.hash.replace(/^#/, "")) || tokenIn(url.search);
  if (!token) return null;
  url.hash = "";
  url.searchParams.delete("token");
  return { origin: url.toString().replace(/\/+$/, ""), token };
}
