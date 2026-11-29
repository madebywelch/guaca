from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

from .scenarios import between, open_agent, roster_status, said, settled, utc_ms
from .world import EVIDENCE, STAND_IN_KEY, STAND_IN_MODEL, Call, Failed, Reply, World, call, held, say

BRIEF = "the landing page has been slow since Friday. any idea why?"
UPDATE = "I asked Pip to time both builds."
PHONES = "is it just on phones?"
FINDINGS = (
    "Found it. Friday’s build shipped the full-size hero image.\n\n"
    "- **Hero image:** 180 KB → 2.4 MB\n"
    "- **First paint on a phone:** 1.1 s → 3.8 s"
)
FIX = "ugh. can you fix it?"
FIXED = "I resized the hero and lazy-loaded the other images. First paint is back to **1.2 s**."
QUESTION = "Review the measure fix now, or wait for Monday's build?"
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

    lead, peer = threading.Event(), threading.Event()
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
                    return held(lead, say(UPDATE))
                return call("send_message", to=["Pip"], text=MEASURE, intent="work")
            if TIMINGS in c.last_user:
                return say(FINDINGS)
            if c.last_user.endswith(PHONES):
                return say("Desktop is slower too, but the phone takes the biggest hit.")
            if c.last_user.endswith(FIX):
                return say(FIXED)
            if c.last_user.endswith("nice"):
                return call("ask_operator", question=QUESTION, options=["Review now", "Wait for Monday"])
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
            one["text"] == MEASURE for one in between(w)))
        at(14)
        lead.set()
        w.wait("Dara has posted an update", lambda: UPDATE in said(w, "Dara"))
        at(20)
        peer.set()
        w.wait("Dara has reported the findings", lambda: FINDINGS in said(w, "Dara"))
        settled(w, 4)
        at(24)
        send("Dara", PHONES)
        settled(w, 5)
        at(34)
        send("Dara", FIX)
        settled(w, 6)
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
        lead.set()
        peer.set()


def capture(directory: Path, library: Path, binary: Path) -> None:
    w = World("shots", 1, EVIDENCE, binary=binary)
    marlow = threading.Event()
    try:
        morning(w, library, marlow)
        ui = w.open_browser()
        ui.send("Emulation.setEmulatedMedia", {"features": [
            {"name": "prefers-reduced-motion", "value": "reduce"},
        ]})
        ui.clock(utc_ms(2026, 6, 16, 9, 41, 2), frozen=True)
        opening = ui.evaluate("performance.timeOrigin")
        ui.evaluate("location.reload()")
        w.wait("the workspace starts with the morning clock", lambda: ui.evaluate("performance.timeOrigin") != opening
               and ui.find("button", "App settings"))
        directory.mkdir(parents=True, exist_ok=True)
        open_agent(w, "Dara")
        w.wait("the review question and its two answers are drawn", lambda: ui.find("button", "Review now")
               and ui.find("button", "Wait for Monday") and ui.find("button", "For you, 1 question"))
        states = {"Noor": "Has a result", "Pip": "Has a result", "Wren": "Has a result",
                  "Dara": "Has a question", "Marlow": "Working", "Ines": "Idle", "Tamsin": "Idle"}
        w.wait("all seven roster states are drawn",
               lambda: all(roster_status(w, name) == state for name, state in states.items()))
        for theme, scheme in (("paper", "light"), ("ink", "dark")):
            ui.send("Emulation.setEmulatedMedia", {"features": [
                {"name": "prefers-color-scheme", "value": scheme},
                {"name": "prefers-reduced-motion", "value": "reduce"},
            ]})
            w.wait(f"the {theme} surface is drawn", lambda: ui.evaluate(
                "document.documentElement.dataset.surface") == scheme)
            for suffix, width, height, scale in (("hero-wide", 2160, 1350, 4 / 3), ("transcript", 1150, 670, 2)):
                ui.send("Emulation.setDeviceMetricsOverride", {
                    "width": width, "height": height, "deviceScaleFactor": scale, "mobile": False,
                })
                full = suffix == "hero-wide"
                ui.click("button", "Show map" if full else "Hide map", exact=False)
                ui.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": 0, "y": 0})
                ui.evaluate("document.activeElement?.blur()")
                ui.evaluate("""document.fonts.ready.then(() => new Promise(done => {
                    requestAnimationFrame(() => requestAnimationFrame(() => {
                        const log = document.querySelector('[role=log]');
                        log.scrollTop = log.scrollHeight;
                        requestAnimationFrame(done);
                    }));
                }))""", await_promise=True)
                if full:
                    w.check("the whole conversation and Pip’s returned result fit", ui.evaluate("""
                        (() => {
                            const log = document.querySelector('[role=log]');
                            const pane = log.getBoundingClientRect();
                            const messages = [...log.querySelectorAll('article.msg')];
                            return messages.length >= 8 && !!log.querySelector('.task-map__reply')
                                && messages.every(message => {
                                    const row = message.getBoundingClientRect();
                                    return row.top >= pane.top && row.bottom <= pane.bottom;
                                });
                        })()
                    """))
                ui.screenshot(directory / f"{theme}-{suffix}.png")
    finally:
        marlow.set()
        w.close()
