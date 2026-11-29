import { readdirSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

import { compact, money } from "../components/Spend";
import { HIREABLE } from "./cafeteria";
import { fieldDate } from "./calendar";
import { readableSize } from "./files";
import { LIMITS } from "./limits";
import { allows } from "./plugins";
import { groupNamed } from "./presence";
import { inferenceOf } from "./providers";
import { otherBuild } from "./releases";
import { eventSpec, humanGap, parseTrigger, repeats, titled } from "./routine";
import { attachedFiles, sendRecipients } from "./toolArgs";
import { readSpent, splitPluginTool, surfaceOf } from "./trail";
import {
  type AgentId,
  CATALOG,
  type Envelope,
  type Group,
  type GroupId,
  type Part,
  type PluginAccess,
  type Provider,
  plainText,
} from "./types";

const MIRRORS = resolve(__dirname, "mirrors");

interface Case<I, E> {
  input: I;
  expected: E;
}

type Check = (file: unknown) => void;

function each<I, E>(actual: (input: I) => E): Check {
  return (file) => {
    for (const { input, expected } of file as Case<I, E>[]) {
      expect(actual(input), JSON.stringify(input)).toEqual(expected);
    }
  };
}

const AGENT: AgentId = "00000000-0000-4000-8000-000000000001";

const ENVELOPE: Envelope = {
  id: "00000000-0000-4000-8000-000000000010",
  runId: "00000000-0000-4000-8000-000000000011",
  channelId: AGENT,
  from: { kind: "human" },
  to: { kind: "agent", id: AGENT },
  parts: [],
  trust: "operator",
  hop: 0,
  expectsReply: true,
  intent: "work",
  cause: null,
  createdAt: 0,
};

interface OperatorMirror {
  state: {
    operatorApi: 1;
    groups: { id: string; name: string }[];
    agents: {
      id: string;
      groupId: string;
      name: string;
      status: "idle" | "working" | "waiting" | "paused";
    }[];
    asks: { id: string; conversationId: string | null; choices: string[]; updatedAt: number }[];
    unseenResults: { runId: string; status: string }[];
    cursor: number;
  };
  say: { key: string; conversationId: string; agentId: string; text: string };
  said: { messageId: string; runId: string };
  answer: { askId: string; updatedAt: number; response: { kind: "choice"; index: number } };
  answerText: { response: { kind: "text"; text: string } };
  stop: { runId: string };
  answers: ("accepted" | "alreadyAnswered" | "lapsed" | "changed")[];
  stopped: boolean;
  markedSeen: string[];
  seen: { runIds: string[] };
  feed: {
    status: "events";
    cursor: number;
    events: { seq: number; kind: "ask" | "reply" | "notify" }[];
  };
  expired: { status: "expired"; cursor: number };
}

const CHECKS: Record<string, Check> = {
  builds: each(([a, b]: [string, string]) => otherBuild(a, b)),
  compact: each(compact),
  "crew-name": each(({ groups, group }: { groups: Pick<Group, "id" | "name">[]; group: GroupId }) =>
    groupNamed(groups, group),
  ),
  constants: (file) => {
    expect((file as { catalog: string[] }).catalog).toEqual([...CATALOG]);
  },
  credentials: (file) => {
    for (const { input, expected } of file as Case<
      { summary: string },
      { written: string; spent: string[] }
    >[]) {
      expect(readSpent(expected.written)).toEqual({ spent: expected.spent, rest: input.summary });
    }
  },
  "event-spec": each(({ service, topic }: { service: string; topic: string }) =>
    eventSpec(service, topic),
  ),
  hireable: (file) => {
    expect(HIREABLE).toEqual(file);
  },
  "human-gap": each(humanGap),
  inference: each(
    ({
      group,
      workspace,
    }: {
      group: { provider: Provider | null; apiKeySet: boolean } | null;
      workspace: { provider: Provider; apiKeySet: boolean };
    }) =>
      inferenceOf(
        group === null
          ? undefined
          : { inference: { provider: group.provider }, apiKeySet: group.apiKeySet },
        workspace,
      ),
  ),
  limits: (file) => {
    expect(LIMITS.map(({ key, min, max }) => ({ input: key, expected: { min, max } }))).toEqual(
      file,
    );
  },
  money: each(money),
  "occasion-field": each(
    ({ date: [year, month, day], time }: { date: number[]; time: number[] | null }) =>
      fieldDate({
        startsAt: new Date(
          year ?? 0,
          (month ?? 1) - 1,
          day,
          time?.[0] ?? 0,
          time?.[1] ?? 0,
        ).getTime(),
        allDay: time === null,
      }),
  ),
  operator: (file) => {
    const sample = file as OperatorMirror;
    expect(sample.state.operatorApi).toBe(1);
    expect(sample.state.agents[0]).toEqual({
      id: sample.say.agentId,
      groupId: sample.state.groups[0]?.id,
      name: "Pip",
      status: "waiting",
    });
    expect(sample.state.asks[0]).toMatchObject({
      id: sample.answer.askId,
      conversationId: sample.say.conversationId,
      choices: ["Small", "Large"],
      updatedAt: sample.answer.updatedAt,
    });
    expect(sample.answer.response).toEqual({ kind: "choice", index: 0 });
    expect(sample.answerText.response).toEqual({ kind: "text", text: "Small please." });
    expect(sample.stop.runId).toBe(sample.said.runId);
    expect(sample.seen.runIds).toEqual([sample.said.runId]);
    expect(sample.answers).toEqual(["accepted", "alreadyAnswered", "lapsed", "changed"]);
    expect(sample.stopped).toBe(true);
    expect(sample.markedSeen).toEqual(sample.seen.runIds);
    expect(sample.feed.status).toBe("events");
    expect(sample.feed.events.map(({ seq, kind }) => [seq, kind])).toEqual([
      [1, "ask"],
      [2, "ask"],
      [3, "reply"],
      [4, "notify"],
    ]);
    expect(sample.feed.events[0]).toMatchObject({
      change: { status: "opened", ask: sample.state.asks[0] },
    });
    expect(sample.feed.events[1]).toMatchObject({
      change: { status: "closed", askId: sample.answer.askId },
    });
    expect(sample.feed.events[2]).toMatchObject({
      conversationId: sample.say.conversationId,
      cause: sample.said.messageId,
    });
    expect(sample.feed.events[3]).toMatchObject({
      inConversation: false,
      items: [{ runId: sample.said.runId, kind: "finished" }],
    });
    expect(sample.expired).toEqual({ status: "expired", cursor: sample.state.cursor });
    expect(sample.feed.cursor).toBe(sample.state.cursor);
    expect(sample.state.unseenResults[0]).toMatchObject({
      runId: sample.said.runId,
      status: "done",
    });
  },
  "plain-text": (file) => {
    for (const { input, expected, rust, web } of file as {
      input: Part[];
      expected?: string;
      rust?: string;
      web?: string;
    }[]) {
      const shared = expected !== undefined;
      expect(shared !== (rust !== undefined && web !== undefined), JSON.stringify(input)).toBe(
        true,
      );
      expect(plainText({ ...ENVELOPE, parts: input }), JSON.stringify(input)).toBe(
        shared ? expected : web,
      );
    }
  },
  "plugin-access": each(({ access, agent }: { access: PluginAccess; agent: AgentId }) =>
    allows(access, agent),
  ),
  "plugin-call": each(splitPluginTool),
  sizes: each(readableSize),
  titled: each(titled),
  "tool-names": each(({ tool, args }: { tool: string; args: unknown }) =>
    tool === "attach_file" ? attachedFiles(args) : sendRecipients(args),
  ),
  "tool-surfaces": each(surfaceOf),
  trigger: each((spec: string) => {
    const trigger = parseTrigger(spec);
    return trigger.kind === "unknown" ? null : { trigger, repeats: repeats(spec) };
  }),
};

describe("vectors shared with the Rust suite", () => {
  it("has a check here for every vector file, and a file for every check", () => {
    const files = readdirSync(MIRRORS)
      .filter((name) => name.endsWith(".json"))
      .map((name) => name.slice(0, -".json".length));
    expect(files.sort()).toEqual(Object.keys(CHECKS).sort());
  });

  for (const [name, check] of Object.entries(CHECKS)) {
    it(`holds every vector in ${name}.json`, () => {
      check(JSON.parse(readFileSync(resolve(MIRRORS, `${name}.json`), "utf8")));
    });
  }
});
