import { afterEach, describe, expect, it, vi } from "vitest";

const REMOTE = "guaca.workspace.remote";
const BRIDGE = (globalThis as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__;

afterEach(() => {
  (globalThis as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__ = BRIDGE;
  window.localStorage.removeItem(REMOTE);
  window.localStorage.removeItem("guaca.workspace.connection");
  window.localStorage.removeItem("guaca.workspace.hostMode");
  vi.resetModules();
});

describe("what to check when nothing answers", () => {
  it.each(["local", "existing"] as const)(
    "gives %s advice for an attached local host",
    async (mode) => {
      window.localStorage.setItem(
        REMOTE,
        JSON.stringify({ origin: "http://localhost:8787", token: "t" }),
      );
      window.localStorage.setItem("guaca.workspace.hostMode", mode);
      vi.resetModules();
      const { unreachableHint } = await import("./host");
      expect(unreachableHint()).toBe(
        mode === "local"
          ? "Check that Docker is running: Guaca runs in a container on this Mac."
          : "Check that the host is still running on this Mac.",
      );
    },
  );
  it("is Docker, for a desktop showing its own workspace", async () => {
    window.localStorage.removeItem(REMOTE);
    vi.resetModules();
    const { unreachableHint } = await import("./host");
    expect(unreachableHint()).toBe(
      "Check that Docker is running: Guaca runs in a container on this Mac.",
    );
  });

  it("is the box, for a window pointed at one", async () => {
    window.localStorage.setItem(
      REMOTE,
      JSON.stringify({ origin: "https://box.example:8787", token: "t" }),
    );
    vi.resetModules();
    const { unreachableHint } = await import("./host");
    expect(unreachableHint()).toBe(
      "Check that the box is up, and that its address or tunnel still reaches it.",
    );
  });

  it("is the host, for a browser, which cannot tell a box from a container", async () => {
    delete (globalThis as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__;
    vi.resetModules();
    const { unreachableHint } = await import("./host");
    expect(unreachableHint()).toBe(
      "Check that the host is up, and that this address still answers from here.",
    );
  });
});

describe("which host the bar names, and whether its build agrees", () => {
  const health = (version: string, build = "a".repeat(40)) => ({
    service: "guacad" as const,
    build,
    version,
  });

  it("is this Mac for a window running its own workspace", async () => {
    window.localStorage.removeItem(REMOTE);
    vi.resetModules();
    const { hostPlace } = await import("./host");
    expect(hostPlace()).toBe("thisMac");
  });

  it("is a box only when the chooser says the host is remote", async () => {
    window.localStorage.setItem(
      REMOTE,
      JSON.stringify({ origin: "https://box.example:8787", token: "t" }),
    );
    window.localStorage.setItem("guaca.workspace.hostMode", "remote");
    vi.resetModules();
    const remote = await import("./host");
    expect(remote.hostPlace()).toBe("remote");
  });

  it("is still this Mac for a container here, which attaches by an address too", async () => {
    window.localStorage.setItem(
      REMOTE,
      JSON.stringify({ origin: "http://127.0.0.1:54321", token: "t" }),
    );
    window.localStorage.setItem("guaca.workspace.hostMode", "local");
    vi.resetModules();
    const { hostPlace } = await import("./host");
    expect(hostPlace()).toBe("thisMac");
  });

  it("is the host for a browser, which cannot tell one from the other", async () => {
    delete (globalThis as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__;
    vi.resetModules();
    const { hostPlace } = await import("./host");
    expect(hostPlace()).toBe("browser");
  });

  it("says the drift in words, because a color is not a difference everybody reads", async () => {
    const { hostLabel } = await import("./host");
    const other = hostLabel({
      place: "thisMac",
      drift: "otherBuild",
      host: health("0.2.0", "c".repeat(40)),
    });
    expect(other.text).toBe("This Mac · other build");
    expect(other.drift).toBe(true);
    expect(other.title).toBe(
      "This Mac runs Guaca 0.2.0, a different build from this app. Open Host settings to see which.",
    );
    expect(
      hostLabel({
        place: "remote",
        drift: "clientBehind",
        host: health("0.3.0"),
        appVersion: "0.2.0",
      }).text,
    ).toBe("Remote host · app older");
    expect(
      hostLabel({
        place: "remote",
        drift: "hostBehind",
        host: health("0.1.0"),
        appVersion: "0.2.0",
      }).text,
    ).toBe("Remote host · host older");
  });

  it("says when the host was last heard from, instead of a build it is not running", async () => {
    const { hostLabel } = await import("./host");
    const at = new Date(2026, 10, 3, 14, 32).getTime();
    const gone = hostLabel({ place: "remote", drift: "same", host: null, lastHeard: at });
    expect(gone.text).toMatch(/^Remote host · last heard \d{1,2}:\d{2}/);
    const said = /last heard (.+)$/.exec(gone.text)?.[1];
    expect(said).toBeTruthy();
    expect(gone.title).toContain(said!);
    expect(gone.title).toContain("has not answered since");
    expect(gone.drift).toBe(false);
    expect(gone.text).not.toContain("build");
  });

  it("leaves the version to Host settings, and keeps it in the hover", async () => {
    const { hostLabel } = await import("./host");
    const same = hostLabel({ place: "thisMac", drift: "same", host: health("0.2.0") });
    expect(same.text).toBe("This Mac");
    expect(same.drift).toBe(false);
    expect(same.title).toBe("This Mac runs Guaca 0.2.0, the same build as this app.");
    const old = hostLabel({
      place: "thisMac",
      drift: "unknown",
      host: { service: "guacad", build: "b" },
    });
    expect(old.text).toBe("This Mac");
    expect(old.title).toBe("Which host this window shows. Open Host settings for its updates.");
  });
});

describe("the host, said in a sentence", () => {
  it("is this Mac only while the runtime is in this window", async () => {
    const { hostAt } = await import("./host");
    expect(hostAt("thisMac")).toBe("this Mac");
  });

  it("is your host for the two arrangements where it is somewhere else", async () => {
    const { hostAt } = await import("./host");
    expect(hostAt("remote")).toBe("your host");
    expect(hostAt("browser")).toBe("your host");
  });

  it("is a cookie and no token, for a browser", async () => {
    const { clientKeeps } = await import("./host");
    const said = clientKeeps({ desktop: false, attached: false });
    expect(said).toContain("a cookie the host sets");
    expect(said).toContain("the host's token is not stored here");
    expect(said).not.toContain("keeps the host's address");
  });

  it("is the address and the token, for a window showing a box", async () => {
    const { clientKeeps } = await import("./host");
    expect(clientKeeps({ desktop: true, attached: true })).toBe(
      "This app keeps the host's address, its token, and your display preferences.",
    );
  });

  it("is neither, for the desktop window whose runtime is its own", async () => {
    const { clientKeeps } = await import("./host");
    const said = clientKeeps({ desktop: true, attached: false });
    expect(said).toContain("its own");
    expect(said).toContain("no address and no token");
  });
});

describe("the host pill and where the host runs", () => {
  it("names a Ring0 host, with the region its address carries", async () => {
    const { ring0Of } = await import("./host");
    expect(ring0Of("https://guaca-7f3a.us-east.ring0.run")).toEqual({ region: "us-east" });
    expect(ring0Of("https://guaca-7f3a.ring0.run")).toEqual({ region: null });
  });

  it("never calls a local, Docker or lookalike host Ring0", async () => {
    const { ring0Of } = await import("./host");
    for (const origin of [
      "http://localhost:8787",
      "http://127.0.0.1:8787",
      "http://host.docker.internal:8787",
      "https://ring0.run.example.com",
      "https://notring0.run",
      "not a url",
      null,
    ]) {
      expect(ring0Of(origin), String(origin)).toBeNull();
    }
  });

  it("says Ring0, the region and its health on a Ring0 host, and the place everywhere else", async () => {
    const { hostPill } = await import("./host");
    const health = { service: "guacad", build: "a".repeat(40), version: "0.6.0" } as const;
    const healthy = { link: "up", health, error: "", drift: null } as const;
    expect(
      hostPill({ ...healthy, place: "remote", origin: "https://g.us-east.ring0.run" }),
    ).toEqual({
      name: "Ring0 · us-east",
      health: "healthy",
      word: "healthy",
      text: "Ring0 · us-east · healthy",
    });
    expect(hostPill({ ...healthy, place: "thisMac", origin: "http://localhost:8787" }).text).toBe(
      "This Mac · healthy",
    );
    expect(hostPill({ ...healthy, place: "remote", origin: "https://box.example.com" }).text).toBe(
      "Remote host · healthy",
    );
  });

  it("goes amber while checking or on another build, and red when the host stops answering", async () => {
    const { hostPill } = await import("./host");
    const base = { place: "thisMac", origin: null, error: "" } as const;
    expect(hostPill({ ...base, link: "up", health: null, drift: null }).health).toBe("checking");
    const health = { service: "guacad", build: "b".repeat(40) } as const;
    expect(hostPill({ ...base, link: "up", health, drift: "app older" })).toMatchObject({
      health: "drift",
      text: "This Mac · app older",
    });
    expect(
      hostPill({ ...base, link: "up", health: null, drift: null, error: "no answer" }).health,
    ).toBe("unreachable");
    const heard = new Date(2026, 11, 6, 9, 38).getTime();
    const clock = new Date(heard).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    expect(
      hostPill({ ...base, link: "down", health, drift: null, lastHeard: heard }),
    ).toMatchObject({ health: "unreachable", text: `This Mac · last heard ${clock}` });
  });
});

describe("a pasted pair link", () => {
  it.each([
    ["https://host.ring0.run/#token=abc123", "https://host.ring0.run", "abc123"],
    ["https://host.ring0.run#token=abc123", "https://host.ring0.run", "abc123"],
    ["  https://host.ring0.run/#token=abc123  ", "https://host.ring0.run", "abc123"],
    ["https://host.ring0.run/#token=a%2Fb%3Dc%2B", "https://host.ring0.run", "a/b=c+"],
    ["https://host.ring0.run/?token=abc123", "https://host.ring0.run", "abc123"],
    ["https://host.ring0.run/app/?token=abc123&x=1", "https://host.ring0.run/app/?x=1", "abc123"],
    ["https://host.ring0.run/app/#token=abc123", "https://host.ring0.run/app", "abc123"],
    ["http://localhost:8787/#token=abc123", "http://localhost:8787", "abc123"],
  ])("splits %s", async (link, origin, token) => {
    const { splitPairLink } = await import("./host");
    expect(splitPairLink(link)).toEqual({ origin, token });
  });

  it.each([
    "https://host.ring0.run",
    "https://host.ring0.run/",
    "https://host.ring0.run/#token=",
    "https://host.ring0.run/#token=%20%20",
    "https://host.ring0.run/#other=abc",
    "host.ring0.run/#token=abc123",
    "javascript:alert(1)#token=abc123",
    "",
  ])("leaves %j alone", async (text) => {
    const { splitPairLink } = await import("./host");
    expect(splitPairLink(text)).toBeNull();
  });
});
