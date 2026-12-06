import base64
import importlib.util
import json
import math
import re
import sys
from pathlib import Path

from fontTools.misc.transform import Transform
from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer

ROOT = Path(__file__).resolve().parents[2]
HERE = ROOT / "design" / "wordmarks"
FONTS = ROOT / "node_modules" / "@fontsource-variable"


def covers(face: str, text: str) -> bool:
    found = re.search(r"unicode-range: ([^;]+);", face)
    if not found:
        return True
    spans = []
    for part in found.group(1).split(","):
        low, _, high = part.strip().removeprefix("U+").partition("-")
        spans.append((int(low, 16), int(high or low, 16)))
    return all(any(low <= ord(ch) <= high for low, high in spans) for ch in text)


def reading_face() -> Path:
    tokens = re.search(r"^:root \{\n(.*?)^\}$", (ROOT / "src" / "styles.css").read_text(), re.M | re.S)
    family = tokens and re.search(r'^  --font-read: "([^"]+)"', tokens.group(1), re.M)
    if not family:
        raise SystemExit("src/styles.css has no --font-read naming a family in its first :root block")
    page = (ROOT / "src" / "page.ts").read_text()
    for sheet in re.findall(r'^import "(@fontsource-variable/[^"]+)";$', page, re.M):
        css = ROOT / "node_modules" / (sheet if sheet.endswith(".css") else f"{sheet}/index.css")
        for face in re.findall(r"@font-face \{(.*?)\}", css.read_text(), re.S):
            if (f"font-family: '{family.group(1)}';" in face and "font-style: normal;" in face
                    and covers(face, "Guaca guaca")):
                return css.parent / re.search(r"src: url\(\./([^)]+)\)", face).group(1)
    raise SystemExit(f"src/page.ts loads no upright Latin face of {family.group(1)}, "
                     "the --font-read family in src/styles.css")


READING = reading_face()
SILHOUETTES = json.loads((ROOT / "node_modules" / ".cache" / "silhouettes.json").read_text())

SURFACE = {"ground": "rail-ground", "edge": "rail-edge", "raised": "rail-raised", "ink": "rail-text",
           "muted": "rail-muted", "amber": "attention", "emerald": "ok"}


def surface(css: str, selector: str) -> dict[str, str]:
    block = re.search(rf"^{re.escape(selector)} \{{\n(.*?)^\}}", css, re.M | re.S)
    if block is None:
        raise SystemExit(f"src/styles.css has no {selector} block to read the wordmarks' colors from")
    tokens = dict(re.findall(r"^\s*--([a-z-]+): (#[0-9a-fA-F]{6});$", block.group(1), re.M))
    missing = [f"--{name}" for name in SURFACE.values() if name not in tokens]
    if missing:
        raise SystemExit(f"src/styles.css has no {', '.join(missing)} in its {selector} block, "
                         "and the wordmarks are drawn in it")
    return {key: tokens[name] for key, name in SURFACE.items()}


STYLES = (ROOT / "src" / "styles.css").read_text()
PAPER = surface(STYLES, ":root")
DARK = surface(STYLES, ':root[data-surface="dark"]')


def num(v: float) -> str:
    return f"{v:.1f}".rstrip("0").rstrip(".")


def bold():
    return instancer.instantiateVariableFont(TTFont(READING), {"wght": 700, "opsz": 14})


B700 = bold()


def glyph(font, ch: str, x: float = 0, baseline: float = 0, scale: float = 1):
    gs = font.getGlyphSet()
    g = gs[font.getBestCmap()[ord(ch)]]
    pen = SVGPathPen(gs, ntos=num)
    g.draw(TransformPen(pen, Transform(scale, 0, 0, -scale, x, baseline)))
    bounds = BoundsPen(gs)
    g.draw(bounds)
    return pen.getCommands(), g.width, bounds.bounds


def svg(x: float, y: float, w: float, h: float, body: str) -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{num(x)} {num(y)} {num(w)} {num(h)}" '
            f'width="{num(w)}" height="{num(h)}">{body}</svg>')


def load_icon():
    spec = importlib.util.spec_from_file_location("make_icon", ROOT / "scripts" / "make-icon.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ICON = load_icon()
TILE = {"ground": ICON.TOKENS["ground"], "edge": ICON.TOKENS["rule-hard"], "ink": ICON.TOKENS["text"],
        "emerald": ICON.TOKENS["ok"]}
INTER = instancer.instantiateVariableFont(
    TTFont(FONTS / "inter" / "files" / "inter-latin-opsz-normal.woff2"), {"wght": 650, "opsz": 32})
ZOOM = 10


def rings(c, dx=0.0, dy=0.0, k=ZOOM) -> str:
    r, w = ICON.ORBIT["radius"] * k, ICON.ORBIT["weight"] * k
    out = []
    for (cx, cy, start, end), ink in zip(ICON.ARCS, (c["ink"], c["emerald"])):
        x, y = dx + cx * k, dy + cy * k
        a = (x + r * math.cos(start), y + r * math.sin(start))
        b = (x + r * math.cos(end), y + r * math.sin(end))
        out.append(f'<path d="M{num(a[0])} {num(a[1])}A{num(r)} {num(r)} 0 1 1 {num(b[0])} {num(b[1])}" '
                   f'stroke="{ink}"/>')
    return f'<g fill="none" stroke-width="{num(w)}">{"".join(out)}</g>'


def orbit_box(k=ZOOM) -> tuple[float, float, float, float]:
    (ax, _), (bx, _) = ICON.orbit_centers()
    reach = ICON.ORBIT["radius"] + ICON.ORBIT["weight"] / 2
    return (ax - reach) * k, (ICON.GRID / 2 - reach) * k, (bx + reach) * k, (ICON.GRID / 2 + reach) * k


def twin_orbit(c=PAPER) -> str:
    x0, y0, x1, y1 = orbit_box()
    upem = INTER["head"].unitsPerEm
    height = y1 - y0
    scale = height / 1.32 / INTER["OS/2"].sxHeight
    baseline = (y0 + y1) / 2 + INTER["OS/2"].sxHeight * scale / 2
    x, track, letters, low = x1 + height * 0.42, -0.02 * upem * scale, [], y1
    for ch in "guaca":
        d, adv, (_, gy0, _, _) = glyph(INTER, ch, x, baseline, scale)
        letters.append(f'<path d="{d}"/>')
        low = max(low, baseline - gy0 * scale)
        x += adv * scale + track
    pad = ICON.ORBIT["weight"] * ZOOM / 2
    word = f'<g fill="{c["ink"]}">{"".join(letters)}</g>'
    return svg(x0 - pad, y0 - pad, x - track - x0 + 2 * pad, low - y0 + 2 * pad, rings(c) + word)


def orbit_mark(c=PAPER) -> str:
    x0, y0, x1, y1 = orbit_box()
    pad = ICON.ORBIT["weight"] * ZOOM / 2
    return svg(x0 - pad, y0 - pad, x1 - x0 + 2 * pad, y1 - y0 + 2 * pad, rings(c))


def orbit_tile() -> str:
    side = ICON.GRID * ZOOM
    k = ICON.SCALE * side / ZOOM
    shift = side / 2 - ICON.GRID / 2 * k * ZOOM
    corner, rim = side * 0.225, side * ICON.RIM / ICON.BOX
    body = (f'<rect width="{num(side)}" height="{num(side)}" rx="{num(corner)}" fill="{TILE["ground"]}"/>'
            f'<rect x="{num(rim / 2)}" y="{num(rim / 2)}" width="{num(side - rim)}" height="{num(side - rim)}" '
            f'rx="{num(corner - rim / 2)}" fill="none" stroke="{TILE["edge"]}" stroke-width="{num(rim)}"/>'
            f'<g transform="translate({num(shift)} {num(shift)}) scale({k:.4f})">{rings(TILE)}</g>')
    return svg(0, 0, side, side, body)


def conversation_g(c=PAPER) -> str:
    d, _, (x0, _, x1, _) = glyph(B700, "C", 0, 720)
    body = f'<path d="{d}" fill="{c["ink"]}"/>'
    top, bot = 295, 458
    left, right, r = (x0 + x1) / 2 - 20, x1 + 70, 52
    tail0, tail1, tip = right - 92, right - 160, bot + 96
    bubble = (f"M{num(left + r)} {top}H{num(right - r)}Q{num(right)} {top} {num(right)} {top + r}"
              f"V{bot - r}Q{num(right)} {bot} {num(right - r)} {bot}H{num(tail0)}L{num(tail1)} {tip}"
              f"V{bot}H{num(left + r)}Q{num(left)} {bot} {num(left)} {bot - r}V{top + r}"
              f"Q{num(left)} {top} {num(left + r)} {top}Z")
    body += f'<path d="{bubble}" fill="{c["amber"]}"/>'
    x, track, rest = right + 6, -22, []
    for ch in "uaca":
        d, adv, _ = glyph(B700, ch, x, 720)
        rest.append(f'<path d="{d}"/>')
        x += adv + track
    body += f'<g fill="{c["ink"]}">{"".join(rest)}</g>'
    return svg(x0 - 10, -20, x - track - x0 + 10, 760, body)


EYES = ((280, 1), (489, -1))


def eye_contact(c=PAPER, look=(10, 0)) -> str:
    r = 38
    lines = [
        f'<circle cx="50" cy="50" r="{r}"/>',
        '<path d="M88 12V94A38 38 0 0 1 17.1 113"/>',
        '<path d="M128 12V50A38 38 0 0 0 204 50M204 12V88"/>',
        f'<circle cx="280" cy="50" r="{r}"/><path d="M318 12V88"/>',
    ]
    a, cx = math.radians(52), 394
    ux, uy = cx + r * math.cos(a), 50 - r * math.sin(a)
    lines.append(f'<path d="M{num(ux)} {num(uy)}A38 38 0 1 0 {num(ux)} {num(100 - uy)}"/>')
    lines.append(f'<circle cx="489" cy="50" r="{r}"/><path d="M527 12V88"/>')
    strokes = (f'<g fill="none" stroke="{c["ink"]}" stroke-width="24" stroke-linecap="round">'
               + "".join(lines) + "</g>")
    dx, dy = look
    pupils = "".join(f'<circle class="pupil" data-face="{face}" cx="{num(x + dx * face)}" cy="{num(50 + dy)}" r="12.5"/>'
                     for x, face in EYES)
    return svg(-2, -2, 543, 148, strokes + f'<g fill="{c["ink"]}">{pupils}</g>')


CREW = (("G", "circle"), ("U", "square"), ("A", "drop"), ("C", "cloud"), ("A", "octagon"))
SETTLE = {"circle": 0, "square": 0, "octagon": 0, "drop": 6, "cloud": 3}


def shape(name: str, dx: float) -> tuple[str, float, float]:
    pts = SILHOUETTES[name]
    xs = [x for x, _ in pts]
    d = "M" + "L".join(f"{num(x + dx)} {num(y)}" for x, y in pts) + "Z"
    return d, min(xs), max(xs)


def crew(c=PAPER, gap=9, cap=44) -> str:
    s, edge, body = cap / 720, 0.0, []
    for ch, name in CREW:
        _, left, right = shape(name, 0)
        dx = edge - left
        d, _, _ = shape(name, dx)
        body.append(f'<path d="{d}" fill="{c["ink"]}"/>')
        _, _, (gx0, _, gx1, _) = glyph(B700, ch)
        x = dx + 50 - (gx1 - gx0) * s / 2 - gx0 * s
        d, _, _ = glyph(B700, ch, x, 50 + cap / 2 + SETTLE[name], s)
        body.append(f'<path d="{d}" fill="{c["ground"]}"/>')
        edge = dx + right + gap
    return svg(-2, -4, edge - gap + 4, 110, "".join(body))


SOFTEN = 26
KERN = {"gu": -70, "ua": -78, "ac": -66, "ca": -70}


def mashed(c=PAPER) -> str:
    x, prev, parts = 0.0, "", []
    for ch in "guaca":
        x += KERN.get(prev + ch, 0)
        d, adv, _ = glyph(B700, ch, x, 520)
        parts.append(f'<path d="{d}"/>')
        x, prev = x + adv, ch
    body = (f'<g fill="{c["ink"]}" stroke="{c["ink"]}" stroke-width="{SOFTEN}" stroke-linejoin="round">'
            + "".join(parts) + "</g>")
    return svg(0, -30, x + 20, 775, body)


def spline(pts, per):
    n = len(pts)
    at = lambda i: pts[max(0, min(n - 1, i))]
    out = []
    for i in range(n - 1):
        p0, p1, p2, p3 = at(i - 1), at(i), at(i + 1), at(i + 2)
        for j in range(per):
            s = j / per
            f = lambda a, b, c, d: 0.5 * (2 * b + (-a + c) * s + (2 * a - 5 * b + 4 * c - d) * s * s
                                          + (-a + 3 * b - 3 * c + d) * s ** 3)
            out.append((f(p0[0], p1[0], p2[0], p3[0]), f(p0[1], p1[1], p2[1], p3[1])))
    out.append(pts[-1])
    return out


def loop(pts, per):
    n = len(pts)
    out = []
    for i in range(n):
        p0, p1, p2, p3 = pts[(i - 1) % n], pts[i], pts[(i + 1) % n], pts[(i + 2) % n]
        for j in range(per):
            s = j / per
            f = lambda a, b, c, d: 0.5 * (2 * b + (-a + c) * s + (2 * a - 5 * b + 4 * c - d) * s * s
                                          + (-a + 3 * b - 3 * c + d) * s ** 3)
            out.append((f(p0[0], p1[0], p2[0], p3[0]), f(p0[1], p1[1], p2[1], p3[1])))
    return out


def stroke(center, widths) -> str:
    n = len(center)

    def tangent(i):
        a, b = center[max(0, i - 1)], center[min(n - 1, i + 1)]
        l = math.hypot(b[0] - a[0], b[1] - a[1]) or 1
        return (b[0] - a[0]) / l, (b[1] - a[1]) / l

    left, right = [], []
    for i in range(n):
        tx, ty = tangent(i)
        w, p = widths[i] / 2, center[i]
        left.append((p[0] - ty * w, p[1] + tx * w))
        right.append((p[0] + ty * w, p[1] - tx * w))

    def cap(i, forward):
        tx, ty = tangent(i)
        d, w, p = (1 if forward else -1), widths[i] / 2, center[i]
        nx, ny = (-ty, tx) if forward else (ty, -tx)
        return [(p[0] + (nx * math.cos(k / 6 * math.pi) + tx * d * math.sin(k / 6 * math.pi)) * w,
                 p[1] + (ny * math.cos(k / 6 * math.pi) + ty * d * math.sin(k / 6 * math.pi)) * w)
                for k in range(1, 6)]

    pts = left + cap(n - 1, True) + right[::-1] + cap(0, False)
    return "M" + "L".join(f"{num(x)} {num(y)}" for x, y in pts) + "Z"


BOWL = [(80, 24), (62, 6), (38, 2), (17, 16), (8, 44), (13, 74), (32, 95), (56, 97), (75, 82), (84, 58)]
LETTERS = {
    "g": [BOWL, [(83, -2), (86, 8), (87, 60), (86, 118), (78, 144), (58, 158), (34, 156), (16, 142)]],
    "u": [[(6, -1), (9, 8), (9, 58), (15, 86), (34, 100), (57, 95), (72, 74)],
          [(76, -1), (79, 8), (80, 60), (81, 94), (89, 102)]],
    "a": [BOWL, [(82, -1), (85, 8), (86, 60), (86, 94), (94, 102)]],
    "c": [[(78, 22), (62, 5), (38, 1), (16, 15), (7, 44), (11, 74), (30, 95), (55, 99), (77, 86)]],
}
ADVANCE = {"g": 104, "u": 100, "a": 104, "c": 90}
BOUNCE = (0, -2, 1, -1, 2)
TILT = (-1.5, 1.0, -0.5, 1.5, -1.0)


def brushed(ctrl, weight):
    c = spline(ctrl, 8)
    n, widths = len(c), []
    for i in range(n):
        a, b = c[max(0, i - 1)], c[min(n - 1, i + 1)]
        ty = (b[1] - a[1]) / (math.hypot(b[0] - a[0], b[1] - a[1]) or 1)
        s = i / (n - 1)
        press = 0.3 + 0.7 * max(0.0, min(1.0, ty + 0.1))
        taper = min(1, 0.35 + s / 0.06, 0.3 + (1 - s) / 0.1)
        widths.append(weight * press * taper)
    return c, widths


def drawn(c=PAPER, pigment="#F2D9BE", weight=17) -> str:
    x, ink, color = 0, [], []
    for i, ch in enumerate("guaca"):
        t = Transform().translate(x, BOUNCE[i]).translate(50, 50).rotate(math.radians(TILT[i])).translate(-50, -50)
        move = lambda pts: [t.transformPoint(p) for p in pts]
        for line in LETTERS[ch]:
            center, widths = brushed(line, weight)
            ink.append(f'<path d="{stroke(move(center), widths)}"/>')
        if ch in "ga":
            bowl = [(px + 5, py + 4) for px, py in move(loop(BOWL[1:], 6))]
            color.append('<path d="M' + "L".join(f"{num(px)} {num(py)}" for px, py in bowl) + 'Z"/>')
        x += ADVANCE[ch]
    return svg(-10, -12, x + 16, 184, f'<g fill="{pigment}">{"".join(color)}</g><g fill="{c["ink"]}">{"".join(ink)}</g>')


MARKS = [
    {
        "key": "twin-orbit", "name": "Twin Orbit", "rail": 18,
        "paper": twin_orbit, "dark": lambda: twin_orbit(DARK),
        "title": "Two agents, working as one.",
        "why": "Two rings that really interlock: the ink ring passes over the emerald one at the top and "
               "under it at the bottom, with a clear gap at each crossing. The rings are the app icon's, "
               "drawn by the same geometry in scripts/make-icon.py, and the word is Inter at 650, "
               "converted to outlines so it never depends on a font being installed.",
    },
    {
        "key": "conversation-g", "name": "Conversation G", "rail": 20,
        "paper": conversation_g, "dark": lambda: conversation_g(DARK),
        "title": "The icon starts the word.",
        "why": "The display face's own C, with the icon's reply bubble as the crossbar. The mark "
               "and the word stop being two things set side by side. In one color the bubble is just "
               "a crossbar, so it still reads as a G. The only one of the five that spends amber, and "
               "amber is the color that means the app wants something from you.",
    },
    {
        "key": "eye-contact", "name": "Eye contact", "rail": 23,
        "paper": eye_contact, "dark": lambda: eye_contact(DARK),
        "title": "The two a's look at each other.",
        "why": "Drawn from circles and one round stroke, like the cast. Each a's bowl is an eye, and "
               "the pupils meet across the c: agents talking to agents, which is what the shipped "
               "icon says with two bodies. The pupils can move. Put the pointer on this page and they "
               "follow it; in the rail they would turn to the operator when something is waiting.",
    },
    {
        "key": "crew", "name": "Crew", "rail": 28,
        "paper": crew, "dark": lambda: crew(DARK),
        "title": "Five letters, five shapes.",
        "why": "Each letter is knocked out of one of the silhouettes every creature is cut from: "
               "circle, square, drop, cloud, octagon. The outlines are sampled from silhouette.ts, not "
               "traced, so the wordmark is the cast standing in a row. The loudest of the five, and "
               "the one that needs the most height to read.",
    },
    {
        "key": "mashed", "name": "Mashed", "rail": 25,
        "paper": mashed, "dark": lambda: mashed(DARK),
        "title": "One mass, not five letters.",
        "why": "Literata Bold, softened by a round-joined stroke and kerned until the round "
               "letters touch. Straights keep a gap; rounds kiss. The most conventional of the five, "
               "and the one that holds up best at 16 pixels and on a favicon.",
    },
    {
        "key": "drawn", "name": "Drawn", "rail": 27,
        "paper": drawn, "dark": lambda: drawn(DARK, pigment="#5A4A3A"),
        "small": lambda: drawn(weight=23), "small_dark": lambda: drawn(DARK, pigment="#5A4A3A", weight=23),
        "title": "Lettered with the cast's brush.",
        "why": "Every stroke goes through the drawn cast's own stroke(): heavy downstrokes, pointed "
               "ends, pigment printed off the line in the bowls. The rail cut uses a heavier line, "
               "which is what hint() does for a creature drawn small. Only fits a workspace that has "
               "chosen the drawn cast.",
    },
]


def sized(markup: str, height: float) -> str:
    head, rest = markup.split(">", 1)
    vb = head.split('viewBox="')[1].split('"')[0].split()
    w = float(vb[2]) * height / float(vb[3])
    head = head.split(' width="')[0] + f' width="{num(w)}" height="{num(height)}"'
    return f"{head}>{rest}"


def font_face(family: str, path: Path, weights: str = "100 900") -> str:
    data = base64.b64encode(path.read_bytes()).decode()
    return (f'@font-face{{font-family:"{family}";font-style:normal;font-weight:{weights};'
            f'src:url(data:font/woff2;base64,{data}) format("woff2");}}')


def rail(markup: str, surface: dict, label: str) -> str:
    return (f'<div class="rail" style="--g:{surface["ground"]};--e:{surface["edge"]};--r:{surface["raised"]};'
            f'--t:{surface["ink"]};--m:{surface["muted"]}" aria-label="{label}">'
            f'<div class="brand">{markup}<span class="plus">+</span></div>'
            '<div class="row">Research crew</div><div class="row muted">Scout</div></div>')


CURRENT = '<span class="current">guaca</span>'


def page(marks) -> str:
    sections = []
    for i, m in enumerate(marks):
        small, small_dark = m.get("small", m["paper"])(), m.get("small_dark", m["dark"])()
        sections.append(f"""
<section id="{m['key']}">
  <header><span>GUACA / WORDMARKS</span><span>{i + 3:02d}&nbsp;&nbsp;&nbsp;{m['name']}</span></header>
  <div class="hero">{sized(m['paper'](), 200)}</div>
  <div class="foot">
    <div class="why"><h2>{m['title']}</h2><p>{m['why']}</p></div>
    <div class="in-rail"><h3>IN THE RAIL, 1X</h3><div class="rails">
      {rail(sized(small, m['rail']), PAPER, 'Paper')}{rail(sized(small_dark, m['rail']), DARK, 'Dark')}
    </div></div>
  </div>
</section>""")
    cast = [("Current", CURRENT)] + [(m["name"], sized(m.get("small", m["paper"])(), m["rail"])) for m in marks]
    lineup = "".join(f"<figure><figcaption>{name}</figcaption>{rail(markup, PAPER, name)}</figure>"
                     for name, markup in cast)
    fonts = "\n".join([
        font_face("Literata", READING, "200 900"),
        font_face("Inter", FONTS / "inter" / "files" / "inter-latin-wght-normal.woff2"),
    ])
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Guaca wordmarks</title>
<style>
{fonts}
* {{ box-sizing: border-box; }}
body {{ margin: 0; background: #fff; color: {PAPER["ink"]}; font-family: Inter, system-ui, sans-serif;
  -webkit-font-smoothing: antialiased; }}
section, .lineup {{ width: 1440px; padding: 48px; display: flex; flex-direction: column; gap: 32px; }}
section + section, .lineup {{ border-top: 1px solid {PAPER["edge"]}; }}
header {{ display: flex; justify-content: space-between; font-size: 14px; line-height: 20px; color: {PAPER["muted"]}; }}
header span:first-child {{ letter-spacing: .12em; }}
.hero {{ height: 440px; background: {PAPER["ground"]}; display: flex; align-items: center; padding: 64px 96px; }}
.foot {{ display: flex; justify-content: space-between; gap: 64px; padding-top: 8px; }}
.why {{ width: 560px; }}
h2 {{ margin: 0 0 14px; font: 600 28px/34px "Literata"; }}
p {{ margin: 0; font-size: 18px; line-height: 28px; color: {PAPER["muted"]}; }}
h3 {{ margin: 0 0 14px; font-weight: 400; font-size: 14px; line-height: 20px; letter-spacing: .08em; color: {PAPER["muted"]}; }}
.rails, .lineup .rails {{ display: flex; gap: 16px; }}
.rail {{ width: 248px; background: var(--g); border: 1px solid var(--e); padding-bottom: 14px; color: var(--t); }}
.brand {{ display: flex; align-items: center; justify-content: space-between; padding: 36px 16px 14px; }}
.brand svg {{ display: block; }}
.plus {{ width: 26px; height: 26px; display: inline-flex; align-items: center; justify-content: center;
  border: 1px solid var(--e); background: var(--r); border-radius: 3px; font-size: 17px; }}
.row {{ padding: 6px 16px; font-size: 15px; line-height: 20px; }}
.row.muted {{ color: var(--m); }}
.current {{ font: 400 14px/20px "Literata"; letter-spacing: -0.02em; }}
.lineup .rails {{ flex-wrap: wrap; gap: 40px 48px; }}
figure {{ margin: 0; }}
figcaption {{ margin-bottom: 12px; font-size: 14px; line-height: 20px; color: {PAPER["muted"]}; }}
</style>
</head>
<body>
{"".join(sections)}
<div class="lineup" id="lineup">
  <header><span>GUACA / WORDMARKS</span><span>08&nbsp;&nbsp;&nbsp;All five, where they live</span></header>
  <div class="rails">{lineup}</div>
</div>
<script>
const ROOM = 10;
const pupils = [...document.querySelectorAll("#eye-contact .pupil, .rail .pupil")];
const rest = pupils.map((p) => [Number(p.getAttribute("cx")), Number(p.getAttribute("cy")), Number(p.dataset.face)]);
function look(event) {{
  pupils.forEach((p, i) => {{
    const [cx, cy, face] = rest[i];
    const home = cx - ROOM * face;
    if (!event) {{ p.setAttribute("cx", cx); p.setAttribute("cy", cy); return; }}
    const box = p.ownerSVGElement.getBoundingClientRect();
    const vb = p.ownerSVGElement.viewBox.baseVal;
    const k = vb.width / box.width;
    const dx = (event.clientX - box.left) * k + vb.x - home;
    const dy = (event.clientY - box.top) * k + vb.y - 50;
    const l = Math.hypot(dx, dy) || 1;
    const r = Math.min(ROOM, l);
    p.setAttribute("cx", home + (dx / l) * r);
    p.setAttribute("cy", 50 + (dy / l) * r);
  }});
}}
addEventListener("pointermove", look);
document.addEventListener("pointerleave", () => look(null));
</script>
</body>
</html>
"""


def main():
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT
    here = root / HERE.relative_to(ROOT)
    here.mkdir(parents=True, exist_ok=True)
    (here / "twin-orbit.mark.svg").write_text(orbit_mark() + "\n")
    (here / "twin-orbit.mark.dark.svg").write_text(orbit_mark(DARK) + "\n")
    (here / "twin-orbit.tile.svg").write_text(orbit_tile() + "\n")
    (root / "assets").mkdir(exist_ok=True)
    (root / "assets" / "app-icon.svg").write_text(orbit_tile() + "\n")
    for m in MARKS:
        (here / f"{m['key']}.svg").write_text(m["paper"]() + "\n")
        (here / f"{m['key']}.dark.svg").write_text(m["dark"]() + "\n")
        if "small" in m:
            (here / f"{m['key']}.small.svg").write_text(m["small"]() + "\n")
            (here / f"{m['key']}.small.dark.svg").write_text(m["small_dark"]() + "\n")
    (root / "design" / "wordmarks.html").write_text(page(MARKS))
    print(f"design/wordmarks.html and {len(list(here.glob('*.svg')))} SVGs in design/wordmarks/", file=sys.stderr)


if __name__ == "__main__":
    main()
