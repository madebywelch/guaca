import { type RefCallback, useCallback, useRef } from "react";

const NEAR_END_PX = 24;

const AT_END_PX = 1;

const ASKING_KEYS = new Set(["ArrowUp", "PageUp", "Home", "Tab"]);

export interface FollowBottom {
  ref: RefCallback<HTMLElement>;
  node: () => HTMLElement | null;
  follow: () => void;
  pin: () => void;
  reveal: (row: HTMLElement) => void;
}

function removed(records: MutationRecord[]) {
  return records.some((record) => [...record.removedNodes].some((gone) => gone instanceof Element));
}

export function useFollowBottom(): FollowBottom {
  const node = useRef<HTMLElement | null>(null);
  const following = useRef(true);
  const written = useRef<number | null>(null);
  const shifted = useRef(false);
  const asked = useRef(false);
  const held = useRef(false);
  const asks = useRef(0);
  const shifts = useRef(0);
  const layout = useRef<MutationObserver | null>(null);
  const lastTop = useRef(0);
  const frame = useRef(0);

  const settle = useCallback((top: number | null) => {
    written.current = top;
    shifted.current = false;
  }, []);

  const ask = useCallback(() => {
    asked.current = true;
    const mine = ++asks.current;
    requestAnimationFrame(() =>
      requestAnimationFrame(() => {
        if (asks.current === mine && !held.current) asked.current = false;
      }),
    );
  }, []);

  const shift = useCallback(() => {
    shifted.current = true;
    const mine = ++shifts.current;
    requestAnimationFrame(() =>
      requestAnimationFrame(() => {
        if (shifts.current === mine) shifted.current = false;
      }),
    );
  }, []);

  const ours = useCallback(
    (box: HTMLElement) => {
      const put = written.current;
      if (put === null || box.scrollTop >= put - AT_END_PX) return true;
      if (layout.current && removed(layout.current.takeRecords())) shift();
      if (shifted.current && !asked.current) return true;
      if (box.scrollHeight - box.scrollTop - box.clientHeight > AT_END_PX) return false;
      settle(box.scrollTop);
      return true;
    },
    [settle, shift],
  );

  const release = useCallback(() => {
    following.current = false;
    settle(null);
  }, [settle]);

  const toEnd = useCallback(() => {
    const box = node.current;
    if (!box || !following.current) return;
    if (!ours(box)) return release();
    box.scrollTop = box.scrollHeight;
    settle(box.scrollTop);
  }, [ours, release, settle]);

  const follow = useCallback(() => {
    if (frame.current) return;
    toEnd();
    frame.current = requestAnimationFrame(() => {
      frame.current = 0;
      toEnd();
    });
  }, [toEnd]);

  const ref = useCallback<RefCallback<HTMLElement>>(
    (box) => {
      node.current = box;
      if (!box) return;
      settle(null);
      lastTop.current = box.scrollTop;
      const onScroll = () => {
        const top = box.scrollTop;
        const down = top >= lastTop.current;
        lastTop.current = top;
        if (following.current) {
          if (!ours(box)) return release();
          if (shifted.current) toEnd();
          return;
        }
        if (down && box.scrollHeight - top - box.clientHeight <= NEAR_END_PX) {
          following.current = true;
          settle(top);
        }
      };
      const onWheel = (event: WheelEvent) => {
        if (event.deltaY < 0) ask();
      };
      const onPress = () => {
        held.current = true;
        ask();
      };
      const onLift = () => {
        if (!held.current) return;
        held.current = false;
        ask();
      };
      const onMove = (event: PointerEvent) => {
        if (event.buttons === 0) onLift();
      };
      const onKey = (event: KeyboardEvent) => {
        const at = event.target;
        const asking = ASKING_KEYS.has(event.key) || (event.key === " " && event.shiftKey);
        if (asking && (at === box.ownerDocument.body || (at instanceof Node && box.contains(at))))
          ask();
      };
      const doc = box.ownerDocument;
      box.addEventListener("scroll", onScroll, { passive: true });
      box.addEventListener("wheel", onWheel, { passive: true });
      box.addEventListener("touchmove", ask, { passive: true });
      box.addEventListener("pointerdown", onPress);
      box.addEventListener("focusin", ask);
      const win = doc.defaultView;
      doc.addEventListener("pointerup", onLift);
      doc.addEventListener("pointercancel", onLift);
      doc.addEventListener("dragend", onLift);
      doc.addEventListener("lostpointercapture", onLift, true);
      doc.addEventListener("pointermove", onMove, { passive: true });
      win?.addEventListener("blur", onLift);
      doc.addEventListener("keydown", onKey);

      const watch = new ResizeObserver(() => {
        shift();
        toEnd();
      });
      watch.observe(box);

      const changes = new MutationObserver((records) => {
        if (!removed(records)) return;
        shift();
        const put = written.current;
        if (put !== null && box.scrollTop < put - AT_END_PX) toEnd();
      });
      changes.observe(box.parentElement ?? box, { childList: true, subtree: true });
      layout.current = changes;

      return () => {
        node.current = null;
        box.removeEventListener("scroll", onScroll);
        box.removeEventListener("wheel", onWheel);
        box.removeEventListener("touchmove", ask);
        box.removeEventListener("pointerdown", onPress);
        box.removeEventListener("focusin", ask);
        doc.removeEventListener("pointerup", onLift);
        doc.removeEventListener("pointercancel", onLift);
        doc.removeEventListener("dragend", onLift);
        doc.removeEventListener("lostpointercapture", onLift, true);
        doc.removeEventListener("pointermove", onMove);
        win?.removeEventListener("blur", onLift);
        doc.removeEventListener("keydown", onKey);
        watch.disconnect();
        changes.disconnect();
        layout.current = null;
      };
    },
    [ask, ours, release, settle, shift, toEnd],
  );

  const pin = useCallback(() => {
    following.current = true;
    settle(null);
    toEnd();
  }, [settle, toEnd]);

  const reveal = useCallback(
    (row: HTMLElement) => {
      const box = node.current;
      const before = box?.scrollTop;
      row.scrollIntoView({ block: "center" });
      if (box && box.scrollTop !== before) release();
    },
    [release],
  );

  const at = useCallback(() => node.current, []);

  return { ref, node: at, follow, pin, reveal };
}
