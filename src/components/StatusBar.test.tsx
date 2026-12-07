import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { formatCombo } from "../lib/keybinds";
import { useStore } from "../lib/store";
import type {
  AgentCard,
  Artifact,
  ArtifactRead,
  CondensedView,
  QuickAction,
  QuickDoes,
  Settings,
  Widget,
} from "../lib/types";

const addQuickAction = vi.fn<(label: string, does: QuickDoes) => Promise<Settings>>();
const removeQuickAction = vi.fn<(id: string) => Promise<Settings>>();
const artifactCondensed = vi.fn<(id: string) => Promise<CondensedView>>();
const artifactData = vi.fn<(id: string) => Promise<ArtifactRead[]>>(async () => []);
const frameArtifact = vi.fn<(html: string) => Promise<{ port: number; id: string }>>(async () => ({
  port: 1,
  id: "digest",
}));
const unpinArtifact = vi.fn<(id: string) => Promise<Settings>>();
vi.mock("../lib/ipc", () => ({
  api: {
    addQuickAction: (label: string, does: QuickDoes) => addQuickAction(label, does),
    removeQuickAction: (id: string) => removeQuickAction(id),
    artifactCondensed: (id: string) => artifactCondensed(id),
    artifactData: (id: string) => artifactData(id),
    frameArtifact: (html: string) => frameArtifact(html),
    unpinArtifact: (id: string) => unpinArtifact(id),
  },
}));
const host = vi.hoisted(() => ({ version: "0.1.0" as string | undefined, build: "aaaaaaa" }));
vi.mock("./HostUpdates", () => ({
  useHostState: () => ({ health: { service: "guacad", build: host.build, version: host.version } }),
}));
vi.mock("../lib/build", () => ({ VERSION: "0.1.0", COMMIT: "aaaaaaa" }));

import { aDecision, anAgent, anApproval } from "../test-fixtures";
import { refusalRead, StatusBar } from "./StatusBar";

function card(id: string, name: string): AgentCard {
  return {
    id,
    groupId: "00000000-0000-4000-8000-000000000001",
    sandboxId: null,
    browserId: null,
    hasComputer: false,
    hasBrowser: false,
    runsErrands: false,
    readsWeb: true,
    browserConsent: "open",
    name,
    avatar: "plain",
    color: "#c7d96b",
    model: "m",
    subscriptionModel: "",
    systemPrompt: "",
    skills: [],
    lifecycle: "active",
    pinned: false,
    railOrder: 0,
    version: 1,
    createdAt: 0,
    updatedAt: 0,
    discardedAt: null,
  };
}

const brief: QuickAction = {
  id: "q1",
  label: "Morning brief",
  does: { kind: "message", agentId: "a1", text: "Give me the morning brief." },
  addedBy: "Scout",
};
const calendar: QuickAction = {
  id: "q2",
  label: "Calendar",
  does: { kind: "open", place: { kind: "calendar" } },
  addedBy: "the operator",
};

function seed(quickActions: QuickAction[], widgets: Widget[] = []) {
  const settings = { quickActions, widgets } as unknown as Settings;
  useStore.setState({ settings, agents: [card("a1", "Scout"), card("a2", "Pip")] });
  return settings;
}

function page(over: Partial<Artifact> = {}): Artifact {
  return {
    id: "art-1",
    groupId: "00000000-0000-4000-8000-000000000001",
    owner: { id: "a1", name: "Scout", gone: false },
    title: "Open PRs",
    version: 3,
    editedBy: { kind: "agent", id: "a1", name: "Scout" },
    createdAt: 0,
    updatedAt: 0,
    sources: [],
    sourcesAllowed: false,
    condensed: true,
    ...over,
  };
}

const pin = (over: Partial<Widget> = {}): Widget => ({
  artifactId: "art-1",
  width: "narrow",
  everyMinutes: 5,
  addedBy: "Scout",
  ...over,
});

function more(item: string | RegExp) {
  fireEvent.click(screen.getByRole("button", { name: "More" }));
  fireEvent.click(screen.getByRole("menuitem", { name: item }));
}

const reads = [{ name: "prs", data: [1, 2, 3], text: "[1,2,3]", error: null }];

describe("StatusBar", () => {
  const onOpen = vi.fn();
  const onMessage = vi.fn<(agentId: string, text: string) => Promise<void>>();
  beforeEach(() => {
    vi.clearAllMocks();
    host.version = "0.1.0";
    host.build = "aaaaaaa";
    onMessage.mockResolvedValue();
  });

  it("draws For you and one menu, and the menu opens every other place", () => {
    seed([]);
    useStore.setState({ pending: [], stuck: [], decisions: [] });
    const onGroups = vi.fn();
    render(<StatusBar onOpen={onOpen} onMessage={onMessage} onGroups={onGroups} />);
    const places = screen.getByRole("navigation", { name: "Places" });
    expect(
      within(places)
        .getAllByRole("button")
        .map((one) => one.getAttribute("aria-label")),
    ).toEqual(["For you", "More"]);
    expect(screen.getAllByRole("button").map((one) => one.getAttribute("aria-label"))).toEqual([
      null,
      "For you",
      "More",
    ]);
    fireEvent.click(within(places).getByRole("button", { name: "For you" }));
    expect(onOpen).toHaveBeenLastCalledWith({ kind: "forYou" });
    fireEvent.click(within(places).getByRole("button", { name: "More" }));
    expect(
      within(screen.getByRole("menu", { name: "More" }))
        .getAllByRole("menuitem")
        .map((one) => one.textContent),
    ).toEqual([
      "Artifacts",
      "Calendar",
      "Agents",
      "Add a quick action",
      `Keyboard shortcuts${formatCombo({ key: "/", mod: true })}`,
    ]);
    expect(
      screen
        .getByRole("menuitem", { name: "Keyboard shortcuts" })
        .getAttribute("aria-keyshortcuts"),
    ).toBe("Meta+/ Control+/");
    fireEvent.click(screen.getByRole("menuitem", { name: "Calendar" }));
    expect(onOpen).toHaveBeenLastCalledWith({ kind: "calendar" });
    expect(screen.queryByRole("menu", { name: "More" })).toBeNull();
    more("Artifacts");
    expect(useStore.getState().artifactsOpen).toEqual({ id: null });
    more("Agents");
    expect(onGroups).toHaveBeenCalledOnce();
    more("Keyboard shortcuts");
    expect(onOpen).toHaveBeenLastCalledWith({ kind: "settings", section: "shortcuts" });
  });

  it("counts what waits in For you as questions", () => {
    seed([]);
    useStore.setState({
      pending: [anApproval({ agentId: "Scout" })],
      stuck: [],
      decisions: [aDecision(), aDecision({ id: "decision-2" })],
    });
    render(<StatusBar onOpen={onOpen} onMessage={onMessage} />);
    const places = screen.getByRole("navigation", { name: "Places" });
    const forYou = within(places).getByRole("button", { name: "For you, 3 questions" });
    expect(forYou.textContent).toBe("For you3 questions");
    act(() => useStore.setState({ decisions: [] }));
    expect(within(places).getByRole("button", { name: "For you, 1 question" })).toBeTruthy();
    act(() => useStore.setState({ pending: [] }));
    expect(within(places).getByRole("button", { name: "For you" }).textContent).toBe("For you");
  });

  it("offers to open an agent's conversation, never a channel", async () => {
    seed([]);
    useStore.setState({ agents: [anAgent("scout", { name: "Scout" })] });
    render(<StatusBar onOpen={onOpen} onMessage={onMessage} />);
    more("Add a quick action");
    const kind = await screen.findByRole("combobox", { name: "When pressed" });
    expect(
      within(kind)
        .getAllByRole("option")
        .map((option) => option.textContent),
    ).toEqual(["Send a message", "Open a conversation", "Calendar", "For you", "App settings"]);
    fireEvent.change(kind, { target: { value: "channel" } });
    expect(screen.getByRole("combobox", { name: "Whose conversation" })).toBeTruthy();
  });

  it("draws a place once when a quick action already opens it", () => {
    seed([calendar]);
    render(<StatusBar onOpen={onOpen} onMessage={onMessage} />);
    expect(screen.getAllByRole("button", { name: "Calendar" })).toHaveLength(1);
    const places = screen.getByRole("navigation", { name: "Places" });
    expect(within(places).queryByRole("button", { name: "Calendar" })).toBeNull();
    expect(within(places).getByRole("button", { name: "For you" })).toBeTruthy();
  });

  it("runs each kind of button, and says who asked for an agent's", async () => {
    seed([brief, calendar]);
    render(<StatusBar onOpen={onOpen} onMessage={onMessage} />);
    const button = screen.getByRole("button", { name: "Morning brief" });
    expect(button.title).toBe(
      "Sends Scout: “Give me the morning brief.”. Added by Scout, with your approval.",
    );
    fireEvent.click(button);
    await waitFor(() => expect(onMessage).toHaveBeenCalledWith("a1", "Give me the morning brief."));
    await waitFor(() =>
      expect((screen.getByRole("button", { name: "Calendar" }) as HTMLButtonElement).disabled).toBe(
        false,
      ),
    );
    fireEvent.click(screen.getByRole("button", { name: "Calendar" }));
    expect(onOpen).toHaveBeenCalledWith({ kind: "calendar" });
    expect(screen.getByRole("button", { name: "Calendar" }).title).toBe("Opens the calendar");
  });

  it("keeps editing independent while a message runs and permits another after failure", async () => {
    seed([brief, calendar]);
    let reject!: (reason: Error) => void;
    onMessage.mockReturnValueOnce(
      new Promise<void>((_, fail) => {
        reject = fail;
      }),
    );
    render(<StatusBar onOpen={onOpen} onMessage={onMessage} />);
    fireEvent.click(screen.getByRole("button", { name: "Morning brief" }));
    expect(
      (screen.getByRole("button", { name: "Morning brief" }) as HTMLButtonElement).disabled,
    ).toBe(true);
    expect((screen.getByRole("button", { name: "Calendar" }) as HTMLButtonElement).disabled).toBe(
      true,
    );
    more("Edit quick actions");
    expect(screen.getByRole("button", { name: "Remove Morning brief" })).toBeTruthy();
    await act(async () => reject(new Error("Send failed")));
    expect(screen.getByRole("alert").textContent).toContain("Send failed");
    fireEvent.click(screen.getByRole("button", { name: "Morning brief" }));
    await waitFor(() =>
      expect(
        (screen.getByRole("button", { name: "Morning brief" }) as HTMLButtonElement).disabled,
      ).toBe(false),
    );
    expect(onMessage).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByRole("button", { name: "Done" })).toBeTruthy();
  });

  it("always shows the host pill in the foot, and its popover says how the host is", () => {
    seed([]);
    render(<StatusBar onOpen={onOpen} onMessage={onMessage} />);
    const pill = screen.getByRole("button", { name: "This Mac · healthy" });
    expect(pill.getAttribute("aria-expanded")).toBe("false");
    expect(pill.querySelector(".host-dot")?.getAttribute("data-health")).toBe("healthy");
    expect(screen.queryByRole("dialog", { name: "Host" })).toBeNull();
    fireEvent.click(pill);
    const pop = screen.getByRole("dialog", { name: "Host" });
    expect(pill.getAttribute("aria-expanded")).toBe("true");
    expect(within(pop).getByText("Healthy")).toBeTruthy();
    expect(within(pop).getByText("Last heard").nextSibling?.textContent).toBe("Live now");
    expect(within(pop).getByText("/health").nextSibling?.textContent).toBe("ok");
    expect(within(pop).getByText("Version").nextSibling?.textContent).toBe("0.1.0");
    expect(within(pop).getByText("Build").nextSibling?.textContent).toBe("aaaaaaa");
    fireEvent.click(within(pop).getByRole("button", { name: "Switch host…" }));
    expect(onOpen).toHaveBeenCalledWith({ kind: "settings", section: "workspace" });
    expect(screen.queryByRole("dialog", { name: "Host" })).toBeNull();
  });

  it("closes the host popover on Escape and on a click outside it", () => {
    seed([]);
    render(<StatusBar onOpen={onOpen} onMessage={onMessage} />);
    const pill = screen.getByRole("button", { name: "This Mac · healthy" });
    fireEvent.click(pill);
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Host" })).toBeNull();
    fireEvent.click(pill);
    fireEvent.pointerDown(document.body);
    expect(screen.queryByRole("dialog", { name: "Host" })).toBeNull();
  });

  it("flags an app older than the host on the pill, in amber", () => {
    seed([]);
    host.version = "0.2.0";
    render(<StatusBar onOpen={onOpen} onMessage={onMessage} />);
    const behind = screen.getByRole("button", { name: "This Mac · app older" });
    expect(behind.hasAttribute("data-drift")).toBe(true);
    expect(behind.getAttribute("data-health")).toBe("drift");
    expect(behind.title).toContain("Update this app");
  });

  it("says which build a host on the same version is, without a hover", () => {
    seed([]);
    host.build = "a".repeat(40);
    const { rerender } = render(<StatusBar onOpen={onOpen} onMessage={onMessage} />);
    expect(screen.getByRole("button", { name: /^This Mac/ }).textContent).toBe(
      "This Mac · healthy",
    );
    host.build = "c15bd9a".padEnd(40, "0");
    rerender(<StatusBar onOpen={onOpen} onMessage={onMessage} />);
    const other = screen.getByRole("button", { name: /^This Mac/ });
    expect(other.textContent).toBe("This Mac · other build");
    expect(other.hasAttribute("data-drift")).toBe(true);
    expect(other.title).toBe(
      "This Mac runs Guaca 0.1.0, a different build from this app. Open Host settings to see which.",
    );
  });

  it("says the host is unreachable, with when it was last heard, once the link drops", () => {
    seed([]);
    const heard = new Date(2026, 11, 6, 9, 38).getTime();
    useStore.setState({ link: "down", lastHeard: heard });
    render(<StatusBar onOpen={onOpen} onMessage={onMessage} />);
    const clock = new Date(heard).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    const pill = screen.getByRole("button", { name: `This Mac · last heard ${clock}` });
    expect(pill.getAttribute("data-health")).toBe("unreachable");
    expect(pill.hasAttribute("data-stale")).toBe(true);
    fireEvent.click(pill);
    const pop = screen.getByRole("dialog", { name: "Host" });
    expect(within(pop).getByText("Unreachable")).toBeTruthy();
    expect(within(pop).getByText("/health").nextSibling?.textContent).toBe("no answer");
    useStore.setState({ link: "up", lastHeard: null });
  });

  it("offers a quick action while there is nothing on it, and no sentence about pinning", () => {
    seed([]);
    render(<StatusBar onOpen={onOpen} onMessage={onMessage} />);
    expect(screen.queryByText(/A kept page can be pinned here/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "More" }));
    expect(screen.getByRole("menuitem", { name: "Add a quick action" })).toBeTruthy();
  });

  it("stops naming them once one of the operator's own is there", () => {
    seed([calendar]);
    render(<StatusBar onOpen={onOpen} onMessage={onMessage} />);
    expect(screen.queryByText(/A kept page can be pinned here/)).toBeNull();
    expect(screen.getByRole("button", { name: "Calendar" })).toBeTruthy();
  });

  it("adds the operator's own button, and takes one off in edit mode", async () => {
    const before = seed([calendar]);
    addQuickAction.mockResolvedValue({ ...before, quickActions: [calendar, brief] });
    removeQuickAction.mockResolvedValue({ ...before, quickActions: [] });
    render(<StatusBar onOpen={onOpen} onMessage={onMessage} />);
    more("Edit quick actions");
    fireEvent.change(screen.getByLabelText("Label"), { target: { value: "Brief" } });
    fireEvent.change(screen.getByLabelText("To"), { target: { value: "a2" } });
    fireEvent.change(screen.getByLabelText("Message"), { target: { value: "Brief me." } });
    fireEvent.click(screen.getByRole("button", { name: "Add to the sidebar" }));
    await waitFor(() =>
      expect(addQuickAction).toHaveBeenCalledWith("Brief", {
        kind: "message",
        agentId: "a2",
        text: "Brief me.",
      }),
    );
    await screen.findByRole("button", { name: "Morning brief" });
    fireEvent.click(screen.getByRole("button", { name: "Remove Calendar" }));
    await waitFor(() => expect(removeQuickAction).toHaveBeenCalledWith("q2"));
  });

  it("offers to add one when there are none, and says why a send failed", async () => {
    seed([brief]);
    onMessage.mockRejectedValue({ kind: "unreachable", message: "the host is down" });
    render(<StatusBar onOpen={onOpen} onMessage={onMessage} />);
    fireEvent.click(screen.getByRole("button", { name: "Morning brief" }));
    expect((await screen.findByRole("alert")).textContent).toBe("the host is down");
    act(() => useStore.setState({ settings: { quickActions: [] } as unknown as Settings }));
    fireEvent.click(screen.getByRole("button", { name: "More" }));
    expect(await screen.findByRole("menuitem", { name: "Add a quick action" })).toBeTruthy();
  });
});

describe("a pinned page", () => {
  const onOpen = vi.fn();
  const onMessage = vi.fn<(agentId: string, text: string) => Promise<void>>();
  beforeEach(() => {
    vi.clearAllMocks();
    useStore.setState({ artifactsOpen: null });
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("takes the invitation off the bar once a page is on it", async () => {
    seed([], [pin()]);
    artifactCondensed.mockResolvedValue({ artifact: page(), page: "<b>3 open</b>" });
    const { container } = render(<StatusBar onOpen={onOpen} onMessage={onMessage} />);
    await waitFor(() => expect(container.querySelector("iframe.widget__frame")).toBeTruthy());
    expect(screen.queryByText(/A kept page can be pinned here/)).toBeNull();
  });

  it("is drawn from its condensed view, in the bar's look, and a click opens the page", async () => {
    seed([], [pin({ width: "wide" })]);
    artifactCondensed.mockResolvedValue({ artifact: page(), page: "<b>3 open</b>" });
    const { container } = render(<StatusBar onOpen={onOpen} onMessage={onMessage} />);

    const frame = await waitFor(() => {
      const found = container.querySelector("iframe.widget__frame");
      if (!found) throw new Error("no frame yet");
      return found;
    });
    expect(frame.getAttribute("sandbox")).toBe("allow-scripts");
    expect(container.querySelector(".widget")?.getAttribute("data-width")).toBe("wide");
    const framed = frameArtifact.mock.calls[0]?.[0] ?? "";
    expect(framed.endsWith("<b>3 open</b>")).toBe(true);
    expect(framed).toContain("--guaca-text:");

    fireEvent.click(screen.getByRole("button", { name: "Open Open PRs" }));
    expect(useStore.getState().artifactsOpen).toEqual({ id: "art-1" });
    expect(artifactData).not.toHaveBeenCalled();
  });

  it("reads on the pin's clock once its reads are allowed, and only while the window shows", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval", "Date"] });
    seed([], [pin({ everyMinutes: 5 })]);
    artifactCondensed.mockResolvedValue({
      artifact: page({
        sources: [{ name: "prs", tool: "github__list_pull_requests", arguments: {} }],
        sourcesAllowed: true,
      }),
      page: "<b id=n></b>",
    });
    artifactData.mockResolvedValue(reads);
    const { unmount } = render(<StatusBar onOpen={onOpen} onMessage={onMessage} />);
    await waitFor(() => expect(artifactData).toHaveBeenCalledTimes(1));

    await act(async () => vi.advanceTimersByTime(5 * 60_000));
    expect(artifactData).toHaveBeenCalledTimes(2);

    const hidden = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    await act(async () => vi.advanceTimersByTime(5 * 60_000));
    expect(artifactData).toHaveBeenCalledTimes(2);
    hidden.mockReturnValue("visible");
    await act(async () => document.dispatchEvent(new Event("visibilitychange")));
    expect(artifactData).toHaveBeenCalledTimes(3);
    unmount();
    await act(async () => {
      vi.advanceTimersByTime(5 * 60_000);
      document.dispatchEvent(new Event("visibilitychange"));
    });
    expect(artifactData).toHaveBeenCalledTimes(3);
    hidden.mockRestore();
  });

  it("asks once for reads nobody allowed, so the page can say so, and not again", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval", "Date"] });
    seed([], [pin()]);
    artifactCondensed.mockResolvedValue({
      artifact: page({
        sources: [{ name: "prs", tool: "github__list_pull_requests", arguments: {} }],
      }),
      page: "<b></b>",
    });
    render(<StatusBar onOpen={onOpen} onMessage={onMessage} />);
    await waitFor(() => expect(artifactData).toHaveBeenCalledTimes(1));
    await act(async () => vi.advanceTimersByTime(60 * 60_000));
    expect(artifactData).toHaveBeenCalledTimes(1);
  });

  it("delivers one refusal when a hidden unapproved widget becomes visible", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval", "Date"] });
    const visibility = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    seed([], [pin()]);
    artifactCondensed.mockResolvedValue({
      artifact: page({
        sources: [{ name: "prs", tool: "github__list_pull_requests", arguments: {} }],
      }),
      page: "<b></b>",
    });
    const refusal = [{ name: "prs", data: null, text: null, error: "not allowed" }];
    artifactData.mockResolvedValue(refusal);
    const { container, unmount } = render(<StatusBar onOpen={onOpen} onMessage={onMessage} />);
    const frame = await waitFor(() => {
      const found = container.querySelector("iframe.widget__frame") as HTMLIFrameElement | null;
      if (!found) throw new Error("no frame yet");
      return found;
    });
    const post = vi.spyOn(frame.contentWindow as Window, "postMessage");
    fireEvent.load(frame);
    expect(artifactData).not.toHaveBeenCalled();
    visibility.mockReturnValue("visible");
    await act(async () => document.dispatchEvent(new Event("visibilitychange")));
    expect(artifactData).toHaveBeenCalledTimes(1);
    expect(post).toHaveBeenCalledWith(
      { guaca: "artifact-data", data: { prs: { data: null, text: null, error: "not allowed" } } },
      "*",
    );
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
      vi.advanceTimersByTime(60 * 60_000);
    });
    expect(artifactData).toHaveBeenCalledTimes(1);
    unmount();
    visibility.mockRestore();
  });

  it("transitions refusal reads only once and never revives a disposed read", () => {
    for (const kind of ["waiting", "sent", "disposed"] as const) {
      expect(refusalRead({ kind }, "visible").kind).toBe(kind === "waiting" ? "sent" : kind);
      expect(refusalRead({ kind }, "dispose").kind).toBe("disposed");
    }
  });

  it("removes a hidden widget's visibility retry on unmount", async () => {
    const visibility = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    seed([], [pin()]);
    artifactCondensed.mockResolvedValue({
      artifact: page({
        sources: [{ name: "prs", tool: "github__list_pull_requests", arguments: {} }],
      }),
      page: null,
    });
    const { unmount } = render(<StatusBar onOpen={onOpen} onMessage={onMessage} />);
    await screen.findByText("Open PRs");
    unmount();
    visibility.mockReturnValue("visible");
    document.dispatchEvent(new Event("visibilitychange"));
    expect(artifactData).not.toHaveBeenCalled();
    visibility.mockRestore();
  });

  it("holds its place with its title when this version has no condensed view", async () => {
    seed([], [pin()]);
    artifactCondensed.mockResolvedValue({ artifact: page({ condensed: false }), page: null });
    const { container } = render(<StatusBar onOpen={onOpen} onMessage={onMessage} />);
    expect(await screen.findByText("Open PRs")).toBeTruthy();
    expect(container.querySelector("iframe")).toBeNull();
    expect(frameArtifact).not.toHaveBeenCalled();
  });

  it("comes off the bar in edit mode", async () => {
    const before = seed([], [pin()]);
    artifactCondensed.mockResolvedValue({ artifact: page(), page: "<b>3</b>" });
    unpinArtifact.mockResolvedValue({ ...before, widgets: [] });
    render(<StatusBar onOpen={onOpen} onMessage={onMessage} />);
    more("Edit quick actions");
    fireEvent.click(await screen.findByRole("button", { name: "Unpin Open PRs" }));
    await waitFor(() => expect(unpinArtifact).toHaveBeenCalledWith("art-1"));
    await waitFor(() => expect(screen.queryByRole("toolbar", { name: "Pinned pages" })).toBeNull());
  });
});
