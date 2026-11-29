import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { formatCombo, IS_MAC } from "../lib/keybinds";
import { useStore } from "../lib/store";
import { anAgent, anApproval, anOutcome } from "../test-fixtures";
import { ConversationRoster } from "./ConversationRoster";

const TOUCH = "(hover: none) and (pointer: coarse)";

function pointer(coarse: boolean, reduced = false) {
  vi.stubGlobal("matchMedia", (media: string) => ({
    matches: media === TOUCH ? coarse : media === "(prefers-reduced-motion: reduce)" && reduced,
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
    trail: {},
    finishedAt: {},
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

it("draws current runtime expressions in the roster with reduced motion", () => {
  pointer(false, true);
  useStore.setState({
    agents: [
      anAgent("dara", { name: "Dara" }),
      anAgent("pip", { name: "Pip" }),
      anAgent("ines", { name: "Ines", lifecycle: "paused" }),
      anAgent("wren", { name: "Wren" }),
    ],
    activity: { dara: { state: "awaitingApproval" }, pip: { state: "thinking" } },
    pending: [anApproval({ agentId: "dara" })],
    outcomes: [anOutcome({ agentId: "wren", status: "done" })],
    finishedAt: { wren: Date.now() },
  });
  render(<ConversationRoster onOpen={vi.fn()} foot={null} />);
  const face = (name: string) => screen.getByRole("button", { name }).querySelector(".avatar");
  expect(face("Dara, Has a question")?.getAttribute("data-mood")).toBe("blocked");
  expect(face("Pip, Working")?.getAttribute("data-mood")).toBe("thinking");
  expect(face("Ines, Paused")?.getAttribute("data-mood")).toBe("paused");
  expect(face("Wren, Has a result")?.getAttribute("data-mood")).toBe("pleased");

  act(() =>
    useStore.setState({
      trail: {
        pip: [
          { callId: "call", name: "calculator", arguments: {}, done: null, startedAt: Date.now() },
        ],
      },
      finishedAt: { wren: Date.now() - 10_000 },
    }),
  );
  expect(face("Pip, Working")?.getAttribute("data-mood")).toBe("working");
  expect(face("Wren, Has a result")?.getAttribute("data-mood")).toBe("idle");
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
