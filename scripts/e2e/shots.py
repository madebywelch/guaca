from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path

from .scenarios import agent_id, between, open_agent, roster_status, said, settled, utc_ms
from .world import EVIDENCE, STAND_IN_KEY, STAND_IN_MODEL, Call, Failed, Reply, World, call, held, say

BRIEF = "the landing page has been slow since Friday. any idea why?"
FINDINGS = (
    "Found it. Friday shipped the full-size hero. Pip timed both builds. "
    "**Hero&nbsp;image:** 180&nbsp;KB → 2.4&nbsp;MB. **First paint on a phone:** 1.1&nbsp;s → 3.8&nbsp;s."
)
FIX = "ugh. can you fix it?"
FIXED = "I resized the hero and lazy-loaded the rest. First paint is **1.2 s**."
THANKS = "nice"
QUESTION = "Review the measure fix now, or wait for Monday's build?"
ANSWERS = ["Review now", "Wait for Monday"]
MEASURE = "Time first paint on a phone before and after Friday’s release."
TIMINGS = "Phone first paint: 1.1 s before Friday, 3.8 s after."
WREN_BRIEF = "Are the release notes ready?"
HERO_WIDTH, HERO_HEIGHT, HERO_SCALE = 1280, 800, 2.25
CROP_WIDTH, CROP_HEIGHT, CROP_SCALE = 575, 790, 2
CROP_FINDINGS_GAP = 6
CROP_BROWSER_FONT = 14

CAST = (
    ("Noor", "Home", "bean", "#858844", "Keep the household calendar."),
    ("Ines", "Home", "orb", "#b88738", "Keep track of travel plans."),
    ("Tamsin", "Home", "puck", "#4d8c80", "Look after household projects."),
    ("Dara", "Studio", "slab", "#b85f41", "Coordinate work on the site."),
    ("Pip", "Studio", "drop", "#547790", "Measure site performance."),
    ("Wren", "Studio", "egg", "#8d729b", "Maintain the site."),
    ("Marlow", "Studio", "lobe", "#587d5a", "Prepare the studio’s portfolio."),
)

ROSTER = {
    "Noor": ("Has a result", "idle"),
    "Ines": ("Paused", "paused"),
    "Tamsin": ("Idle", "idle"),
    "Dara": ("Has a question", "blocked"),
    "Pip": ("Has a result", "idle"),
    "Wren": ("Has a result", "pleased"),
    "Marlow": ("Working", "thinking"),
}


def clock_library() -> Path:
    if sys.platform != "linux":
        raise Failed("Run screenshot staging on Linux with libfaketime installed.")
    if override := os.environ.get("LIBFAKETIME"):
        candidates = [Path(override)]
    else:
        candidates = [
            path for name in ("libfaketimeMT.so.1", "libfaketime.so.1")
            for root in (Path("/usr/lib"), Path("/usr/local/lib"))
            for pattern in (f"*/faketime/{name}", f"faketime/{name}")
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
        "Wren": (WREN_BRIEF, "The notes are ready to share."),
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
            if c.last_user.endswith(THANKS):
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

        w.host.call("set_agent_paused", id=agents["Ines"], paused=True)
        for name in ("Noor", "Pip"):
            send(name, briefs[name][0])
        settled(w, 2)
        at(12)
        send("Dara", BRIEF)
        w.wait("Dara has handed work to Pip", lambda: any(
            one["from"] == "Dara" and one["to"] == "Pip" and one["text"] == MEASURE for one in between(w)))
        w.wait("Dara is ready for Pip’s timings", lambda: w.model.by("Dara")[-1]["answer"] == {})
        at(20)
        peer.set()
        w.wait("Dara has reported the findings", lambda: FINDINGS in said(w, "Dara"))
        settled(w, 3)
        at(34)
        send("Dara", FIX)
        settled(w, 4)
        at(37)
        send("Marlow", briefs["Marlow"][0])
        w.wait("Marlow is working", lambda: w.model.by("Marlow"))
        at(40, 45)
        send("Dara", THANKS)
        w.wait("Dara has asked Robert", lambda: w.host.scalar(
            "SELECT COUNT(*) FROM approvals WHERE state = 'pending'") == 1)
        at(41, 2)
    finally:
        peer.set()


def check_framing(w: World, hero: bool) -> None:
    arguments = [QUESTION, ANSWERS, FIX, FIXED.replace("**", ""), THANKS, 0 if hero else CROP_FINDINGS_GAP]
    facts = w.ui.evaluate(r"""
        ((prompt, choices, fix, fixed, thanks, findingsGap) => {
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
            const onScreen = (element, rect) => {
                if (getComputedStyle(element).display === 'contents') return onScreen(element.parentElement, rect);
                if (!visible(element)) return false;
                let {left, top, right, bottom} = rect;
                for (let ancestor = element.parentElement; ancestor; ancestor = ancestor.parentElement) {
                    const style = getComputedStyle(ancestor);
                    const clip = ancestor.getBoundingClientRect();
                    if (style.overflowX !== 'visible') {
                        left = Math.max(left, clip.left);
                        right = Math.min(right, clip.right);
                    }
                    if (style.overflowY !== 'visible') {
                        top = Math.max(top, clip.top);
                        bottom = Math.min(bottom, clip.bottom);
                    }
                }
                return Math.max(left, bounds.left) < Math.min(right, bounds.right)
                    && Math.max(top, bounds.top) < Math.min(bottom, bounds.bottom);
            };
            const text = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
            const range = document.createRange();
            const ctrl = [];
            for (let node = text.nextNode(); node; node = text.nextNode()) {
                const element = node.parentElement;
                if (element.closest('select, textarea')) continue;
                for (const match of node.data.matchAll(/Ctrl/g)) {
                    range.setStart(node, match.index);
                    range.setEnd(node, match.index + match[0].length);
                    if ([...range.getClientRects()].some(rect => onScreen(element, rect))) {
                        ctrl.push(node.data.trim());
                    }
                }
            }
            for (const field of document.querySelectorAll('select, input, textarea')) {
                const label = field.selectedOptions?.[0]?.textContent ?? (field.value || field.placeholder);
                if (label?.includes('Ctrl') && onScreen(field, field.getBoundingClientRect())) ctrl.push(label);
            }
            const question = log.querySelector('.ask--question[data-state="pending"]');
            const summary = question?.querySelector('.ask__summary');
            const buttons = [...(question?.querySelectorAll('button:enabled') ?? [])];
            const composer = document.querySelector('.composer');
            const foot = composer.querySelector('.composer__foot');
            const handoff = log.querySelector('.task-map__summary[aria-expanded="false"]');
            const messages = [...log.querySelectorAll('article.msg')];
            const bubble = message => message.querySelector('.msg__bubble, .result') ?? message;
            const turns = messages.filter(message => fits(bubble(message), transcript));
            const operator = message => message.hasAttribute('data-operator');
            const dara = message => message.querySelector('.msg__name')?.textContent === 'Dara';
            const roster = [...document.querySelectorAll('.roster__agent')].filter(row => fits(row, bounds));
            return {
                width: innerWidth,
                height: innerHeight,
                scale: devicePixelRatio,
                roster: roster.map(row => [row.querySelector('.roster__name').textContent,
                    [row.querySelector('.roster__status')?.textContent ?? (row.dataset.status === 'Idle' ? 'Idle' : null),
                        row.querySelector('.avatar')?.getAttribute('data-mood')]]),
                touch: matchMedia('(hover: none) and (pointer: coarse)').matches,
                prompt: fits(summary, transcript) && summary.textContent === prompt,
                answers: buttons.length === choices.length && buttons.every((button, index) =>
                    fits(button, transcript) && button.textContent === choices[index]),
                question: fits(question, transcript),
                composer: fits(composer, bounds) && fits(composer.querySelector('textarea'), bounds),
                foot: fits(foot, bounds) && foot.innerText.trim() === 'Tab to answer Dara',
                findings: turns.some(message => {
                    const text = message.innerText.replaceAll('\u00a0', ' ');
                    return dara(message)
                        && bubble(message).getBoundingClientRect().top >= transcript.top + findingsGap
                        && text.includes('Found it.')
                        && text.includes('Hero image: 180 KB → 2.4 MB')
                        && text.includes('First paint on a phone: 1.1 s → 3.8 s');
                }),
                handoff: fits(handoff, transcript) && handoff.innerText.includes('Hand-off complete')
                    && handoff.innerText.includes('1 of 1 answered'),
                turns: turns.map(operator),
                fix: turns.some(message => operator(message) && message.innerText.includes(fix)),
                fixed: turns.some(message => dara(message) && message.innerText.includes(fixed)),
                thanks: turns.some(message => operator(message)
                    && message.querySelector('.msg__brief')?.innerText.trim() === thanks),
                atEnd: Math.abs(log.scrollHeight - log.clientHeight - log.scrollTop) <= 1,
                bottomClipped: messages.some(message => {
                    const {top, bottom} = message.getBoundingClientRect();
                    return top < transcript.bottom && bottom > transcript.bottom;
                }),
                ctrl,
            };
        })
    """ + f"(...{json.dumps(arguments)})")
    frame = (HERO_WIDTH, HERO_HEIGHT, HERO_SCALE) if hero else (CROP_WIDTH, CROP_HEIGHT, CROP_SCALE)
    w.check("the window is framed at the required size",
            tuple(facts[key] for key in ("width", "height", "scale")) == frame)
    w.check("the open question, both answers and the composer are visible",
            facts["question"] and facts["prompt"] and facts["answers"] and facts["composer"])
    w.check("no visible text reads Ctrl", not facts["ctrl"], observed=facts["ctrl"])
    w.check("Dara’s findings and both measurements are fully visible", facts["findings"])
    w.check("no message is clipped at the bottom", not facts["bottomClipped"])
    roster = {name: tuple(state) for name, state in facts["roster"]}
    planned = ROSTER if hero else {**ROSTER, "Wren": ("Idle", "idle")}
    w.check("the seven visible roster faces show their planned statuses and moods",
            len(facts["roster"]) == len(planned) and len({mood for _, mood in roster.values()}) >= 4
            and roster == planned, observed=roster)
    if hero:
        w.check("the composer foot shows Tab to answer Dara", facts["foot"])
        w.check("the completed hand-off to Pip is fully visible", facts["handoff"])
        turns = facts["turns"]
        w.check("at least five alternating turns are fully visible",
                len(turns) >= 5 and all(a != b for a, b in zip(turns, turns[1:])))
    else:
        w.check("the crop has touch input", facts["touch"])
        w.check("the transcript is scrolled to the end", facts["atEnd"])
        w.check("the request for a fix, Dara’s reply and nice are fully visible",
                facts["fix"] and facts["fixed"] and facts["thanks"])


def capture(directory: Path, library: Path, binary: Path) -> None:
    w = World("shots", 1, EVIDENCE, binary=binary)
    marlow = threading.Event()
    try:
        morning(w, library, marlow)
        ui = w.open_browser()
        ui.clock(utc_ms(2026, 6, 16, 9, 41, 2), frozen=True)
        directory.mkdir(parents=True, exist_ok=True)
        for suffix, width, height, scale in (("transcript", CROP_WIDTH, CROP_HEIGHT, CROP_SCALE),
                                             ("hero-wide", HERO_WIDTH, HERO_HEIGHT, HERO_SCALE)):
            hero = suffix == "hero-wide"
            ui.send("Emulation.setDeviceMetricsOverride", {
                "width": width, "height": height, "deviceScaleFactor": scale, "mobile": False,
            })
            ui.send("Emulation.setTouchEmulationEnabled", {"enabled": not hero})
            ui.send("Page.setFontSizes", {"fontSizes": {"standard": 16 if hero else CROP_BROWSER_FONT}})
            ui.send("Emulation.setEmulatedMedia", {"features": [
                {"name": "prefers-reduced-motion", "value": "reduce"},
            ]})
            prefs = {"uiScale": 90, "readingSize": 18 if hero else 15}
            ui.evaluate(f"localStorage.setItem('guac.prefs', JSON.stringify({json.dumps(prefs)}))")
            opening = ui.evaluate("performance.timeOrigin")
            events_before_reload = len(w.events)
            ui.evaluate("location.reload()")
            w.wait("the workspace starts with the morning clock", lambda: ui.evaluate("performance.timeOrigin") != opening
                   and ui.find("button", "App settings"))
            open_agent(w, "Dara")
            w.wait("the review question and its two answers are drawn", lambda: all(
                ui.find("button", answer) for answer in ANSWERS))
            w.wait("Dara is waiting for an answer", lambda: ui.find("button", "Stop"))
            if hero:
                w.wait("the hero is connected to live activity", lambda: any(
                    event["type"] == "liveSnapshot" for event in w.events[events_before_reload:]))
                w.host.call("send_message", agentId=agent_id(w, "Wren"), text=WREN_BRIEF)
                w.wait("all seven roster states and the question count are drawn", lambda:
                       all(roster_status(w, name) == status for name, (status, _) in ROSTER.items())
                       and ui.find("button", "For you, 1 question"))
                w.wait("the hand-off summary is drawn", lambda: ui.find("button", "Hand-off complete", exact=False))
            ui.click("heading", "Dara")

            for theme, scheme in (("paper", "light"), ("ink", "dark")):
                ui.send("Emulation.setEmulatedMedia", {"features": [
                    {"name": "prefers-color-scheme", "value": scheme},
                    {"name": "prefers-reduced-motion", "value": "reduce"},
                ]})
                w.wait(f"the {theme} surface is drawn", lambda: ui.evaluate(
                    "document.documentElement.dataset.surface") == scheme)
                ui.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": 0, "y": 0})
                ui.evaluate("""document.fonts.ready.then(() => new Promise(done => {
                    requestAnimationFrame(() => requestAnimationFrame(() => {
                        const log = document.querySelector('[role=log]');
                        log.scrollTo(0, log.scrollHeight);
                        requestAnimationFrame(done);
                    }));
                }))""", await_promise=True)
                check_framing(w, hero)
                ui.screenshot(directory / f"{theme}-{suffix}.png")
        w.check("all model calls were scripted", not w.model.unscripted)
    finally:
        marlow.set()
        w.close()
