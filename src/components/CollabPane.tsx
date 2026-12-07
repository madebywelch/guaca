import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { AgentAvatar } from "../avatars/AgentAvatar";
import {
  type Change,
  collabStatus,
  handoffSteps,
  latestChanges,
  participants,
  recordedChanges,
  useCollab,
} from "../lib/collab";
import type { DiffLine } from "../lib/diff";
import type { Seen } from "../lib/handoff";
import { useShown } from "../lib/held";
import { api } from "../lib/ipc";
import { useStore } from "../lib/store";
import { elapsed, useNow } from "../lib/time";
import { stepDiff, trailStep } from "../lib/trail";
import type { AgentId, Artifact } from "../lib/types";
import { Icon } from "./Icon";
import { DiffBlock } from "./Trail";

const SHOWN_ARTIFACTS = 4;

function counts(lines: DiffLine[]) {
  return {
    added: lines.filter((line) => line.kind === "added").length,
    removed: lines.filter((line) => line.kind === "removed").length,
  };
}

export function CollabPane({ channel, wide }: { channel: AgentId; wide: boolean }) {
  const agents = useStore((s) => s.agents);
  const activeRun = useStore((s) => s.activeRun);
  const streams = useStore((s) => s.streams);
  const trail = useStore((s) => s.trail);
  const history = useStore((s) => s.messages[channel]);
  const changed = useStore((s) => s.artifactsVersion);
  const showArtifacts = useStore((s) => s.showArtifacts);
  const { activity } = useShown();
  const published = useCollab((s) => (s.channel === channel ? s.maps : null));
  const setOpen = useCollab((s) => s.setOpen);
  const focus = useCollab((s) => s.focus);
  const heading = useRef<HTMLHeadingElement>(null);
  const [artifacts, setArtifacts] = useState<Artifact[]>([]);
  const lead = agents.find((agent) => agent.id === channel);
  const map = published?.[0];
  const live = map?.inFlight ?? false;
  const now = useNow(live ? 1000 : 30_000);
  const nameOf = (id: AgentId) => agents.find((agent) => agent.id === id)?.name ?? "An agent";

  const writing = useMemo(
    () =>
      new Set(
        Object.values(streams).flatMap((buffer) =>
          buffer?.channelId === channel ? [buffer.agentId] : [],
        ),
      ),
    [streams, channel],
  );
  const seen: Seen = { activity, activeRun, writing };
  const steps = map ? handoffSteps(map, seen, now) : [];
  const status = map ? collabStatus(map, now) : null;
  const people = participants(channel, map, seen, now);
  const ids = people.map((one) => one.id);
  const key = ids.join(" ");

  const recorded = useMemo(
    () =>
      recordedChanges([
        ...(history ?? []).filter((one) => one.from.kind === "agent" && one.from.id === channel),
        ...(published ?? []).flatMap((one) => one.work),
      ]),
    [history, published, channel],
  );
  const working: Change[] = ids.flatMap((id) =>
    (trail[id] ?? []).flatMap((call, index) => {
      if (!call.done) return [];
      const step = trailStep(call.done, call.callId);
      const lines = stepDiff(step);
      return lines
        ? [
            {
              key: `${id}-${call.callId}-${index}`,
              agentId: id,
              title: step.title,
              lines,
              at: call.startedAt,
            },
          ]
        : [];
    }),
  );
  const changes = latestChanges(recorded, working);

  const group = lead?.groupId ?? null;
  useEffect(() => {
    let current = true;
    void changed;
    if (typeof api.artifacts !== "function") return;
    const owners = new Set(key.split(" "));
    api
      .artifacts(group)
      .then((found) => {
        if (!current) return;
        setArtifacts(
          found
            .filter((one) => one.owner && owners.has(one.owner.id))
            .sort((a, b) => b.updatedAt - a.updatedAt)
            .slice(0, SHOWN_ARTIFACTS),
        );
      })
      .catch(() => current && setArtifacts([]));
    return () => {
      current = false;
    };
  }, [group, key, changed]);

  useLayoutEffect(() => {
    if (focus > 0) heading.current?.focus();
  }, [focus]);

  return (
    <aside className="collab" aria-label="Collaboration" data-wide={wide || undefined}>
      <header className="collab__head" data-tauri-drag-region>
        <h2 className="collab__title" ref={heading} tabIndex={-1}>
          Collaboration
        </h2>
        {status && (
          <span className="collab__status" data-state={status.word}>
            <span>{status.word}</span>
            <span className="collab__span">{elapsed(status.span, 0)}</span>
          </span>
        )}
        <button
          type="button"
          className="collab__close"
          aria-label="Close Collaboration"
          title="Close Collaboration"
          onClick={() => setOpen(false, wide)}
        >
          <Icon name="close" size={16} />
        </button>
      </header>
      <div className="collab__body">
        <section className="collab__section" aria-labelledby="collab-handoff">
          <h3 className="collab__label" id="collab-handoff">
            Handoff
            {steps.length > 0 && (
              <span className="collab__count">
                {steps.length} {steps.length === 1 ? "step" : "steps"}
              </span>
            )}
          </h3>
          {steps.length === 0 ? (
            <p className="collab__empty">No hand-offs in this conversation yet.</p>
          ) : (
            <ol className="collab__steps">
              {steps.map((step, index) => {
                const agent = agents.find((one) => one.id === step.agentId);
                return (
                  <li className="collab__step" key={step.agentId} data-state={step.state.kind}>
                    <span className="collab__face">
                      {agent ? (
                        <AgentAvatar
                          avatar={agent.avatar}
                          color={agent.color}
                          activity={activity[agent.id]}
                          lifecycle={agent.lifecycle}
                          seed={agent.id}
                          size="sm"
                          title=""
                        />
                      ) : (
                        <Icon name="agent" size={16} />
                      )}
                    </span>
                    <span className="collab__what">
                      <span className="collab__who">
                        {index + 1}. {nameOf(step.from)} → {nameOf(step.agentId)}
                      </span>
                      <span className="collab__word">{step.word}</span>
                      {step.summary && <span className="collab__summary">{step.summary}</span>}
                    </span>
                  </li>
                );
              })}
            </ol>
          )}
        </section>

        <section className="collab__section" aria-labelledby="collab-changes">
          <h3 className="collab__label" id="collab-changes">
            Changes
            {changes.length > 0 && (
              <span className="collab__count">
                {changes.length} {changes.length === 1 ? "file" : "files"}
              </span>
            )}
          </h3>
          {changes.length === 0 ? (
            <p className="collab__empty">No file changes yet.</p>
          ) : (
            changes.map((change) => {
              const { added, removed } = counts(change.lines);
              return (
                <details className="collab__change" key={change.key}>
                  <summary>
                    <span className="collab__file">{change.title}</span>
                    <span className="collab__added">+{added}</span>
                    <span className="collab__removed">-{removed}</span>
                  </summary>
                  <DiffBlock lines={change.lines} />
                </details>
              );
            })
          )}
        </section>

        <section className="collab__section" aria-labelledby="collab-artifacts">
          <h3 className="collab__label" id="collab-artifacts">
            Artifacts
          </h3>
          {artifacts.length === 0 ? (
            <p className="collab__empty">Nothing made yet.</p>
          ) : (
            <ul className="collab__list">
              {artifacts.map((artifact) => (
                <li key={artifact.id}>
                  <button
                    type="button"
                    className="collab__artifact"
                    onClick={() => showArtifacts({ id: artifact.id })}
                  >
                    <Icon name="artifact" size={16} />
                    <span className="collab__artifact-title">{artifact.title}</span>
                    <span className="collab__role">{artifact.owner?.name}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="collab__section" aria-labelledby="collab-participants">
          <h3 className="collab__label" id="collab-participants">
            Participants
          </h3>
          <ul className="collab__list">
            {people.map((person) => {
              const agent = agents.find((one) => one.id === person.id);
              return (
                <li className="collab__person" key={person.id}>
                  {agent && (
                    <AgentAvatar
                      avatar={agent.avatar}
                      color={agent.color}
                      activity={activity[agent.id]}
                      lifecycle={agent.lifecycle}
                      seed={agent.id}
                      size="xs"
                      title=""
                    />
                  )}
                  <span className="collab__name">{nameOf(person.id)}</span>
                  <span className="collab__role">{person.role}</span>
                </li>
              );
            })}
          </ul>
        </section>
      </div>
    </aside>
  );
}
