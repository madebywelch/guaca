import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { InterfacesPane } from "./InterfacesPane";

vi.mock("../lib/ipc", () => ({
  api: {
    interfaceStatus: async () => ({ enabled: false }),
  },
}));

afterEach(() => vi.unstubAllGlobals());

it("shows a selectable manifest when the clipboard is unavailable", async () => {
  vi.stubGlobal("navigator", {});
  render(<InterfacesPane />);
  fireEvent.click(await screen.findByRole("button", { name: "Copy manifest" }));

  const manifest = await screen.findByRole("textbox", { name: "Select and copy this manifest" });
  expect((manifest as HTMLTextAreaElement).readOnly).toBe(true);
  expect((manifest as HTMLTextAreaElement).value).toContain('"socket_mode_enabled": true');
});
