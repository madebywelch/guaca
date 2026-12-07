import { useEffect, useState } from "react";
import { create } from "zustand";
import { type PeerState, peerState, type Seen, statusWord } from "./handoff";
import type { TaskBranch, TaskMap } from "./taskMap";
import { elapsed } from "./time";
import { type AgentId, type Envelope, plainText } from "./types";

export const COLLAB_WIDE = "(min-width: 64rem)";

const OPEN_KEY = "guaca.collaboration";

function readOpen(): boolean {
  try {
    return localStorage.getItem(OPEN_KEY) !== "closed";
  } catch {
    return true;
  }
}

function keepOpen(open: boolean) {
  try {
    localStorage.setItem(OPEN_KEY, open ? "open" : "closed");
  } catch {
    return;
  }
}

export interface CollabState {
  open: boolean;
  peek: boolean;
  focus: number;
  channel: AgentId | null;
  maps: readonly TaskMap[];
  shown: (wide: boolean) => boolean;
  setOpen: (open: boolean, wide: boolean) => void;
  reveal: (wide: boolean) => void;
  publish: (channel: AgentId, maps: readonly TaskMap[]) => void;
}

export const useCollab = create<CollabState>((set, get) => ({
  open: readOpen(),
  peek: false,
  focus: 0,
  channel: null,
  maps: [],
  shown: (wide) => (wide ? get().open : get().peek),
  setOpen(open, wide) {
    if (wide) {
      keepOpen(open);
      set({ open });
    } else set({ peek: open });
  },
  reveal(wide) {
    get().setOpen(true, wide);
    set((state) => ({ focus: state.focus + 1 }));
  },
  publish(channel, maps) {
    const current = get();
    if (current.channel === channel && current.maps === maps) return;
    set({ channel, maps });
  },
}));

export type StepState = PeerState | { kind: "failed" };

export interface HandoffStep {
  agentId: AgentId;
  from: AgentId;
  state: StepState;
  word: string;
  summary: string;
  took: number | null;
}

const SUMMARY_LENGTH = 90;

export function gist(text: string, limit = SUMMARY_LENGTH): string {
  const line = text.replace(/\s+/g, " ").trim();
  if (line.length <= limit) return line;
  const cut = line.slice(0, limit);
  const space = cut.lastIndexOf(" ");
  return `${(space > limit / 2 ? cut.slice(0, space) : cut).replace(/[\s,;:.]+$/, "")}…`;
}

function branchState(branch: TaskBranch, map: TaskMap, seen: Seen): StepState {
  if (branch.failed && !branch.reply) return { kind: "failed" };
  return peerState(
    {
      peer: { id: branch.agentId, name: "", color: "", avatar: "" },
      agentId: branch.agentId,
      sent: 1,
      received: branch.reply ? 1 : 0,
      gist: null,
      asked: null,
      askedAt: branch.asked.createdAt,
      answer: null,
      answeredAt: branch.reply?.createdAt ?? null,
    },
    map.runId,
    seen,
  );
}

export function stepWord(state: StepState, now: number): string {
  return state.kind === "failed" ? "failed" : statusWord(state, now);
}

export function handoffSteps(map: TaskMap, seen: Seen, now: number): HandoffStep[] {
  const lead = map.brief.to.kind === "agent" ? map.brief.to.id : "";
  return map.branches.map((branch) => {
    const state = branchState(branch, map, seen);
    const said: Envelope = branch.reply ?? branch.failed ?? branch.asked;
    return {
      agentId: branch.agentId,
      from: lead,
      state,
      word: stepWord(state, now),
      summary: gist(plainText(said)),
      took: state.kind === "answered" ? state.took : null,
    };
  });
}

export type CollabWord = "Live" | "Done" | "Failed" | "Ended" | "Waiting for you";

export function collabStatus(map: TaskMap, now: number): { word: CollabWord; span: number } {
  const replies = map.branches.flatMap((branch) => (branch.reply ? [branch.reply.createdAt] : []));
  const failed = map.branches.some((branch) => branch.failed && !branch.reply);
  const waiting = map.branches.some((branch) => branch.questions.length > 0);
  const started = map.brief.createdAt;
  if (map.inFlight) return { word: waiting ? "Waiting for you" : "Live", span: now - started };
  const last = replies.length ? Math.max(...replies) : started;
  const answered = replies.length === map.branches.length;
  return {
    word: answered ? "Done" : failed ? "Failed" : "Ended",
    span: Math.max(0, last - started),
  };
}

export interface Participant {
  id: AgentId;
  role: string;
}

export function participants(
  lead: AgentId,
  map: TaskMap | undefined,
  seen: Seen,
  now: number,
): Participant[] {
  const people: Participant[] = [{ id: lead, role: "Lead" }];
  if (!map) return people;
  for (const step of handoffSteps(map, seen, now)) {
    if (people.some((one) => one.id === step.agentId)) continue;
    people.push({ id: step.agentId, role: capital(roleWord(step.state)) });
  }
  for (const branch of map.branches) {
    for (const id of branch.delegatedTo) {
      if (!people.some((one) => one.id === id)) people.push({ id, role: "Asked" });
    }
  }
  return people;
}

function roleWord(state: StepState): string {
  if (state.kind === "answered") return "answered";
  if (state.kind === "failed") return "failed";
  if (state.kind === "queued") return "waiting its turn";
  if (state.kind === "waitingForYou") return "waiting for you";
  return state.kind;
}

function capital(word: string): string {
  return word.charAt(0).toUpperCase() + word.slice(1);
}

export function markerLine(map: TaskMap, nameOf: (id: AgentId) => string, now: number): string {
  const lead = map.brief.to.kind === "agent" ? nameOf(map.brief.to.id) : "";
  const names = map.branches.map((branch) => nameOf(branch.agentId));
  const shown =
    names.length > 2 ? `${names.slice(0, 2).join(", ")} +${names.length - 2}` : names.join(", ");
  const { span } = collabStatus(map, now);
  return `${lead} → ${shown} · ${elapsed(span, 0)}`;
}

export interface Preview {
  text: string;
  at: number;
}

export function previewOf(
  messages: readonly Envelope[] | undefined,
  agentId: AgentId,
  nameOf: (id: AgentId) => string | undefined,
): Preview | null {
  if (!messages) return null;
  for (let at = messages.length - 1; at >= 0; at--) {
    const message = messages[at];
    if (!message) continue;
    const text = plainText(message).replace(/\s+/g, " ").trim();
    if (!text) continue;
    const { from } = message;
    const who =
      from.kind === "human"
        ? "You: "
        : from.kind === "agent" && from.id !== agentId
          ? `${nameOf(from.id) ?? "An agent"}: `
          : "";
    if (from.kind === "system") continue;
    return { text: `${who}${text}`, at: message.createdAt };
  }
  return null;
}

export function useWide(query = COLLAB_WIDE): boolean {
  const [wide, setWide] = useState(() => window.matchMedia?.(query).matches ?? true);
  useEffect(() => {
    const media = window.matchMedia?.(query);
    if (!media) return;
    const read = () => setWide(media.matches);
    read();
    media.addEventListener("change", read);
    return () => media.removeEventListener("change", read);
  }, [query]);
  return wide;
}
