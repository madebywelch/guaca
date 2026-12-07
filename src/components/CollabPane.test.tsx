import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useCollab } from "../lib/collab";
import { useStore } from "../lib/store";
import { taskMaps } from "../lib/taskMap";
import type { Artifact, Envelope, ToolCallPart } from "../lib/types";
import { anAgent } from "../test-fixtures";

const artifacts = vi.hoisted(() => vi.fn<(group?: string | null) => Promise<Artifact[]>>());
vi.mock("../lib/ipc", () => ({
  api: { artifacts: (group?: string | null) => artifacts(group) },
}));

import { CollabPane } from "./CollabPane";
import { TaskMapCard } from "./TaskMap";
import { CollabToggle } from "./TopBar";

const person = { kind: "human" } as const;
const dara = { kind: "agent", id: "dara" } as const;
const pip = { kind: "agent", id: "pip" } as const;

function message(
  createdAt: number,
  from: Envelope["from"],
  to: Envelope["to"],
  text: string,
  intent: Envelope["intent"] = "work",
): Envelope {
  return {
    id: `run:${createdAt}`,
    runId: "run",
    channelId: "dara",
    from,
    to,
    parts: [{ type: "text", text }],
    trust: "operator",
    hop: 0,
    expectsReply: intent === "work",
    intent,
    cause: null,
    createdAt,
  };
}

const run = [
  message(1_000, person, dara, "Why does /health hang after a cold start?"),
  message(2_000, dara, pip, "Time the cold start."),
  message(44_000, pip, dara, "Warm-up blocked the health route.", "courtesy"),
];
const maps = taskMaps("dara", run, [], new Set());
const lookups = {
  byId: (id: string) => useStore.getState().agents.find((agent) => agent.id === id),
  byName: () => undefined,
};

function artifact(id: string, owner: string, title: string): Artifact {
  return {
    id,
    groupId: "00000000-0000-4000-8000-000000000001",
    owner: { id: owner, name: owner === "pip" ? "Pip" : "Wren", gone: false },
    title,
    version: 1,
    editedBy: { kind: "agent", id: owner } as Artifact["editedBy"],
    createdAt: 1,
    updatedAt: 2,
    sources: [],
    sourcesAllowed: false,
    condensed: false,
  };
}

beforeEach(() => {
  localStorage.clear();
  useStore.setState({
    agents: [
      anAgent("dara", { name: "Dara" }),
      anAgent("pip", { name: "Pip" }),
      anAgent("wren", { name: "Wren" }),
    ],
    activity: {},
    activeRun: {},
    streams: {},
    trail: {},
    pending: [],
    stuck: [],
    link: "up",
  });
  useCollab.setState({ open: true, peek: false, focus: 0, channel: "dara", maps });
  artifacts.mockReset();
  artifacts.mockResolvedValue([]);
});

describe("the Collaboration pane", () => {
  it("chains the hand-off with who handed to whom, its state and what came back", async () => {
    render(<CollabPane channel="dara" wide />);
    const pane = screen.getByRole("complementary", { name: "Collaboration" });
    expect(within(pane).getByText("Done")).toBeTruthy();
    expect(within(pane).getByText("43s")).toBeTruthy();
    const step = pane.querySelector(".collab__step");
    if (!step) throw new Error("no step");
    expect(step.textContent).toContain("1. Dara → Pip");
    expect(step.textContent).toContain("answered in 42s");
    expect(step.textContent).toContain("Warm-up blocked the health route.");
    expect(within(pane).getByText("1 step")).toBeTruthy();
    expect(within(pane).getByText("No file changes yet.")).toBeTruthy();
    await act(async () => {});
    expect(within(pane).getByText("Nothing made yet.")).toBeTruthy();
    const people = within(pane)
      .getAllByRole("listitem")
      .filter((one) => one.matches(".collab__person"));
    expect(people.map((one) => one.textContent)).toEqual(["DaraLead", "PipAnswered"]);
  });

  it("holds no host information, whatever state the host is in", async () => {
    useStore.setState({ link: "down", lastHeard: Date.now() });
    const { container } = render(<CollabPane channel="dara" wide />);
    await act(async () => {});
    const text = container.textContent ?? "";
    for (const word of [
      "Host",
      "host",
      "healthy",
      "Ring0",
      "This Mac",
      "/health",
      "Last heard",
      "Switch",
    ]) {
      expect(text, word).not.toContain(word);
    }
    expect(
      container.querySelector(".host-dot, .host-pill, .host-pop, .statusbar__host"),
    ).toBeNull();
    useStore.setState({ link: "up", lastHeard: null });
  });

  it("shows a file a participant changed as a diff, and the artifacts they made", async () => {
    const done: ToolCallPart = {
      type: "toolCall",
      name: "notebook",
      arguments: { action: "append", path: "serve.rs", content: "one\nthree\n" },
      outcome: { status: "ok", summary: "Added." },
      replaced: "one\ntwo\n",
    };
    useStore.setState({
      trail: {
        pip: [{ callId: "edit", name: "notebook", arguments: done.arguments, done, startedAt: 1 }],
      },
    });
    artifacts.mockResolvedValue([
      artifact("a1", "pip", "Cold start timings"),
      artifact("a2", "wren", "Somebody else's page"),
    ]);
    render(<CollabPane channel="dara" wide />);
    expect(await screen.findByRole("button", { name: /Cold start timings/ })).toBeTruthy();
    expect(screen.queryByText("Somebody else's page")).toBeNull();
    const change = document.querySelector(".collab__change");
    expect(change?.querySelector("summary")?.textContent).toMatch(
      /^Added to serve\.rs in its notebook\+1-\d+$/,
    );
    expect(change?.querySelector(".diff")).not.toBeNull();
    expect(screen.getByText("1 file")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Cold start timings/ }));
    expect(useStore.getState().artifactsOpen).toEqual({ id: "a1" });
  });

  it("says so quietly when a conversation has no hand-offs, and lists only its own agent", async () => {
    useCollab.setState({ channel: "wren", maps: [] });
    render(<CollabPane channel="wren" wide />);
    await act(async () => {});
    expect(screen.getByText("No hand-offs in this conversation yet.")).toBeTruthy();
    expect(screen.queryByText("Done")).toBeNull();
    expect(screen.getByText("Lead")).toBeTruthy();
  });

  it("closes from its own button, and the toggle opens it again", () => {
    const { rerender } = render(
      <>
        <CollabToggle />
        <CollabPane channel="dara" wide />
      </>,
    );
    const toggle = screen.getByRole("button", { name: "Collaboration" });
    expect(toggle.getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(screen.getByRole("button", { name: "Close Collaboration" }));
    expect(useCollab.getState().open).toBe(false);
    rerender(<CollabToggle />);
    expect(toggle.getAttribute("aria-pressed")).toBe("false");
    fireEvent.click(toggle);
    expect(useCollab.getState().open).toBe(true);
  });

  it("takes the focus when a hand-off marker reveals it", () => {
    render(<CollabPane channel="dara" wide />);
    act(() => useCollab.getState().reveal(true));
    expect(document.activeElement).toBe(screen.getByRole("heading", { name: "Collaboration" }));
  });
});

describe("the hand-off marker in the conversation", () => {
  it("is one line naming who handed to whom and how long it took, and opens the pane", () => {
    const map = maps[0];
    if (!map) throw new Error("no map");
    const onCollab = vi.fn();
    render(
      <TaskMapCard
        map={map}
        lookups={lookups}
        delivered
        open={false}
        onToggle={vi.fn()}
        onCollab={onCollab}
      />,
    );
    const marker = screen.getByRole("button", { name: "Dara → Pip · 43s" });
    expect(marker.title).toBe("Show in Collaboration");
    fireEvent.click(marker);
    expect(onCollab).toHaveBeenCalledOnce();
    expect(screen.getByRole("button", { name: /Hand-off complete/ }).textContent).toContain(
      "1 of 1 answered",
    );
  });

  it("is not drawn while the hand-off is still running, nor where nothing can open the pane", () => {
    const [live] = taskMaps("dara", run.slice(0, 2), [], new Set(["run"]));
    if (!live || !maps[0]) throw new Error("no map");
    const { unmount } = render(
      <TaskMapCard
        map={live}
        lookups={lookups}
        open={false}
        onToggle={vi.fn()}
        onCollab={vi.fn()}
      />,
    );
    expect(document.querySelector(".handoff-marker")).toBeNull();
    unmount();
    render(
      <TaskMapCard map={maps[0]} lookups={lookups} delivered open={false} onToggle={vi.fn()} />,
    );
    expect(document.querySelector(".handoff-marker")).toBeNull();
  });
});
