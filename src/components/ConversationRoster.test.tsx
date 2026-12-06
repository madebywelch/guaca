import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { formatCombo, IS_MAC } from "../lib/keybinds";
import { useStore } from "../lib/store";
import type { Envelope } from "../lib/types";
import { anAgent, anApproval, anOutcome } from "../test-fixtures";
import { ConversationRoster, rowTime } from "./ConversationRoster";

const channelMessages = vi.hoisted(() => vi.fn<(id: string, limit?: number) => Promise<unknown>>());
vi.mock("../lib/ipc", () => ({
  api: { channelMessages: (id: string, limit?: number) => channelMessages(id, limit) },
}));

function said(id: string, from: Envelope["from"], text: string, createdAt: number): Envelope {
  return {
    id,
    runId: `run-${id}`,
    channelId: "dara",
    from,
    to: from.kind === "human" ? { kind: "agent", id: "dara" } : { kind: "human" },
    parts: [{ type: "text", text }],
    trust: "operator",
    hop: 0,
    expectsReply: false,
    intent: "work",
    cause: null,
    createdAt,
  };
}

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
    messages: {},
    lastActive: {},
  });
  channelMessages.mockReset();
  channelMessages.mockResolvedValue([]);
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

it("draws the Twin Orbit wordmark at the head of the sidebar, inside the window's drag region", () => {
  pointer(false);
  const { container } = render(<ConversationRoster onOpen={vi.fn()} foot={null} />);
  const head = container.querySelector(".roster__brand");
  expect(head?.hasAttribute("data-tauri-drag-region")).toBe(true);
  expect(head?.querySelector("svg")?.getAttribute("aria-label")).toBe("guaca");
});

it("previews the newest message under the name, with its time, from the loaded conversation", () => {
  pointer(false);
  const at = new Date(2026, 11, 6, 9, 41).getTime();
  useStore.setState({
    messages: {
      dara: [
        said("one", { kind: "agent", id: "dara" }, "Earlier words.", at - 60_000),
        said("two", { kind: "human" }, "Ring0 wakes fine, but /health hangs.", at),
      ],
    },
    lastActive: { dara: at },
  });
  render(<ConversationRoster onOpen={vi.fn()} foot={null} />);
  const row = screen.getByRole("button", { name: "Dara, Idle" });
  expect(row.querySelector(".roster__preview")?.textContent).toBe(
    "You: Ring0 wakes fine, but /health hangs.",
  );
  expect(row.querySelector(".roster__time")?.textContent).toBe(rowTime(at, Date.now()));
  expect(row.hasAttribute("data-quiet")).toBe(false);
  expect(channelMessages).not.toHaveBeenCalledWith("dara", expect.anything());
});

it("reads the newest message of a conversation not yet opened, once per change", async () => {
  pointer(false);
  const at = new Date(2026, 11, 6, 9, 12).getTime();
  channelMessages.mockResolvedValue([
    said("p", { kind: "agent", id: "pip" }, "Down to five groups.", at),
  ]);
  useStore.setState({ lastActive: { pip: at } });
  const { rerender } = render(<ConversationRoster onOpen={vi.fn()} foot={null} />);
  expect(
    await screen.findByText("Down to five groups.", { selector: ".roster__preview" }),
  ).toBeTruthy();
  expect(channelMessages).toHaveBeenCalledTimes(1);
  expect(channelMessages).toHaveBeenCalledWith("pip", expect.any(Number));
  rerender(<ConversationRoster onOpen={vi.fn()} foot={null} />);
  expect(channelMessages).toHaveBeenCalledTimes(1);
});

it("falls back to the status when there is nothing to preview, and keeps an urgent status over a preview", () => {
  pointer(false);
  const at = Date.now();
  useStore.setState({
    pending: [anApproval({ agentId: "dara" })],
    messages: { dara: [said("q", { kind: "agent", id: "dara" }, "Review now?", at)], pip: [] },
  });
  render(<ConversationRoster onOpen={vi.fn()} foot={null} />);
  const dara = screen.getByRole("button", { name: "Dara, Has a question" });
  expect(dara.querySelector(".roster__status")?.textContent).toBe("Has a question");
  expect(dara.querySelector(".roster__preview")).toBeNull();
  const pip = screen.getByRole("button", { name: "Pip, Idle" });
  expect(pip.querySelector(".roster__preview, .roster__status, .roster__time")).toBeNull();
  expect(pip.hasAttribute("data-quiet")).toBe(true);
});

it("marks a result nobody has seen with an unread dot", () => {
  pointer(false);
  useStore.setState({ outcomes: [anOutcome({ agentId: "pip", status: "done" })] });
  render(<ConversationRoster onOpen={vi.fn()} foot={null} />);
  expect(
    screen.getByRole("button", { name: "Pip, Has a result" }).querySelector(".roster__unread"),
  ).not.toBeNull();
  expect(
    screen.getByRole("button", { name: "Dara, Idle" }).querySelector(".roster__unread"),
  ).toBeNull();
});

it("writes a time today as a clock, this week as a day, and earlier as a date", () => {
  const now = new Date(2026, 11, 6, 15, 0).getTime();
  expect(rowTime(new Date(2026, 11, 6, 9, 41).getTime(), now)).toBe(
    new Date(2026, 11, 6, 9, 41).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }),
  );
  expect(rowTime(new Date(2026, 11, 4, 9, 0).getTime(), now)).toBe(
    new Date(2026, 11, 4).toLocaleDateString([], { weekday: "short" }),
  );
  expect(rowTime(new Date(2026, 10, 1).getTime(), now)).toBe(
    new Date(2026, 10, 1).toLocaleDateString([], { day: "numeric", month: "short" }),
  );
});
