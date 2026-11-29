import type { CSSProperties, KeyboardEvent, ReactNode } from "react";
import { Fragment, useEffect, useLayoutEffect, useRef, useState } from "react";
import { useDismiss } from "../lib/dismiss";

export interface PopItem {
  label: string;
  keys?: string;
  keyshortcuts?: string;
  title?: string;
  run: () => void;
}

interface Props {
  label: string;
  className: string;
  face: ReactNode;
  groups: PopItem[][];
}

const MARGIN = 8;
const GAP = 4;

export function PopMenu({ label, className, face, groups }: Props) {
  const buttonRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const [at, setAt] = useState({ x: 0, y: 0, origin: "top left" });

  useLayoutEffect(() => {
    const button = buttonRef.current;
    const menu = menuRef.current;
    if (!open || !button || !menu) return;
    const anchor = button.getBoundingClientRect();
    const { width, height } = menu.getBoundingClientRect();
    const below = anchor.bottom + GAP;
    const up = below + height > window.innerHeight - MARGIN;
    const y = up ? Math.max(MARGIN, anchor.top - GAP - height) : below;
    const x = Math.max(MARGIN, Math.min(anchor.left, window.innerWidth - width - MARGIN));
    setAt({ x, y, origin: `${up ? "bottom" : "top"} ${x < anchor.left ? "right" : "left"}` });
    menu.querySelector<HTMLElement>('[role="menuitem"]')?.focus();
  }, [open]);

  useDismiss(() => setOpen(false), open);

  useEffect(() => {
    if (!open) return;
    const close = () => setOpen(false);
    window.addEventListener("resize", close);
    return () => window.removeEventListener("resize", close);
  }, [open]);

  const move = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
    event.preventDefault();
    const all = [...(menuRef.current?.querySelectorAll<HTMLElement>('[role="menuitem"]') ?? [])];
    const here = all.indexOf(document.activeElement as HTMLElement);
    const step = event.key === "ArrowDown" ? 1 : -1;
    all[(here + step + all.length) % all.length]?.focus();
  };

  return (
    <>
      <button
        type="button"
        ref={buttonRef}
        className={className}
        aria-label={label}
        title={label}
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((was) => !was)}
      >
        {face}
      </button>

      {open && (
        <>
          <button
            type="button"
            className="menu__scrim"
            aria-label="Close menu"
            tabIndex={-1}
            onClick={() => setOpen(false)}
          />
          <div
            className="menu"
            ref={menuRef}
            role="menu"
            aria-label={label}
            onKeyDown={move}
            style={{ left: at.x, top: at.y, "--pop-origin": at.origin } as CSSProperties}
          >
            {groups.map((group, at) => (
              <Fragment key={group[0]?.label ?? "empty"}>
                {at > 0 && <hr className="menu__rule" />}
                {group.map((item) => (
                  <button
                    key={item.label}
                    type="button"
                    className="menu__item menu__item--keyed"
                    role="menuitem"
                    aria-keyshortcuts={item.keyshortcuts}
                    title={item.title}
                    onClick={() => {
                      setOpen(false);
                      item.run();
                    }}
                  >
                    {item.label}
                    {item.keys && (
                      <span className="menu__keys" aria-hidden="true">
                        {item.keys}
                      </span>
                    )}
                  </button>
                ))}
              </Fragment>
            ))}
          </div>
        </>
      )}
    </>
  );
}
