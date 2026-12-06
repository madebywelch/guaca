import { execFileSync } from "node:child_process";
import { describe, expect, it } from "vitest";

import { press } from "../src/avatars/form";

const LOAD = `
import importlib.util, json, sys
spec = importlib.util.spec_from_file_location("icon", "scripts/make-icon.py")
icon = importlib.util.module_from_spec(spec)
spec.loader.exec_module(icon)
print(json.dumps([icon.press(*case) for case in json.load(sys.stdin)]))
`;

describe("scripts/make-icon.py", () => {
  it("presses the body exactly as form.ts does, including angles that wrap", () => {
    const cases: [number, number, number, number][] = [];
    for (const a of [-9.5, -Math.PI, -1, 0, 0.5, Math.PI, 4, 12])
      for (const th of [-0.75, 0, 0.3, 0.5, 1.2])
        for (const w of [0.4, 0.7, 0.8]) cases.push([a, th, w, 0.64]);
    const drawn: number[] = JSON.parse(
      execFileSync("python3", ["-I", "-c", LOAD], { input: JSON.stringify(cases), encoding: "utf8" }),
    );
    expect(drawn).toHaveLength(cases.length);
    cases.forEach((c, i) => {
      expect(drawn[i], `press(${c.join(", ")})`).toBeCloseTo(press(...c), 12);
    });
  });
});

const ORBIT = `
import importlib.util, json, math
spec = importlib.util.spec_from_file_location("icon", "scripts/make-icon.py")
icon = importlib.util.module_from_spec(spec)
spec.loader.exec_module(icon)
r, w, apart, clear = (icon.ORBIT[k] for k in ("radius", "weight", "apart", "clear"))
(ax, ay), (bx, by) = icon.orbit_centers()
ink, emerald = icon.ARCS
h = math.sqrt(r * r - (apart / 2) ** 2)
top, bottom = (icon.GRID / 2, ay - h), (icon.GRID / 2, ay + h)
def nearest_cut(ring, over):
    cx, cy, start, end = ring
    out = []
    for a in (start, end):
        x, y = cx + r * math.cos(a), cy + r * math.sin(a)
        out.append(abs(math.hypot(x - over[0], y - over[1]) - r))
    return min(out)
print(json.dumps({
    "top": [icon.on_ring(*top, ink), icon.on_ring(*top, emerald)],
    "bottom": [icon.on_ring(*bottom, ink), icon.on_ring(*bottom, emerald)],
    "inkClears": nearest_cut(ink, (bx, by)),
    "emeraldClears": nearest_cut(emerald, (ax, ay)),
    "edge": w / 2 + clear,
}))
`;

describe("the Twin Orbit rings", () => {
  const rings = JSON.parse(execFileSync("python3", ["-I", "-c", ORBIT], { encoding: "utf8" }));

  it("cross over and under: ink on top at the top crossing, emerald on top at the bottom", () => {
    expect(rings.top).toEqual([true, false]);
    expect(rings.bottom).toEqual([false, true]);
  });

  it("cut the ring that goes under clear of the other ring's stroke", () => {
    expect(rings.inkClears).toBeCloseTo(rings.edge, 6);
    expect(rings.emeraldClears).toBeCloseTo(rings.edge, 6);
  });
});
