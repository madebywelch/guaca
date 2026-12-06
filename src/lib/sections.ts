export const SECTIONS = [
  "general",
  "provider",
  "limits",
  "permissions",
  "skills",
  "workspace",
  "machines",
  "account",
  "appearance",
  "shortcuts",
  "notifications",
  "interfaces",
  "about",
  "compost",
] as const;

export type Section = (typeof SECTIONS)[number];

export const SECTION_LABELS: Record<Section, string> = {
  general: "General",
  workspace: "Host",
  provider: "Provider",
  limits: "Limits",
  permissions: "Permissions",
  machines: "Machines",
  account: "Account",
  appearance: "Appearance",
  notifications: "Notifications",
  interfaces: "Interfaces",
  shortcuts: "Shortcuts",
  skills: "Skills",
  compost: "Compost",
  about: "About",
};

export const SECTION_GROUPS: readonly { name: string; sections: readonly Section[] }[] = [
  { name: "Agents", sections: ["general", "provider", "limits", "permissions", "skills"] },
  { name: "Host", sections: ["workspace", "machines", "account"] },
  { name: "Appearance", sections: ["appearance", "shortcuts"] },
  { name: "Notifications", sections: ["notifications", "interfaces"] },
  { name: "About", sections: ["about", "compost"] },
];

export function groupOf(section: Section): string {
  return SECTION_GROUPS.find((group) => group.sections.includes(section))?.name ?? "";
}

export function asSection(name: string | null | undefined): Section | undefined {
  return SECTIONS.find((section) => section === name);
}

export function paneName(section: string | null | undefined): string | null {
  if (!section) return null;
  return SECTION_LABELS[section as Section] ?? section;
}
