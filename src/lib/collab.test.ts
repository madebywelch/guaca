import { beforeEach, describe, expect, it } from "vitest";
import {
  collabStatus,
  gist,
  handoffGist,
  handoffSteps,
  latestChanges,
  markerLine,
  participants,
  previewOf,
  recordedChanges,
  SHOWN_CHANGES,
  stripLabel,
  useCollab,
} from "./collab";
import type { Seen } from "./handoff";
import { taskMaps } from "./taskMap";
import type { Envelope } from "./types";

const person = { kind: "human" } as const;
const dara = { kind: "agent", id: "dara" } as const;
const pip = { kind: "agent", id: "pip" } as const;
const marlow = { kind: "agent", id: "marlow" } as const;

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

const idle: Seen = { activity: {}, activeRun: {}, writing: new Set() };
const names: Record<string, string> = { dara: "Dara", pip: "Pip", marlow: "Marlow" };
const nameOf = (id: string) => names[id] ?? "An agent";

const brief = message(1_000, person, dara, "Why does /health hang after a cold start?");
const asked = message(2_000, dara, pip, "Time the cold start before and after the change.");
const answered = message(
  44_000,
  pip,
  dara,
  "Warm-up blocked the health route; it answers in 12 ms once warm-up moves off the request path.",
  "courtesy",
);

describe("the Collaboration pane's hand-off chain", () => {
  it("reads a finished hand-off as done, with the time it took and what came back", () => {
    const [map] = taskMaps("dara", [brief, asked, answered], [], new Set());
    if (!map) throw new Error("no map");
    const [step] = handoffSteps(map, idle, 50_000);
    expect(step).toMatchObject({
      agentId: "pip",
      from: "dara",
      state: { kind: "answered", took: 42_000 },
      word: "answered in 42s",
      took: 42_000,
    });
    expect(step?.summary).toContain("Warm-up blocked the health route");
    expect(collabStatus(map, 50_000)).toEqual({ word: "Done", span: 43_000 });
    expect(markerLine(map, nameOf, 50_000)).toBe("Dara → Pip · 43s");
  });

  it("reads a hand-off still running as live, and the colleague as working while its turn runs", () => {
    const [map] = taskMaps("dara", [brief, asked], [], new Set(["run"]));
    if (!map) throw new Error("no map");
    const seen: Seen = {
      activity: { pip: { state: "thinking" } as Seen["activity"][string] },
      activeRun: { pip: "run" },
      writing: new Set(),
    };
    const [step] = handoffSteps(map, seen, 12_000);
    expect(step?.state.kind).toBe("working");
    expect(step?.word).toBe("working, 10s");
    expect(step?.summary).toBe("Time the cold start before and after the change.");
    expect(collabStatus(map, 12_000)).toEqual({ word: "Live", span: 11_000 });
  });

  it("marks a colleague whose call failed as failed rather than answered", () => {
    const failure: Envelope = {
      ...message(3_000, { kind: "system" }, pip, ""),
      parts: [{ type: "notice", kind: "upstreamError", text: "Pip could not reply." }],
      cause: asked.id,
    };
    const [map] = taskMaps("dara", [brief, asked, failure], [], new Set());
    if (!map) throw new Error("no map");
    const [step] = handoffSteps(map, idle, 4_000);
    expect(step?.state.kind).toBe("failed");
    expect(step?.word).toBe("failed");
    expect(collabStatus(map, 4_000).word).toBe("Failed");
  });

  it("lists the lead first, then each colleague asked and each colleague they asked", () => {
    const onward = message(3_000, pip, marlow, "Review the change.");
    const [map] = taskMaps("dara", [brief, asked, onward, answered], [], new Set());
    expect(participants("dara", map, idle, 50_000)).toEqual([
      { id: "dara", role: "Lead" },
      { id: "pip", role: "Answered" },
      { id: "marlow", role: "Asked" },
    ]);
    expect(participants("dara", undefined, idle, 0)).toEqual([{ id: "dara", role: "Lead" }]);
  });

  it("cuts a long summary at a word, with an ellipsis", () => {
    expect(gist("one two three four", 9)).toBe("one two…");
    expect(gist("  short   line ")).toBe("short line");
  });

  it("reads a reply written in markdown as one plain line", () => {
    expect(
      gist(
        "## Cold start\n\n- **Phone** first paint `1.1s` -> 3.8s\n- See [the trace](https://x.test/t) for update_memory and write_document",
        200,
      ),
    ).toBe(
      "Cold start Phone first paint 1.1s -> 3.8s See the trace for update_memory and write_document",
    );
    expect(gist("```ts\nconst a = 1;\n```\n> _quoted_ and 2 * 3 * 4")).toBe(
      "const a = 1; quoted and 2 * 3 * 4",
    );
  });

  it("sums a hand-off up from its newest reply, or from what failed", () => {
    const [map] = taskMaps("dara", [brief, asked, answered], [], new Set());
    if (!map) throw new Error("no map");
    expect(handoffGist(map)).toBe(
      "Warm-up blocked the health route; it answers in 12 ms once warm-up…",
    );
    expect(stripLabel(map, nameOf, 50_000)).toBe(
      `Hand-off done, 1 of 1 answered: Dara → Pip · 43s. ${handoffGist(map)}`,
    );
    const [silent] = taskMaps("dara", [brief, asked], [], new Set());
    if (!silent) throw new Error("no map");
    expect(handoffGist(silent)).toBe("");
    expect(stripLabel(silent, nameOf, 50_000)).toBe(
      "Hand-off ended, 0 of 1 answered: Dara → Pip · 0s",
    );
  });
});

describe("the changes a conversation keeps", () => {
  const record = (createdAt: number, part: Envelope["parts"][number]): Envelope => ({
    ...message(createdAt, pip, { kind: "system" }, ""),
    id: `activity:${createdAt}`,
    parts: [part],
  });
  const rewrite = record(10, {
    type: "toolCall",
    name: "write_document",
    arguments: { name: "plan.md", content: "a\nc" },
    outcome: { status: "ok", summary: "wrote plan.md" },
    replaced: "a\nb",
  });

  it("reads only recorded tool calls that changed something, once per record", () => {
    const read = record(5, {
      type: "toolCall",
      name: "read_file",
      arguments: { name: "plan.md" },
      outcome: { status: "ok", summary: "read" },
    });
    const said = { ...rewrite, id: "said", to: dara };
    const changes = recordedChanges([read, rewrite, rewrite, said]);
    expect(changes.map((one) => [one.agentId, one.title, one.at])).toEqual([
      ["pip", "Wrote plan.md", 10],
    ]);
  });

  it("puts the newest first, drops a live copy of a recorded one and keeps the most recent few", () => {
    const [recorded] = recordedChanges([rewrite]);
    if (!recorded) throw new Error("no change");
    const later = Array.from({ length: SHOWN_CHANGES }, (_, at) => ({
      ...recorded,
      key: `live-${at}`,
      title: `Wrote ${at}.md`,
      at: 20 + at,
    }));
    const kept = latestChanges([recorded], [{ ...recorded, key: "live", at: 11 }, ...later]);
    expect(kept).toHaveLength(SHOWN_CHANGES);
    expect(kept[0]?.title).toBe(`Wrote ${SHOWN_CHANGES - 1}.md`);
    expect(kept.some((one) => one.key === "live")).toBe(false);
    expect(latestChanges([recorded], [{ ...recorded, key: "live", at: 11 }])).toEqual([recorded]);
  });
});

describe("a conversation's preview line", () => {
  it("is the newest message with words, prefixed with who said it", () => {
    const tool: Envelope = { ...message(5, dara, person, ""), parts: [] };
    expect(previewOf([brief, tool], "dara", (id) => names[id])?.text).toBe(
      "You: Why does /health hang after a cold start?",
    );
    expect(previewOf([brief, answered], "dara", (id) => names[id])).toEqual({
      text: `Pip: ${answered.parts[0]?.type === "text" ? answered.parts[0].text : ""}`,
      at: 44_000,
    });
    expect(previewOf([asked], "dara", (id) => names[id])?.text).toBe(
      "Time the cold start before and after the change.",
    );
  });

  it("is nothing when the conversation has no messages, or only notices", () => {
    const notice: Envelope = {
      ...message(3, { kind: "system" }, dara, "A notice"),
    };
    expect(previewOf(undefined, "dara", () => undefined)).toBeNull();
    expect(previewOf([], "dara", () => undefined)).toBeNull();
    expect(previewOf([notice], "dara", () => undefined)).toBeNull();
  });
});

describe("whether the Collaboration pane is open", () => {
  beforeEach(() => {
    localStorage.clear();
    useCollab.setState({ open: true, peek: false, focus: 0 });
  });

  it("remembers a wide window's choice, and keeps a narrow window's to this visit", () => {
    useCollab.getState().setOpen(false, true);
    expect(useCollab.getState().open).toBe(false);
    expect(localStorage.getItem("guaca.collaboration")).toBe("closed");
    useCollab.getState().setOpen(true, false);
    expect(useCollab.getState()).toMatchObject({ open: false, peek: true });
    expect(localStorage.getItem("guaca.collaboration")).toBe("closed");
  });

  it("opens and asks for focus when a hand-off marker reveals it", () => {
    useCollab.getState().setOpen(false, true);
    useCollab.getState().reveal(true);
    expect(useCollab.getState()).toMatchObject({ open: true, focus: 1 });
    useCollab.getState().reveal(true);
    expect(useCollab.getState().focus).toBe(2);
  });
});
