import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { formatCombo, IS_MAC } from "../lib/keybinds";
import { useStore } from "../lib/store";
import { anAgent, anApproval } from "../test-fixtures";
import { ConversationRoster } from "./ConversationRoster";

const TOUCH = "(hover: none) and (pointer: coarse)";

function pointer(coarse: boolean) {
  vi.stubGlobal("matchMedia", (media: string) => ({
    matches: coarse && media === TOUCH,
    media,
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
}

function picked(): string[] {
  const picker = screen.getByRole("combobox", { name: "Switch agent" }) as HTMLSelectElement;
  return Array.from(picker.options).map((option) => option.textContent ?? "");
}

beforeEach(() => {
  useStore.setState({
    agents: [anAgent("dara", { name: "Dara" }), anAgent("pip", { name: "Pip" })],
    activity: {},
    outcomes: [],
    pending: [],
    stuck: [],
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

it("draws no key hint on a touch screen, in a row or in the picker, and keeps the accessible shortcut", () => {
  pointer(true);
  const { container } = render(<ConversationRoster onOpen={vi.fn()} foot={null} />);
  expect(container.querySelectorAll("kbd")).toHaveLength(0);
  expect(picked()).toEqual(["Dara, Idle", "Pip, Idle"]);
  expect(screen.getByRole("button", { name: "Dara, Idle" }).getAttribute("aria-keyshortcuts")).toBe(
    "Meta+1 Control+1",
  );
});

it("says nothing under an idle agent's name, and names every other state", () => {
  pointer(false);
  useStore.setState({ pending: [anApproval({ agentId: "pip" })] });
  const { container } = render(<ConversationRoster onOpen={vi.fn()} foot={null} />);
  expect(
    Array.from(container.querySelectorAll(".roster__status")).map((one) => one.textContent),
  ).toEqual(["Has a question"]);
  expect(screen.getByRole("button", { name: "Dara, Idle" }).textContent).not.toContain("Idle");
  expect(screen.queryByRole("button", { name: /questions? waiting/ })).toBeNull();
});

it("marks the keys to be drawn only while the shortcut's modifier is held", () => {
  pointer(false);
  render(<ConversationRoster onOpen={vi.fn()} foot={null} />);
  const nav = screen.getByRole("navigation", { name: "Agent conversations" });
  const modifier = IS_MAC ? "Meta" : "Control";
  expect(nav.hasAttribute("data-keys")).toBe(false);
  fireEvent.keyDown(window, { key: modifier });
  expect(nav.hasAttribute("data-keys")).toBe(true);
  fireEvent.keyUp(window, { key: modifier });
  expect(nav.hasAttribute("data-keys")).toBe(false);
  fireEvent.keyDown(window, { key: modifier });
  fireEvent.blur(window);
  expect(nav.hasAttribute("data-keys")).toBe(false);
  fireEvent.keyDown(window, { key: "a", ctrlKey: true, metaKey: true });
  expect(nav.hasAttribute("data-keys")).toBe(false);
});

it("draws each of the first nine agents' key where there is a keyboard", () => {
  pointer(false);
  const { container } = render(<ConversationRoster onOpen={vi.fn()} foot={null} />);
  const first = formatCombo({ key: "1", mod: true });
  const second = formatCombo({ key: "2", mod: true });
  expect(Array.from(container.querySelectorAll("kbd")).map((one) => one.textContent)).toEqual([
    first,
    second,
  ]);
  expect(picked()).toEqual([`Dara, Idle (${first})`, `Pip, Idle (${second})`]);
});
