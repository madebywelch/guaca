from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path

from .scenarios import between, open_agent, roster_status, said, settled, utc_ms
from .world import EVIDENCE, STAND_IN_KEY, STAND_IN_MODEL, Call, Failed, Reply, World, call, held, say

BRIEF = "the landing page has been slow since Friday. any idea why?"
FINDINGS = (
    "Found it. Friday shipped the full-size hero. Pip timed both builds.\n\n"
    "- **Hero image:** 180 KB → 2.4 MB\n"
    "- **First paint on a phone:** 1.1 s → 3.8 s"
)
FIX = "ugh. can you fix it?"
FIXED = "I resized the hero and lazy-loaded the rest. First paint is **1.2 s**."
QUESTION = "Review the measure fix now, or wait for Monday's build?"
ANSWERS = ["Review now", "Wait for Monday"]
MEASURE = "Time first paint on a phone before and after Friday’s release."
TIMINGS = "Phone first paint: 1.1 s before Friday, 3.8 s after."

CAST = (
    ("Noor", "Home", "bean", "#858844", "Keep the household calendar."),
    ("Ines", "Home", "orb", "#b88738", "Keep track of travel plans."),
    ("Tamsin", "Home", "puck", "#4d8c80", "Look after household projects."),
    ("Dara", "Studio", "slab", "#b85f41", "Coordinate work on the site."),
    ("Pip", "Studio", "drop", "#547790", "Measure site performance."),
    ("Wren", "Studio", "egg", "#8d729b", "Maintain the site."),
    ("Marlow", "Studio", "lobe", "#587d5a", "Prepare the studio’s portfolio."),
)


def clock_library() -> Path:
    if sys.platform != "linux":
        raise Failed("Run screenshot staging on Linux with libfaketime installed.")
    if override := os.environ.get("LIBFAKETIME"):
        candidates = [Path(override)]
    else:
        candidates = [
            path for root in (Path("/usr/lib"), Path("/usr/local/lib"))
            for pattern in ("*/faketime/libfaketime.so.1", "faketime/libfaketime.so.1")
            for path in sorted(root.glob(pattern))
        ]
    for path in candidates:
        if path.is_file():
            return path.resolve()
    raise Failed("Install libfaketime or set LIBFAKETIME to the path of libfaketime.so.1.")


def morning(w: World, library: Path, marlow: threading.Event) -> None:
    clock = w.scratch / "morning"

    def at(minute: int, second: int = 0) -> None:
        next_time = clock.with_suffix(".next")
        next_time.write_text(f"2026-06-16 09:{minute:02d}:{second:02d}\n")
        next_time.replace(clock)

    peer = threading.Event()
    briefs = {
        "Noor": ("Did the delivery window change?", "It’s still between 11 and noon."),
        "Pip": ("How did the checkout page do?", "First paint held at 1.3 s on the test phone."),
        "Wren": ("Are the release notes ready?", "The notes are ready to share."),
        "Marlow": ("Can you pick three projects for the portfolio?", "I’ve picked three projects."),
    }

    def script(c: Call) -> Reply | None:
        if c.speaker == "Dara":
            if c.last_user.endswith(BRIEF):
                if c.tool_results():
                    return say("")
                return call("send_message", to=["Pip"], text=MEASURE, intent="work")
            if TIMINGS in c.last_user:
                return say(FINDINGS)
            if c.last_user.endswith(FIX):
                return say(FIXED)
            if c.last_user.endswith("nice"):
                return call("ask_operator", question=QUESTION, options=ANSWERS)
        if c.speaker == "Pip" and MEASURE in c.last_user:
            return held(peer, say(TIMINGS))
        if c.speaker in briefs:
            brief, reply = briefs[c.speaker]
            if c.last_user.endswith(brief):
                return held(marlow, say(reply)) if c.speaker == "Marlow" else say(reply)
        return None

    w.model.script = script
    at(4)
    w.host.env.update(
        LD_PRELOAD=str(library),
        FAKETIME_TIMESTAMP_FILE=str(clock),
        FAKETIME_NO_CACHE="1",
        FAKETIME_DONT_FAKE_MONOTONIC="1",
    )
    try:
        w.start(browser=False)
        home, = w.host.call("list_groups")
        w.host.call("update_group", id=home["id"], draft={"name": "Home"})
        studio = w.host.call("create_group", draft={"name": "Studio"})
        w.host.call("update_settings", patch={
            "operatorName": "Robert", "baseUrl": w.model.base,
            "provider": "compatible", "apiKey": STAND_IN_KEY, "defaultModel": STAND_IN_MODEL,
        })
        groups = {"Home": home["id"], "Studio": studio["id"]}
        agents = {}
        for name, group, avatar, color, instructions in CAST:
            agents[name] = w.host.call("create_agent", draft={
                "groupId": groups[group], "name": name, "avatar": avatar, "color": color,
                "systemPrompt": instructions, "model": "",
            })["id"]

        def send(name: str, message: str) -> None:
            w.host.call("send_message", agentId=agents[name], text=message)

        for name in ("Noor", "Pip", "Wren"):
            send(name, briefs[name][0])
        settled(w, 3)
        at(12)
        send("Dara", BRIEF)
        w.wait("Dara has handed work to Pip", lambda: any(
            one["from"] == "Dara" and one["to"] == "Pip" and one["text"] == MEASURE for one in between(w)))
        w.wait("Dara is ready for Pip’s timings", lambda: w.model.by("Dara")[-1]["answer"] == {})
        at(20)
        peer.set()
        w.wait("Dara has reported the findings", lambda: FINDINGS in said(w, "Dara"))
        settled(w, 4)
        at(34)
        send("Dara", FIX)
        settled(w, 5)
        at(37)
        send("Marlow", briefs["Marlow"][0])
        w.wait("Marlow is working", lambda: w.model.by("Marlow"))
        at(40, 45)
        send("Dara", "nice")
        w.wait("Dara has asked Robert", lambda: w.host.scalar(
            "SELECT COUNT(*) FROM approvals WHERE state = 'pending'") == 1)
        at(41, 2)

        w.check("all model calls were scripted", not w.model.unscripted)
    finally:
        peer.set()


def check_framing(w: World, hero: bool) -> None:
    facts = w.ui.evaluate(r"""
        ((prompt, choices) => {
            const log = document.querySelector('[role=log]');
            const pane = log.getBoundingClientRect();
            const bounds = {left: 0, top: 0, right: innerWidth, bottom: innerHeight};
            const transcript = {
                left: Math.max(pane.left, bounds.left),
                top: Math.max(pane.top + parseFloat(getComputedStyle(log).scrollPaddingTop), bounds.top),
                right: Math.min(pane.right, bounds.right),
                bottom: Math.min(pane.bottom, bounds.bottom),
            };
            const visible = element => element?.checkVisibility({opacityProperty: true, visibilityProperty: true});
            const fits = (element, box) => {
                if (!visible(element)) return false;
                const {left, top, right, bottom} = element.getBoundingClientRect();
                return left >= box.left && top >= box.top && right <= box.right && bottom <= box.bottom;
            };
            const question = log.querySelector('.ask--question[data-state="pending"]');
            const summary = question?.querySelector('.ask__summary');
            const buttons = [...(question?.querySelectorAll('button:enabled') ?? [])];
            const composer = document.querySelector('.composer');
            const handoff = log.querySelector('.task-map__summary[aria-expanded="false"]');
            const picker = document.querySelector('.roster__compact');
            const messages = [...log.querySelectorAll('article.msg')];
            const turns = messages.filter(message => fits(message.querySelector('.msg__bubble, .result') ?? message, transcript));
            return {
                width: innerWidth,
                height: innerHeight,
                pixels: Math.round(innerWidth * devicePixelRatio),
                prompt: fits(summary, transcript) && summary.textContent === prompt,
                answers: buttons.length === choices.length && buttons.every((button, index) =>
                    fits(button, transcript) && button.textContent === choices[index]),
                question: fits(question, transcript),
                composer: fits(composer, bounds) && fits(composer.querySelector('textarea'), bounds),
                findings: turns.some(message => message.querySelector('.msg__name')?.textContent === 'Dara'
                    && message.innerText.includes('Found it.')
                    && message.innerText.includes('Hero image: 180 KB → 2.4 MB')
                    && message.innerText.includes('First paint on a phone: 1.1 s → 3.8 s')),
                handoff: fits(handoff, transcript) && handoff.innerText.includes('Hand-off complete')
                    && handoff.innerText.includes('1 of 1 answered'),
                turns: turns.map(message => message.hasAttribute('data-operator')),
                bottomClipped: messages.some(message => {
                    const {top, bottom} = message.getBoundingClientRect();
                    return top < transcript.bottom && bottom > transcript.bottom;
                }),
                keyHints: [...document.querySelectorAll('kbd, .composer__foot')].some(visible)
                    || (visible(picker) && /\((Ctrl\+|⌘)/.test(picker.selectedOptions[0]?.textContent ?? '')),
            };
        })
    """ + f"({json.dumps(QUESTION)}, {json.dumps(ANSWERS)})")
    width, height, pixels = (facts[key] for key in ("width", "height", "pixels"))
    w.check("the window is framed at the required size", (
        1104 <= width <= 1280 and width * 5 == height * 8 and pixels >= 2208 if hero
        else (width, height, pixels) == (575, 335, 1150)))
    w.check("the open question, both answers and the composer are visible",
            facts["prompt"] and facts["answers"] and facts["composer"] and (not hero or facts["question"]))
    w.check("no keyboard hints are visible", not facts["keyHints"])
    if hero:
        w.check("Dara’s findings and both measurements are fully visible", facts["findings"])
        w.check("the completed hand-off to Pip is fully visible", facts["handoff"])
        turns = facts["turns"]
        w.check("at least five alternating turns are fully visible and none is clipped at the bottom",
                len(turns) >= 5 and all(a != b for a, b in zip(turns, turns[1:])) and not facts["bottomClipped"])


def capture(directory: Path, library: Path, binary: Path) -> None:
    w = World("shots", 1, EVIDENCE, binary=binary)
    marlow = threading.Event()
    try:
        morning(w, library, marlow)
        ui = w.open_browser()
        ui.clock(utc_ms(2026, 6, 16, 9, 41, 2), frozen=True)
        directory.mkdir(parents=True, exist_ok=True)
        states = {"Noor": "Has a result", "Pip": "Has a result", "Wren": "Has a result",
                  "Dara": "Has a question", "Marlow": "Working", "Ines": "Idle", "Tamsin": "Idle"}
        for suffix, width, height, scale in (("transcript", 575, 335, 2), ("hero-wide", 1280, 800, 2.25)):
            hero = suffix == "hero-wide"
            ui.send("Emulation.setDeviceMetricsOverride", {
                "width": width, "height": height, "deviceScaleFactor": scale, "mobile": False,
            })
            ui.send("Emulation.setTouchEmulationEnabled", {"enabled": not hero})
            ui.send("Emulation.setEmulatedMedia", {"features": [
                {"name": "prefers-reduced-motion", "value": "reduce"},
            ]})
            if hero:
                ui.evaluate("localStorage.setItem('guac.prefs', JSON.stringify({uiScale: 90, readingSize: 18}))")
            opening = ui.evaluate("performance.timeOrigin")
            ui.evaluate("location.reload()")
            w.wait("the workspace starts with the morning clock", lambda: ui.evaluate("performance.timeOrigin") != opening
                   and ui.find("button", "App settings"))
            open_agent(w, "Dara")
            w.wait("the review question and its two answers are drawn", lambda: all(
                ui.find("button", answer) for answer in ANSWERS))
            if hero:
                w.wait("all seven roster states and the question count are drawn", lambda:
                       all(roster_status(w, name) == state for name, state in states.items())
                       and ui.find("button", "For you, 1 question"))
                w.wait("the hand-off summary is drawn", lambda: ui.find("button", "Hand-off complete", exact=False))

            for theme, scheme in (("paper", "light"), ("ink", "dark")):
                ui.send("Emulation.setEmulatedMedia", {"features": [
                    {"name": "prefers-color-scheme", "value": scheme},
                    {"name": "prefers-reduced-motion", "value": "reduce"},
                ]})
                w.wait(f"the {theme} surface is drawn", lambda: ui.evaluate(
                    "document.documentElement.dataset.surface") == scheme)
                ui.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": 0, "y": 0})
                ui.evaluate("document.activeElement?.blur()")
                block = "end" if hero else "start"
                ui.evaluate(f"""document.fonts.ready.then(() => new Promise(done => {{
                    document.querySelector('.composer__foot')?.style.setProperty('display', 'none');
                    requestAnimationFrame(() => requestAnimationFrame(() => {{
                        document.querySelector('[role=log] .ask--question').scrollIntoView({{block: '{block}'}});
                        requestAnimationFrame(done);
                    }}));
                }}))""", await_promise=True)
                check_framing(w, hero)
                ui.screenshot(directory / f"{theme}-{suffix}.png")
    finally:
        marlow.set()
        w.close()
