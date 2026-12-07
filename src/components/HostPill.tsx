import { useEffect, useId, useRef, useState } from "react";
import { COMMIT, VERSION } from "../lib/build";
import { useDismiss } from "../lib/dismiss";
import { hostLabel, hostPill, hostPlace } from "../lib/host";
import { shortBuild, skew } from "../lib/releases";
import { useStore } from "../lib/store";
import { clockLabel } from "../lib/time";
import { attached, desktop, workspaceOrigin } from "../lib/transport";
import { useHostState } from "./HostUpdates";

function hostOrigin(): string | null {
  return attached()?.origin ?? (desktop ? null : workspaceOrigin());
}

function addressOf(origin: string | null): string | null {
  if (!origin) return null;
  try {
    return new URL(origin).host;
  } catch {
    return origin;
  }
}

export function HostPill({ onSwitch }: { onSwitch: () => void }) {
  const link = useStore((s) => s.link);
  const lastHeard = useStore((s) => s.lastHeard);
  const host = useHostState();
  const [open, setOpen] = useState(false);
  const panel = useId();
  const box = useRef<HTMLDivElement>(null);
  const health = host?.health ?? null;
  const drift = desktop ? skew({ version: VERSION, commit: COMMIT }, health) : "unknown";
  const label = hostLabel({
    place: hostPlace(),
    drift,
    host: health,
    lastHeard: link === "down" ? lastHeard : null,
  });
  const origin = hostOrigin();
  const pill = hostPill({
    place: hostPlace(),
    origin,
    link,
    health,
    error: host?.error ?? "",
    drift: label.drift ? (label.text.split(" · ")[1] ?? "other build") : null,
    lastHeard,
  });
  useDismiss(() => setOpen(false), open);
  useEffect(() => {
    if (!open) return;
    const away = (event: PointerEvent) => {
      if (event.target instanceof Node && !box.current?.contains(event.target)) setOpen(false);
    };
    document.addEventListener("pointerdown", away);
    return () => document.removeEventListener("pointerdown", away);
  }, [open]);

  const address = addressOf(origin);
  const build = health ? shortBuild(health.build) : "";
  return (
    <div className="host-pill" ref={box}>
      <button
        type="button"
        className="statusbar__host"
        data-health={pill.health}
        data-drift={label.drift ? "" : undefined}
        data-stale={link === "down" ? "" : undefined}
        aria-expanded={open}
        aria-controls={open ? panel : undefined}
        aria-haspopup="dialog"
        title={label.title}
        onClick={() => setOpen((was) => !was)}
      >
        <span className="host-dot" data-health={pill.health} aria-hidden="true" />
        <span className="host-pill__text">{pill.text}</span>
      </button>
      {open && (
        <div className="host-pop" id={panel} role="dialog" aria-label="Host">
          <div className="host-pop__head">
            <span className="host-dot" data-health={pill.health} aria-hidden="true" />
            <strong className="host-pop__name">{pill.name}</strong>
            <span className="host-pop__badge" data-health={pill.health}>
              {pill.health === "unreachable"
                ? "Unreachable"
                : pill.word.charAt(0).toUpperCase() + pill.word.slice(1)}
            </span>
          </div>
          <dl className="host-pop__facts">
            <div>
              <dt>Last heard</dt>
              <dd>{link === "down" && lastHeard ? clockLabel(lastHeard) : "Live now"}</dd>
            </div>
            {address && (
              <div>
                <dt>Address</dt>
                <dd>{address}</dd>
              </div>
            )}
            <div>
              <dt>/health</dt>
              <dd>
                {link === "down"
                  ? "no answer"
                  : health
                    ? "ok"
                    : host?.error
                      ? "no answer"
                      : "checking"}
              </dd>
            </div>
            <div>
              <dt>Version</dt>
              <dd>{health?.version ?? "unknown"}</dd>
            </div>
            {build && (
              <div>
                <dt>Build</dt>
                <dd data-drift={label.drift ? "" : undefined}>{build}</dd>
              </div>
            )}
          </dl>
          <button
            type="button"
            className="host-pop__switch"
            onClick={() => {
              setOpen(false);
              onSwitch();
            }}
          >
            Switch host…
          </button>
        </div>
      )}
    </div>
  );
}
