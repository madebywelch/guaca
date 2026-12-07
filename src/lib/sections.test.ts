import { describe, expect, it } from "vitest";
import { asSection, groupOf, paneName, SECTION_GROUPS, SECTIONS } from "./sections";

describe("the settings sections", () => {
  it("files all fourteen sections under five groups, each exactly once, in the list's order", () => {
    expect(SECTION_GROUPS.map((group) => group.name)).toEqual([
      "Agents",
      "Host",
      "Appearance",
      "Notifications",
      "About",
    ]);
    const filed = SECTION_GROUPS.flatMap((group) => group.sections);
    expect(filed).toEqual([...SECTIONS]);
    expect(new Set(filed).size).toBe(14);
  });

  it("puts each section in the group it belongs to", () => {
    expect(groupOf("provider")).toBe("Agents");
    expect(groupOf("workspace")).toBe("Host");
    expect(groupOf("machines")).toBe("Host");
    expect(groupOf("shortcuts")).toBe("Appearance");
    expect(groupOf("interfaces")).toBe("Notifications");
    expect(groupOf("compost")).toBe("About");
  });

  it("still opens every one of the fourteen keys by name, and nothing else", () => {
    for (const key of [
      "general",
      "workspace",
      "provider",
      "limits",
      "permissions",
      "machines",
      "account",
      "appearance",
      "notifications",
      "interfaces",
      "shortcuts",
      "skills",
      "compost",
      "about",
    ]) {
      expect(asSection(key)).toBe(key);
    }
    expect(asSection("Agents")).toBeUndefined();
    expect(asSection("host")).toBeUndefined();
    expect(paneName("workspace")).toBe("Host");
  });
});
