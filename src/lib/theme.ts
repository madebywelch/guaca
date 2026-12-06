import type { Surface } from "./appearance";
import { colorblindDistance, contrast, distance, hex, solve } from "./color";

export type GrayKey = "obsidian" | "neutral" | "warm" | "avocado" | "slate";
export type AttentionKey = "amber" | "orange" | "blue" | "violet";
export type ContrastLevel = "standard" | "more";
export type Temperature = "cool" | "plain" | "warm";

export interface Theme {
  grays: GrayKey;
  attention: AttentionKey;
  contrast: ContrastLevel;
  temperature: Temperature;
}

export const DEFAULT_THEME: Theme = Object.freeze({
  grays: "obsidian",
  attention: "amber",
  contrast: "standard",
  temperature: "plain",
});

export const THEME_PRESETS: Record<string, Theme & { reading: "interface" | "serif" }> = {
  Studio: { ...DEFAULT_THEME, reading: "interface" },
  Signal: {
    grays: "slate",
    attention: "amber",
    contrast: "standard",
    temperature: "cool",
    reading: "interface",
  },
  Field: {
    grays: "avocado",
    attention: "amber",
    contrast: "standard",
    temperature: "cool",
    reading: "serif",
  },
  Violet: {
    grays: "neutral",
    attention: "amber",
    contrast: "standard",
    temperature: "plain",
    reading: "interface",
  },
  Paper: {
    grays: "warm",
    attention: "amber",
    contrast: "standard",
    temperature: "warm",
    reading: "serif",
  },
};

export function matchesPreset(
  theme: Theme & { reading: string },
  preset: Theme & { reading: string },
): boolean {
  return (
    theme.grays === preset.grays &&
    theme.attention === preset.attention &&
    theme.contrast === preset.contrast &&
    theme.temperature === preset.temperature &&
    theme.reading === preset.reading
  );
}

export const TEMPERATURES: Record<Temperature, { label: string; lift: number; tint: number }> = {
  cool: { label: "Cool", lift: 0.018, tint: 0.12 },
  plain: { label: "Plain", lift: 0.014, tint: 0.4 },
  warm: { label: "Warm", lift: 0, tint: 1 },
};

export const TEMPERATURE_KEYS = Object.keys(TEMPERATURES) as Temperature[];

interface Grays {
  label: string;
  h: number;
  c: number;
}

export const GRAYS: Record<GrayKey, Grays> = {
  obsidian: { label: "Obsidian", h: 268, c: 0.007 },
  neutral: { label: "Neutral", h: 260, c: 0.003 },
  warm: { label: "Warm", h: 89, c: 0.009 },
  avocado: { label: "Avocado", h: 165, c: 0.014 },
  slate: { label: "Slate", h: 250, c: 0.013 },
};

interface Attention {
  label: string;
  h: number;
  c: number;
  fill: number;
}

export const ATTENTIONS: Record<AttentionKey, Attention> = {
  amber: { label: "Amber", h: 72, c: 0.17, fill: 0.82 },
  orange: { label: "Orange", h: 50, c: 0.18, fill: 0.72 },
  blue: { label: "Blue", h: 258, c: 0.17, fill: 0.55 },
  violet: { label: "Violet", h: 295, c: 0.18, fill: 0.55 },
};

export const CONTRASTS: readonly ContrastLevel[] = ["standard", "more"];

export type Season = "thanksgiving" | "christmas";

export const SEASONS: Record<Season, { h: number; c: number; system: { h: number; c: number } }> = {
  thanksgiving: { h: 74, c: 0.0156, system: { h: 47, c: 0.075 } },
  christmas: { h: 158, c: 0.009, system: { h: 160, c: 0.1 } },
};

export function takesSeason(theme: Theme): boolean {
  return (
    theme.grays === DEFAULT_THEME.grays &&
    theme.temperature === DEFAULT_THEME.temperature &&
    theme.contrast === DEFAULT_THEME.contrast &&
    theme.attention === DEFAULT_THEME.attention
  );
}

const STEADY = [
  "--attention",
  "--attention-wash",
  "--attention-fill",
  "--on-attention-fill",
  "--danger",
  "--danger-fill",
  "--on-danger-fill",
] as const;

const GROUNDS: Record<Surface, Record<ContrastLevel, Record<string, number>>> = {
  light: {
    standard: {
      ground: 0.982,
      raised: 0.982,
      sunken: 0.9515,
      popover: 0.982,
      rule: 0.889,
      "rule-hard": 0.833,
      "rail-ground": 0.9577,
      "rail-raised": 0.982,
      "rail-popover": 0.982,
      "rail-edge": 0.889,
      "rail-wire": 0.856,
      "rail-sunken": 0.938,
      "grail-ground": 0.936,
    },
    more: {
      ground: 0.982,
      raised: 0.982,
      sunken: 0.9515,
      popover: 0.982,
      rule: 0.86,
      "rule-hard": 0.79,
      "rail-ground": 0.9577,
      "rail-raised": 0.982,
      "rail-popover": 0.982,
      "rail-edge": 0.86,
      "rail-wire": 0.83,
      "rail-sunken": 0.938,
      "grail-ground": 0.945,
    },
  },
  dark: {
    standard: {
      sunken: 0.182,
      ground: 0.222,
      raised: 0.269,
      popover: 0.313,
      rule: 0.36,
      "rule-hard": 0.42,
      "rail-sunken": 0.182,
      "rail-ground": 0.222,
      "rail-raised": 0.269,
      "rail-popover": 0.313,
      "rail-edge": 0.36,
      "rail-wire": 0.39,
      "grail-ground": 0.182,
    },
    more: {
      sunken: 0.05,
      ground: 0.165,
      raised: 0.219,
      popover: 0.255,
      rule: 0.36,
      "rule-hard": 0.44,
      "rail-sunken": 0.05,
      "rail-ground": 0.165,
      "rail-raised": 0.219,
      "rail-popover": 0.255,
      "rail-edge": 0.36,
      "rail-wire": 0.4,
      "grail-ground": 0.05,
    },
  },
};

const STUDIO: Record<Surface, Record<string, [number, number]>> = {
  light: {
    ground: [1, 0],
    raised: [1, 0],
    sunken: [0.962, 0.0045],
    popover: [1, 0],
    rule: [0.9392, 0.0075],
    "rule-hard": [0.885, 0.009],
    "rail-ground": [0.96, 0.003],
    "rail-raised": [1, 0],
    "rail-popover": [1, 0],
    "rail-edge": [0.9392, 0.0075],
    "rail-wire": [0.915, 0.008],
    "rail-sunken": [0.945, 0.005],
    "grail-ground": [0.945, 0.005],
  },
  dark: {
    sunken: [0.135, 0.006],
    ground: [0.1915, 0.0062],
    raised: [0.238, 0.0102],
    popover: [0.27, 0.011],
    rule: [0.2854, 0.0153],
    "rule-hard": [0.34, 0.016],
    "rail-sunken": [0.03, 0.004],
    "rail-ground": [0.1687, 0.0065],
    "rail-raised": [0.216, 0.009],
    "rail-popover": [0.25, 0.01],
    "rail-edge": [0.2854, 0.0153],
    "rail-wire": [0.31, 0.015],
    "grail-ground": [0.135, 0.006],
  },
};

const STUDIO_INK = { c: 0.0074, h: 81 };

const BUBBLE: Record<Surface, { L: number; c: number; h: number }> = {
  light: { L: 0.269, c: 0.023, h: 168 },
  dark: { L: 0.283, c: 0.027, h: 168 },
};

const TINT_DEFAULT: Record<string, number> = {
  ground: 0.91,
  raised: 0.91,
  sunken: 1.38,
  popover: 0.91,
  rule: 2.35,
  "rule-hard": 2.86,
  "rail-ground": 1.51,
  "rail-raised": 0.91,
  "rail-popover": 0.91,
  "rail-edge": 2.35,
  "rail-wire": 2.6,
  "rail-sunken": 1.5,
  "grail-ground": 1.6,
};

export const RATIOS: Record<
  ContrastLevel,
  { text: number; muted: number; faint: number; control: number; signal: number; system: number }
> = {
  standard: { text: 15, muted: 7, faint: 4.5, control: 3, signal: 4.5, system: 7 },
  more: { text: 17, muted: 10, faint: 7, control: 4.5, signal: 7, system: 10 },
};

const DANGER_FILL = { h: 25, c: 0.2, L: 0.52 };

const ON_LIGHT = "#161616";
const ON_DARK = "#ffffff";

function onFill(fill: string): string {
  return contrast(fill, ON_LIGHT) >= contrast(fill, ON_DARK) ? ON_LIGHT : ON_DARK;
}

export const THEME_TOKENS = [
  "--rail-ground",
  "--rail-raised",
  "--rail-popover",
  "--rail-edge",
  "--rail-text",
  "--rail-muted",
  "--rail-wire",
  "--rail-sunken",
  "--grail-ground",
  "--ground",
  "--raised",
  "--sunken",
  "--popover",
  "--page",
  "--rule",
  "--rule-hard",
  "--edge-control",
  "--text",
  "--muted",
  "--faint",
  "--attention",
  "--attention-wash",
  "--attention-fill",
  "--on-attention-fill",
  "--system",
  "--action-fill",
  "--on-action-fill",
  "--ok",
  "--danger",
  "--danger-fill",
  "--on-danger-fill",
  "--bubble",
  "--on-bubble",
] as const;

export type ThemeToken = (typeof THEME_TOKENS)[number];
export type Tokens = Record<ThemeToken, string>;

export function themeTokens(theme: Theme, surface: Surface, season: Season | null = null): Tokens {
  const dark = surface === "dark";
  const base = GROUNDS[surface][theme.contrast];
  const palette = season && takesSeason(theme) ? SEASONS[season] : null;
  const ladder =
    dark || palette || theme.contrast !== "standard"
      ? base
      : theme.grays === "slate"
        ? {
            ...base,
            ground: 0.958,
            raised: 0.982,
            "rail-ground": 0.912,
            "rail-raised": 0.942,
            "rail-popover": 0.942,
          }
        : theme.grays === "avocado"
          ? {
              ...base,
              ground: 0.944,
              raised: 0.982,
              "rail-ground": 0.905,
              "rail-raised": 0.942,
              "rail-popover": 0.942,
            }
          : base;
  const ratio = RATIOS[theme.contrast];
  const { h, c } = palette ?? GRAYS[theme.grays];
  const climate = TEMPERATURES[palette ? "warm" : theme.temperature];
  const lift = dark ? 0 : climate.lift;
  const studio = theme.grays === "obsidian" && !palette && theme.contrast === "standard";
  const fixed = studio ? STUDIO[surface] : null;
  const ground = (name: string) =>
    fixed
      ? hex(...(fixed[name] as [number, number]), h)
      : hex(
          Math.min(1, Math.max(dark ? 0.03 : 0, (ladder[name] as number) + lift)),
          c *
            (TINT_DEFAULT[name] ?? 1) *
            (!palette && theme.grays !== "neutral" && theme.grays !== "warm" ? 1 : climate.tint),
          h,
        );

  const rail = {
    "--rail-ground": ground("rail-ground"),
    "--rail-raised": ground("rail-raised"),
    "--rail-popover": ground("rail-popover"),
    "--rail-edge": ground("rail-edge"),
    "--rail-wire": ground("rail-wire"),
    "--rail-sunken": ground("rail-sunken"),
    "--grail-ground": ground("grail-ground"),
  };
  const page = {
    "--ground": ground("ground"),
    "--raised": ground("raised"),
    "--sunken": ground("sunken"),
    "--popover": ground("popover"),
    "--page": studio ? ground("ground") : ground("sunken"),
    "--rule": ground("rule"),
    "--rule-hard": ground("rule-hard"),
  };

  const worst = dark
    ? [rail["--rail-raised"], page["--raised"], page["--ground"]]
    : [
        rail["--grail-ground"],
        rail["--rail-ground"],
        rail["--rail-sunken"],
        page["--sunken"],
        page["--ground"],
      ];
  const reading = dark
    ? [rail["--rail-raised"], page["--raised"]]
    : [rail["--rail-ground"], page["--sunken"], page["--ground"]];
  const controls = dark
    ? [page["--ground"], page["--raised"], rail["--rail-ground"], rail["--rail-raised"]]
    : [page["--ground"], page["--raised"], rail["--rail-ground"]];

  const ink = studio && dark ? STUDIO_INK : { c: c * 1.3, h };
  const text = solve(ink.c, ink.h, worst, ratio.text, dark ? 0.97 : 0.2, dark);
  const muted = solve(c * 2.4, h, worst, ratio.muted, dark ? 0.72 : 0.46, dark);

  const attention = ATTENTIONS[theme.attention];
  const attentionFill = hex(attention.fill, attention.c, attention.h);
  const dangerFill = hex(DANGER_FILL.L, DANGER_FILL.c, DANGER_FILL.h);
  const bubble = hex(BUBBLE[surface].L, BUBBLE[surface].c, BUBBLE[surface].h);
  const systemHue = palette
    ? palette.system.h
    : theme.grays === "neutral"
      ? 295
      : theme.grays === "avocado"
        ? 210
        : theme.grays === "slate" || theme.grays === "obsidian"
          ? 255
          : 237;
  const systemChroma = palette
    ? palette.system.c
    : theme.grays === "warm"
      ? 0.045
      : theme.grays === "obsidian"
        ? 0.09
        : 0.16;
  const system = solve(systemChroma, systemHue, worst, ratio.system, dark ? 0.75 : 0.39, dark);

  const tokens: Tokens = {
    ...rail,
    "--rail-text": text,
    "--rail-muted": muted,
    ...page,
    "--edge-control": solve(c, h, controls, ratio.control, dark ? 0.4 : 0.72, dark),
    "--text": text,
    "--muted": muted,
    "--faint": solve(c * 2.8, h, reading, ratio.faint, dark ? 0.6 : 0.62, dark),
    "--attention": solve(attention.c, attention.h, worst, ratio.signal, dark ? 0.772 : 0.494, dark),
    "--attention-wash": hex(dark ? 0.26 : 0.965, dark ? 0.045 : 0.035, attention.h),
    "--attention-fill": attentionFill,
    "--on-attention-fill": onFill(attentionFill),
    "--system": system,
    "--action-fill": text,
    "--on-action-fill": page["--ground"],
    "--ok": studio
      ? solve(0.15, 163, worst, ratio.signal, dark ? 0.79 : 0.6, dark)
      : solve(0.13, 160, worst, ratio.signal, dark ? 0.75 : 0.55, dark),
    "--danger": solve(0.19, 25, worst, ratio.signal, dark ? 0.7 : 0.55, dark),
    "--danger-fill": dangerFill,
    "--on-danger-fill": onFill(dangerFill),
    "--bubble": bubble,
    "--on-bubble": onFill(bubble),
  };
  if (!palette) return tokens;
  const everyday = themeTokens(theme, surface);
  for (const name of STEADY) tokens[name] = everyday[name];
  return tokens;
}

export function themeCss(theme: Theme, season: Season | null = null): string {
  const block = (selector: string, tokens: Tokens) =>
    `${selector} {\n${THEME_TOKENS.map((name) => `  ${name}: ${tokens[name]};`).join("\n")}\n}`;
  return [
    block(":root", themeTokens(theme, "light", season)),
    block(':root[data-surface="dark"]', themeTokens(theme, "dark", season)),
  ].join("\n");
}

export interface Check {
  name: string;
  value: number;
  target: number;
}

export function measure(tokens: Tokens, level: ContrastLevel): Check[] {
  const ratio = RATIOS[level];
  const least = (fg: ThemeToken, grounds: ThemeToken[]) =>
    Math.min(...grounds.map((g) => contrast(tokens[fg], tokens[g])));
  const pages: ThemeToken[] = ["--ground", "--rail-ground", "--sunken"];
  return [
    {
      name: "text on every ground",
      value: least("--text", [...pages, "--grail-ground", "--rail-raised"]),
      target: ratio.text,
    },
    {
      name: "muted on every ground",
      value: least("--muted", [...pages, "--rail-raised"]),
      target: ratio.muted,
    },
    { name: "faint where hints are written", value: least("--faint", pages), target: ratio.faint },
    {
      name: "a control's border",
      value: least("--edge-control", ["--ground", "--rail-ground"]),
      target: ratio.control,
    },
    { name: "attention as text", value: least("--attention", pages), target: ratio.signal },
    { name: "ok as text", value: least("--ok", pages), target: ratio.signal },
    { name: "danger as text", value: least("--danger", pages), target: ratio.signal },
    { name: "the system's voice", value: least("--system", pages), target: ratio.system },
    {
      name: "action fill beside raised",
      value: contrast(tokens["--action-fill"], tokens["--raised"]),
      target: 3,
    },
    {
      name: "text on the action fill",
      value: contrast(tokens["--action-fill"], tokens["--on-action-fill"]),
      target: 4.5,
    },
    {
      name: "text on the attention fill",
      value: contrast(tokens["--attention-fill"], tokens["--on-attention-fill"]),
      target: 4.5,
    },
    {
      name: "text on your own bubble",
      value: contrast(tokens["--bubble"], tokens["--on-bubble"]),
      target: 7,
    },
    {
      name: "text on the danger fill",
      value: contrast(tokens["--danger-fill"], tokens["--on-danger-fill"]),
      target: 4.5,
    },
    {
      name: "attention fill beside danger fill, colorblind",
      value: colorblindDistance(tokens["--attention-fill"], tokens["--danger-fill"]),
      target: 8,
    },
    {
      name: "attention fill beside danger fill",
      value: distance(tokens["--attention-fill"], tokens["--danger-fill"]),
      target: 15,
    },
    {
      name: "attention fill beside ok, colorblind",
      value: colorblindDistance(tokens["--attention-fill"], tokens["--ok"]),
      target: 8,
    },
    {
      name: "attention fill beside ok",
      value: distance(tokens["--attention-fill"], tokens["--ok"]),
      target: 15,
    },
  ];
}
