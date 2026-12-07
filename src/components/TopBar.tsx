import { useCollab, useWide } from "../lib/collab";
import { IS_MAC } from "../lib/keybinds";
import { APP_SETTINGS } from "../lib/menu";
import { desktop } from "../lib/transport";
import { Icon } from "./Icon";
import { NewMenu } from "./NewMenu";

export interface WindowActionsProps {
  onSearch: () => void;
  onSettings: () => void;
  onNewAgent: () => void;
  onNewGroup: () => void;
  onOpenCafeteria: () => void;
}

export const LIGHTS = desktop && IS_MAC;

export function WindowActions({
  onSearch,
  onSettings,
  onNewAgent,
  onNewGroup,
  onOpenCafeteria,
}: WindowActionsProps) {
  return (
    <nav className="topbar__places" aria-label="Window">
      <button
        type="button"
        className="topbar__button"
        aria-label="Search"
        title="Search"
        onClick={onSearch}
      >
        <Icon name="search" />
      </button>
      <NewMenu onNewAgent={onNewAgent} onNewGroup={onNewGroup} onOpenCafeteria={onOpenCafeteria} />
      <button
        type="button"
        className="topbar__button"
        aria-label={APP_SETTINGS}
        title={APP_SETTINGS}
        onClick={onSettings}
      >
        <Icon name="gear" />
      </button>
    </nav>
  );
}

export function TopBar({
  back,
  actions,
}: {
  back: { to: string; go: () => void } | null;
  actions: WindowActionsProps | null;
}) {
  if (!back && !actions && !LIGHTS) return null;
  return (
    <header className="topbar" data-lights={LIGHTS || undefined} data-tauri-drag-region>
      {back && (
        <button type="button" className="topbar__back" onClick={back.go}>
          <Icon name="chevron-left" />
          {back.to}
        </button>
      )}
      {actions && <WindowActions {...actions} />}
    </header>
  );
}

export function CollabToggle() {
  const wide = useWide();
  const shown = useCollab((s) => (wide ? s.open : s.peek));
  const setOpen = useCollab((s) => s.setOpen);
  return (
    <button
      type="button"
      className="topbar__button collab-toggle"
      aria-label="Collaboration"
      title={shown ? "Hide Collaboration" : "Show Collaboration"}
      aria-pressed={shown}
      onClick={() => setOpen(!shown, wide)}
    >
      <Icon name="panel" />
    </button>
  );
}
