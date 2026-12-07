import { type ReactNode, useEffect, useLayoutEffect, useRef, useState } from "react";
import { AgentAvatar } from "../avatars/AgentAvatar";
import { type Preview, previewOf } from "../lib/collab";
import { dueQuestions } from "../lib/frame";
import { useShown } from "../lib/held";
import { api } from "../lib/ipc";
import { formatCombo, IS_MAC } from "../lib/keybinds";
import { newestByAgent } from "../lib/outcomes";
import { numbered } from "../lib/rail";
import { useStore } from "../lib/store";
import { clockLabel, midnight, useNow } from "../lib/time";
import { useTouchScreen } from "../lib/touch";
import type { AgentCard, AgentId } from "../lib/types";
import { Wordmark } from "./Brand";
import { SeasonGreeting, SeasonScene } from "./Seasonal";

const URGENT = new Set(["Has a question", "Needs attention", "Task failed", "Working", "Paused"]);

export function rowTime(at: number, now: number): string {
  const days = Math.round((midnight(now) - midnight(at)) / 86_400_000);
  if (days <= 0) return clockLabel(at);
  if (days < 7) return new Date(at).toLocaleDateString([], { weekday: "short" });
  return new Date(at).toLocaleDateString([], { day: "numeric", month: "short" });
}

const PREVIEW_READ = 8;

function usePreviews(agents: readonly AgentCard[]): Record<AgentId, Preview | null> {
  const messages = useStore((s) => s.messages);
  const lastActive = useStore((s) => s.lastActive);
  const [read, setRead] = useState<Record<AgentId, Preview | null>>({});
  const asked = useRef(new Map<AgentId, number>());
  const nameOf = (id: AgentId) => agents.find((agent) => agent.id === id)?.name;
  useEffect(() => {
    if (typeof api.channelMessages !== "function") return;
    for (const agent of agents) {
      const active = lastActive[agent.id];
      if (messages[agent.id] || active === undefined || asked.current.get(agent.id) === active)
        continue;
      asked.current.set(agent.id, active);
      const id = agent.id;
      const names = agents.map(({ id, name }) => [id, name] as const);
      void api.channelMessages(id, PREVIEW_READ).then(
        (found) =>
          setRead((held) => ({
            ...held,
            [id]: previewOf(found, id, (one) => names.find(([key]) => key === one)?.[1]),
          })),
        () => asked.current.delete(id),
      );
    }
  }, [agents, messages, lastActive]);
  const shown: Record<AgentId, Preview | null> = {};
  for (const agent of agents) {
    const loaded = messages[agent.id];
    shown[agent.id] = loaded ? previewOf(loaded, agent.id, nameOf) : (read[agent.id] ?? null);
  }
  return shown;
}

export function ConversationRoster({
  onOpen,
  foot,
}: {
  onOpen: (agentId: AgentId) => void;
  foot: ReactNode;
}) {
  const now = useNow(30_000);
  const holding = useModifierHeld();
  const touch = useTouchScreen();
  const agents = useStore((s) => s.agents);
  const groups = useStore((s) => s.groups);
  const selected = useStore((s) => s.selected);
  const outcomes = useStore((s) => s.outcomes);
  const running = useStore((s) => s.running);
  const trail = useStore((s) => s.trail);
  const finishedAt = useStore((s) => s.finishedAt);
  const scroll = useRef<HTMLDivElement>(null);
  const decisions = useStore((s) => s.decisions);
  const { pending, stuck, activity } = useShown();
  const filed = dueQuestions(decisions, now);
  const asking = new Set([...pending, ...stuck, ...filed].map((one) => one.agentId));
  const working = new Set(running.map((one) => one.agentId));
  const newest = newestByAgent(outcomes);
  const previews = usePreviews(agents);
  const order = numbered(agents, groups).map((agent, index) => {
    const state = activity[agent.id]?.state;
    const result = newest[agent.id]?.status;
    const status = asking.has(agent.id)
      ? "Has a question"
      : working.has(agent.id) || state === "thinking" || state === "queued"
        ? "Working"
        : result === "failed"
          ? "Task failed"
          : result === "interrupted" || result === "stopped"
            ? "Needs attention"
            : result === "done"
              ? "Has a result"
              : agent.lifecycle === "paused"
                ? "Paused"
                : "Idle";
    const key =
      index < 9 && !touch ? formatCombo({ key: String(index + 1), mod: true }) : undefined;
    const preview = previews[agent.id] ?? null;
    const unread = result !== undefined && newest[agent.id]?.seenAt === null;
    return { agent, index, status, key, preview, unread };
  });
  const sections = groups.map((group) => ({
    id: group.id,
    name: group.name,
    rows: order.filter(({ agent }) => agent.groupId === group.id),
  }));
  const assigned = new Set(groups.map((group) => group.id));
  const others = order.filter(({ agent }) => !assigned.has(agent.groupId));
  const all = [...sections, { id: "other", name: "Other agents", rows: others }].filter(
    ({ rows }) => rows.length > 0,
  );

  useLayoutEffect(() => {
    scroll.current
      ?.querySelector('[aria-current="page"]')
      ?.scrollIntoView?.({ block: "nearest", inline: "nearest" });
  }, [selected]);

  return (
    <div className="roster">
      <div className="roster__brand" data-tauri-drag-region>
        <Wordmark />
      </div>
      <nav
        className="roster__nav"
        aria-label="Agent conversations"
        data-keys={holding ? "" : undefined}
      >
        <select
          className="roster__compact"
          aria-label="Switch agent"
          value={selected ?? ""}
          onChange={(event) => onOpen(event.currentTarget.value)}
        >
          {all.map(({ id, name, rows }) => (
            <optgroup key={id} label={name}>
              {rows.map(({ agent, status, key }) => (
                <option key={agent.id} value={agent.id}>
                  {agent.name}, {status}
                  {key && ` (${key})`}
                </option>
              ))}
            </optgroup>
          ))}
        </select>
        <div className="roster__scroll" ref={scroll}>
          {all.map(({ id, name, rows }) => (
            <section key={id} aria-label={name}>
              <h2 className="roster__group">{name}</h2>
              <ul className="roster__list">
                {rows.map(({ agent, index, status, key, preview, unread }) => {
                  const line =
                    preview && !URGENT.has(status) ? (
                      <span className="roster__preview" title={preview.text}>
                        {preview.text}
                      </span>
                    ) : status !== "Idle" ? (
                      <span className="roster__status">{status}</span>
                    ) : null;
                  return (
                    <li key={agent.id}>
                      <button
                        type="button"
                        className="roster__agent"
                        aria-label={`${agent.name}, ${status}`}
                        aria-current={agent.id === selected ? "page" : undefined}
                        aria-keyshortcuts={
                          index < 9 ? `Meta+${index + 1} Control+${index + 1}` : undefined
                        }
                        onClick={() => onOpen(agent.id)}
                        data-status={status}
                        data-quiet={line ? undefined : ""}
                        data-time={preview ? "" : undefined}
                      >
                        <AgentAvatar
                          avatar={agent.avatar}
                          color={agent.color}
                          activity={activity[agent.id]}
                          lifecycle={agent.lifecycle}
                          work={trail[agent.id]}
                          escalated={stuck.some((one) => one.agentId === agent.id)}
                          finishedAt={finishedAt[agent.id]}
                          seed={agent.id}
                          size="sm"
                          title=""
                        />
                        <span className="roster__label">
                          <span className="roster__name" title={agent.name}>
                            {agent.name}
                          </span>
                          {line}
                        </span>
                        {preview && (
                          <time
                            className="roster__time"
                            dateTime={new Date(preview.at).toISOString()}
                          >
                            {rowTime(preview.at, now)}
                          </time>
                        )}
                        {unread && <span className="roster__unread" aria-hidden="true" />}
                        {key && <kbd>{key}</kbd>}
                      </button>
                    </li>
                  );
                })}
              </ul>
            </section>
          ))}
        </div>
        <SeasonScene />
      </nav>
      <footer className="roster__foot">
        {foot}
        <SeasonGreeting />
      </footer>
    </div>
  );
}

function useModifierHeld(): boolean {
  const [held, setHeld] = useState(false);
  useEffect(() => {
    const modifier = IS_MAC ? "Meta" : "Control";
    const read = (event: KeyboardEvent) =>
      setHeld(event.type === "keydown" && event.key === modifier);
    const release = () => setHeld(false);
    const point = (event: PointerEvent) => {
      if (!(IS_MAC ? event.metaKey : event.ctrlKey)) setHeld(false);
    };
    window.addEventListener("keydown", read);
    window.addEventListener("keyup", read);
    window.addEventListener("blur", release);
    window.addEventListener("pointermove", point);
    return () => {
      window.removeEventListener("keydown", read);
      window.removeEventListener("keyup", read);
      window.removeEventListener("blur", release);
      window.removeEventListener("pointermove", point);
    };
  }, []);
  return held;
}
