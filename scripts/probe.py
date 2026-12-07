#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import math
import os
import re
import secrets
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable

USAGE = """Run Guaca's Mac-only behavior as scenarios a machine can check.

    scripts/probe.py                       every scenario, three times each
    scripts/probe.py launch panel          some of them
    scripts/probe.py --runs 1 permission   once
    scripts/probe.py --no-build ...        reuse the last test build
    scripts/probe.py --list                what there is

Each scenario starts a scratch Host (the daemon, on loopback, with its own
data directory and a seeded workspace) and a test build of the app (its own
bundle identifier, a scratch home, launched in the background), drives it
through the probe's control channel, asks macOS what it did, and tears all of
it down. One JSON document comes out on stdout; the exit status is 1 if any
step failed. docs/PROBE.md says what each scenario proves and what it cannot.

Screen steps (pressing Allow on a permission prompt, clicking a banner,
capturing the test windows) need Accessibility and Screen Recording for the
app that runs this command. Without them those scenarios fail with that
reason; nothing here asks for either.
"""

ROOT = Path(__file__).resolve().parent.parent
TAURI = ROOT / "src-tauri"
BUILT_APP = TAURI / "target/debug/bundle/macos/Guaca Probe.app"
GUACAD = TAURI / "target/debug/guacad"
HELPER_SOURCE = ROOT / "scripts/probe/system.swift"
HELPER = TAURI / "target/probe/system"
APPS = TAURI / "target/probe/apps"
SEED = ROOT / ".claude/skills/run-guaca/seed.py"
LSREGISTER = (
    "/System/Library/Frameworks/CoreServices.framework/Frameworks/"
    "LaunchServices.framework/Support/lsregister"
)

IDENTIFIER = "com.madebywelch.guac.probe"
APP_NAME = "Guaca Probe"
AGENTS = ["Manager", "Researcher", "Critic", "Scribe"]
ONBOARDING = ("What would you like help with?", "Connect your AI", "Ready when you are.")
GROUP = "00000000-0000-4000-8000-000000000001"

DIALOG = ROOT / "src/components/SettingsPage.tsx"


def settings_copy() -> tuple[dict[str, str], str]:
    source = DIALOG.read_text()
    access = re.search(r"^const MAC_ACCESS: Record<NotificationAccess, string> = \{\n(.*?)^\};$", source, re.M | re.S)
    banner = re.search(r'^const TEST_NOTIFICATION = "([^"]+)";$', source, re.M)
    if access is None or banner is None:
        raise SystemExit(f"{DIALOG.relative_to(ROOT)} has no MAC_ACCESS or TEST_NOTIFICATION, which are the words"
                         " the probe expects the Notifications pane and the test banner to say")
    return dict(re.findall(r'^\s*(\w+):\s*"([^"]+)",$', access.group(1), re.M)), banner.group(1)


PANE, TEST_BODY = settings_copy()
SENT = "Sent. It should be on your screen now."

DELIVERY_TITLE = "Guaca probe: test notification"
DELIVERY_BODY = "Raised by scripts/probe.py while testing a build. Nothing needs you."

FAILURES = TAURI / "target/probe/failures"
DIAGNOSTIC_TIMEOUT = 1.0
EVIDENCE_BYTES = 256 * 1024
NATIVE_BYTES = 1024 * 1024
NATIVE_ROWS = 4096
PAGE_ROWS = 256
EVIDENCE_SNAPSHOTS = 16
HOST_LOG_BYTES = 8 * 1024
HOST_LOG_LINES = 60
NATIVE_PHASES = frozenset({
    "trace.opened", "notification.response",
    "notification.default", "notification.clicked", "window.open", "window.reveal",
    "toggle.enter", "toggle.return", "app.did_hide", "toggle.completed",
})
PAGE_PHASES = frozenset({
    "notification.clicked", "notification.missing", "notification.remembered", "reveal.agent",
    "select.requested", "select.invalid", "select.committed",
})


class Failed(Exception):
    pass


class Refused(Exception):
    pass


class Deferred(Exception):
    pass


def redact(text: str, secrets_: list[str]) -> str:
    for secret in secrets_:
        if secret:
            text = text.replace(secret, "<redacted>")
    return re.sub(r"#token=[^\s\"']+", "#token=<redacted>", text)


def wait_until(what: str, check: Callable[[], Any], timeout: float, every: float = 0.1) -> Any:
    deadline = time.monotonic() + timeout
    last = ""
    while True:
        try:
            value = check()
        except Failed:
            raise
        except Exception as error:
            value, last = None, str(error)
        if value:
            return value
        if time.monotonic() >= deadline:
            raise Failed(f"{what}: not within {timeout:g}s" + (f" (last: {last})" if last else ""))
        time.sleep(every)


def run(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, **kwargs)



def helper(*args: str) -> Any:
    if not HELPER.exists() or HELPER.stat().st_mtime < HELPER_SOURCE.stat().st_mtime:
        HELPER.parent.mkdir(parents=True, exist_ok=True)
        built = run(["swiftc", "-O", str(HELPER_SOURCE), "-o", str(HELPER)])
        if built.returncode != 0:
            raise Failed(f"could not build the system helper: {built.stderr.strip()[-400:]}")
    answer = run([str(HELPER), *args], timeout=30)
    if args[0] in REAL_INPUT:
        OWN_INPUT["at"] = time.monotonic()
    value = json.loads(answer.stdout.strip().splitlines()[-1]) if answer.stdout.strip() else None
    if answer.returncode != 0:
        raise Failed((value or {}).get("error") or answer.stderr.strip() or "the system helper failed")
    return value


def front() -> dict:
    return helper("front")


class FrontWatch:

    def __init__(self) -> None:
        helper("front")
        self.events: list[dict] = []
        self.proc = subprocess.Popen(
            [str(HELPER), "watch-front"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
        )
        assert self.proc.stdout
        first = json.loads(self.proc.stdout.readline())
        self.before = first["front"]
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self) -> None:
        assert self.proc.stdout
        for line in self.proc.stdout:
            self.events.append(json.loads(line))

    def activated(self, pid: int) -> bool:
        return any(event.get("pid") == pid for event in self.events)

    def stop(self) -> None:
        if self.proc.poll() is None:
            assert self.proc.stdin
            self.proc.stdin.close()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()


class UnifiedLog:

    def __init__(self, path: Path, predicate: str) -> None:
        self.path = path
        self.predicate = predicate
        self.since = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 1))
        self.missed: list[str] = []
        self.stored_at = time.monotonic()
        self.out = open(path, "w")
        self.proc = subprocess.Popen(
            ["log", "stream", "--style", "ndjson", "--level", "debug", "--predicate", predicate],
            stdout=self.out,
            stderr=subprocess.STDOUT,
        )
        wait_until("the log stream starts", lambda: path.stat().st_size > 0, 15)

    @staticmethod
    def _messages(text: str) -> list[str]:
        found = []
        for line in text.splitlines():
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(event, dict) and "eventMessage" in event:
                found.append(event["eventMessage"])
        return found

    def messages(self) -> list[str]:
        return self._messages(self.path.read_text(errors="replace"))

    def persisted(self) -> list[str]:
        shown = run(["log", "show", "--style", "ndjson", "--info", "--debug",
                     "--start", self.since, "--predicate", self.predicate], timeout=60)
        if shown.returncode != 0:
            raise Failed(f"unknown: the log could not be read back ({shown.stderr.strip()[-200:]})")
        return self._messages(shown.stdout)

    def matching(self, pattern: str) -> list[str]:
        rx = re.compile(pattern)
        streamed = [m for m in self.messages() if rx.search(m)]
        return streamed + [m for m in self.missed if rx.search(m) and m not in streamed]

    def settled(self, pattern: str) -> list[str]:
        rx = re.compile(pattern)
        streamed = [m for m in self.messages() if rx.search(m)]
        kept = [m for m in self.persisted() if rx.search(m)]
        extra = [m for m in kept if m not in streamed]
        self.missed += [m for m in extra if m not in self.missed]
        return streamed + extra

    def seen(self, pattern: str) -> list[str]:
        found = self.matching(pattern)
        if time.monotonic() - self.stored_at < STORED_EVERY:
            return found
        try:
            return self.settled(pattern)
        except Failed:
            return found
        finally:
            self.stored_at = time.monotonic()

    def wait_for(self, what: str, pattern: str, timeout: float) -> str:
        try:
            return wait_until(what, lambda: (self.seen(pattern) or [None])[0], timeout, every=0.25)
        except Failed:
            found = self.settled(pattern)
            if found:
                return found[0]
            raise

    def reaches(self, what: str, pattern: str, count: int, timeout: float) -> bool:
        try:
            wait_until(what, lambda: len(self.seen(pattern)) >= count, timeout, every=0.25)
            return True
        except Failed:
            return len(self.settled(pattern)) >= count

    def stop(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if not self.out.closed:
            self.out.close()


def notification_log(scratch: Scratch, bundle: str) -> UnifiedLog:
    predicate = (
        f'(eventMessage CONTAINS "{bundle}") '
        'AND (process == "usernoted" OR process == "NotificationCenter" OR process == "guac" '
        'OR subsystem BEGINSWITH "com.apple.UserNotifications")'
    )
    log = UnifiedLog(scratch.root / "unified.log", predicate)
    scratch.track(log.stop)
    scratch.logs.append(log)
    return log


def codesign(app: Path) -> dict:
    verify = run(["codesign", "--verify", "--strict", str(app)])
    shown = run(["codesign", "-dv", str(app)])
    identifier = re.search(r"^Identifier=(.+)$", shown.stderr, re.M)
    return {
        "valid": verify.returncode == 0,
        "identifier": identifier.group(1) if identifier else None,
        "why": verify.stderr.strip() or None,
    }


AWAY = 5.0

INPUT_SLACK = 0.5

REAL_INPUT = frozenset({"click-icon", "key", "release", "click", "drag", "scroll"})
HELD_MODIFIERS = 0x100000 | 0x40000 | 0x20000
STORED_EVERY = 2.0

OWN_INPUT = {"at": -math.inf}


def idle_seconds() -> float:
    return float(helper("idle")["seconds"])


def person_away(what: str) -> None:
    idle = idle_seconds()
    since_own = time.monotonic() - OWN_INPUT["at"]
    if idle < AWAY and idle < since_own - INPUT_SLACK:
        raise Deferred(f"{what}: someone is using the Mac; try again later")


def screen_step(what: str) -> None:
    access = helper("access")
    if not access["accessibility"]:
        raise Failed(
            f"{what}: Accessibility is not allowed for the app that runs this command "
            "(System Settings, Privacy & Security, Accessibility)"
        )
    if access["locked"]:
        run(["caffeinate", "-u", "-t", "2"])
        try:
            wait_until("the lock screen lowers once the display wakes", lambda: not helper("access")["locked"], 10, every=0.5)
        except Failed:
            raise Failed(f"{what}: the screen is locked, and only a person can unlock it") from None
    person_away(what)



def evidence_number(value: Any) -> bool:
    return type(value) in (int, float) and abs(value) <= 2**64 - 1 and math.isfinite(value)


def evidence_rows(rows: Any, phases: frozenset[str], clock: str) -> list[dict]:
    if not isinstance(rows, list):
        return []
    kept = []
    for row in rows[:NATIVE_ROWS if clock == "us" else PAGE_ROWS]:
        if not isinstance(row, dict) or type(row.get("phase")) is not str or row["phase"] not in phases:
            continue
        if type(row.get("id")) is not int or not 0 <= row["id"] <= 2**64 - 1:
            continue
        if not (type(row.get("value")) is bool or evidence_number(row.get("value"))):
            continue
        if not evidence_number(row.get(clock)) or row[clock] < 0:
            continue
        clean = {key: row[key] for key in ("phase", "id", "value", clock)}
        if clock == "us":
            if type(row.get("main")) is not bool:
                continue
            clean["main"] = row["main"]
        kept.append(clean)
    return kept


def diagnostic(path: Path, **request: Any) -> Any:
    try:
        deadline = time.monotonic() + DIAGNOSTIC_TIMEOUT
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(DIAGNOSTIC_TIMEOUT)
            sock.connect(str(path))
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            sock.settimeout(remaining)
            sock.sendall(json.dumps({"id": 1, **request}).encode() + b"\n")
            data = bytearray()
            while b"\n" not in data and len(data) < EVIDENCE_BYTES:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                sock.settimeout(remaining)
                chunk = sock.recv(min(4096, EVIDENCE_BYTES - len(data)))
                if not chunk:
                    return None
                data.extend(chunk)
            if b"\n" in data:
                reply = json.loads(data.split(b"\n", 1)[0])
                if isinstance(reply, dict) and reply.get("id") == 1 and reply.get("ok") is True:
                    return reply.get("value")
    except Exception:
        pass
    return None


def diagnostic_snapshot(path: Path) -> dict:
    snapshot: dict = {}
    state = diagnostic(path, op="state")
    if isinstance(state, dict):
        windows = state.get("windows")
        clean: dict = {"windows": {}}
        if isinstance(windows, list):
            for window in windows:
                if isinstance(window, dict) and window.get("label") in ("main", "menubar"):
                    clean["windows"][window["label"]] = {
                        key: window[key] for key in ("visible", "focused", "minimized")
                        if type(window.get(key)) is bool
                    }
        menubar = state.get("menubar")
        if isinstance(menubar, dict):
            clean["menubar"] = {key: menubar[key] for key in ("attached", "panel", "panelVisible")
                                if type(menubar.get(key)) is bool}
        snapshot["state"] = clean
    page = diagnostic(path, op="page", window="main", call={"do": "diagnostic"})
    if isinstance(page, dict):
        snapshot["page"] = {"rows": evidence_rows(page.get("rows"), PAGE_PHASES, "ms")}
        if evidence_number(page.get("ms")) and page["ms"] >= 0:
            snapshot["page"]["ms"] = page["ms"]
    return snapshot


class Scratch:

    def __init__(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="guaca-probe-"))
        self.home = self.root / "home"
        self.channel = self.root / "run"
        self.host = self.root / "host"
        for dir_ in (self.home, self.channel, self.host):
            dir_.mkdir(mode=0o700)
        self.apps = APPS / self.root.name
        self.apps.mkdir(parents=True)
        self.started: list[Callable[[], None]] = []
        self.logs: list[UnifiedLog] = []
        self.snapshots: list[dict] = []
        self.launches: list[bool | None] = []
        self.presses: list[dict] = []
        self.exits: list[int] = []

    def trace_path(self, launch: int) -> Path:
        return self.channel / ("native.jsonl" if launch == 1 else f"native-{launch}.jsonl")

    def traces(self) -> list[tuple[bool, list[dict]]]:
        traces = []
        for launch in range(1, max(len(self.launches), 1) + 1):
            trace = self.trace_path(launch)
            try:
                if not trace.is_file():
                    traces.append((False, []))
                    continue
                with trace.open("rb") as source:
                    data = source.read(NATIVE_BYTES)
            except OSError:
                traces.append((False, []))
                continue
            rows = []
            for line in data.splitlines()[:NATIVE_ROWS]:
                try:
                    rows.append(json.loads(line))
                except (ValueError, UnicodeError, RecursionError):
                    pass
            traces.append((True, evidence_rows(rows, NATIVE_PHASES, "us")))
        return traces

    def press(self, what: str) -> dict:
        entry = {"press": what, "launch": len(self.launches),
                 "after": sum(len(rows) for _, rows in self.traces()), "missed": False}
        self.presses.append(entry)
        return entry

    def host_exits(self, secrets_: list[str]) -> dict:
        try:
            with (self.root / "host.log").open("rb") as source:
                source.seek(max(0, source.seek(0, os.SEEK_END) - HOST_LOG_BYTES))
                tail = source.read().decode(errors="replace")
        except OSError:
            tail = ""
        return {"statuses": self.exits, "log": redact(tail, secrets_).splitlines()[-HOST_LOG_LINES:]}

    def retain_failure(self, secrets_: list[str] = ()) -> Path | None:
        directory = FAILURES / uuid.uuid4().hex
        try:
            traces = self.traces()
            native = {"readable": any(readable for readable, _ in traces),
                      "rows": [row for _, rows in traces for row in rows][:NATIVE_ROWS]}
            healthy = [reported is not False and readable and bool(rows) and rows[0]["phase"] == "trace.opened"
                       for reported, (readable, rows) in zip(self.launches, traces)]
            health = [{"launch": launch, "health": "healthy" if ok else "writer failed",
                       "events": sum(row["phase"] != "trace.opened" for row in rows)}
                      for launch, (ok, (_, rows)) in enumerate(zip(healthy, traces), 1)]
            presses = []
            for index, press in enumerate(self.presses):
                if not press["missed"]:
                    continue
                end = self.presses[index + 1]["after"] if index + 1 < len(self.presses) else None
                phases = {row["phase"] for row in native["rows"][press["after"]:end]}
                if not (0 < press["launch"] <= len(healthy) and healthy[press["launch"] - 1]):
                    attribution = "the native trace writer failed, so the press cannot be attributed"
                elif "notification.response" not in phases:
                    attribution = "no native response arrived"
                elif "notification.clicked" not in phases:
                    attribution = "a native response arrived and no click was emitted"
                else:
                    attribution = "a click was emitted and the page did not act"
                presses.append({"press": press["press"], "attribution": attribution})
            FAILURES.mkdir(parents=True, exist_ok=True, mode=0o700)
            FAILURES.chmod(0o700)
            directory.mkdir(mode=0o700)
            evidence = {"native": native, "traces": health, "presses": presses, "snapshots": self.snapshots}
            if self.exits:
                evidence["hostExited"] = self.host_exits(list(secrets_))
            fd = os.open(directory / "evidence.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as target:
                target.write(json.dumps(evidence, indent=2, allow_nan=False) + "\n")
            return directory
        except Exception:
            return None

    def track(self, stop: Callable[[], None]) -> None:
        self.started.append(stop)

    def stop_all(self) -> None:
        while self.started:
            try:
                self.started.pop()()
            except Exception as error:
                print(f"while cleaning up: {error!r}", file=sys.stderr)

    def close(self) -> None:
        self.stop_all()
        shutil.rmtree(self.root, ignore_errors=True)
        shutil.rmtree(self.apps, ignore_errors=True)


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class StandIn:

    ASK = "PROBE-ASK"
    REPLY = "Probe test run finished.\nNothing here needs you; this is a scripted reply."
    QUESTION = "Probe test question: which one?"
    ANSWER = "First"

    def __init__(self, scratch: Scratch) -> None:
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        stand_in = self
        self.answers: list[str] = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_: Any) -> None:
                pass

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
                frames = stand_in.answer(body.get("messages", []))
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.end_headers()
                for frame in frames:
                    self.wfile.write(f"data: {json.dumps(frame)}\n\n".encode())
                self.wfile.write(b"data: [DONE]\n\n")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}/v1"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        scratch.track(self.server.shutdown)

    def answer(self, messages: list[dict]) -> list[dict]:
        asked = next((m for m in reversed(messages) if m.get("role") == "user"), {})
        text = asked.get("content") or ""
        if isinstance(text, list):
            text = " ".join(part.get("text", "") for part in text if isinstance(part, dict))
        answered = any(m.get("role") == "tool" for m in messages[messages.index(asked) + 1:]) if asked else False
        self.answers = [str(m.get("content")) for m in messages if m.get("role") == "tool"] or self.answers
        usage = {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}
        if self.ASK in text and not answered:
            call = {"index": 0, "id": "call_ask", "type": "function",
                    "function": {"name": "ask_operator",
                                 "arguments": json.dumps({"question": self.QUESTION, "options": [self.ANSWER, "Second"]})}}
            return [{"choices": [{"index": 0, "delta": {"tool_calls": [call]}}]},
                    {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}], "usage": usage}]
        return [{"choices": [{"index": 0, "delta": {"content": self.REPLY}}]},
                {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}], "usage": usage}]


def own_root(scratch: Scratch) -> Path:
    root = scratch.root / f"host-{uuid.uuid4().hex[:8]}"
    root.mkdir(mode=0o700)
    return root


class Host:

    def __init__(self, scratch: Scratch, minute_ms: int | None = None, root: Path | None = None) -> None:
        self.scratch = scratch
        self.minute_ms = minute_ms
        self.root = root or scratch.host
        self.port = free_port()
        self.origin = f"http://127.0.0.1:{self.port}"
        self.token = secrets.token_hex(32)
        self.db = self.root / "data/guac.db"
        self.proc: subprocess.Popen | None = None
        self.noted: subprocess.Popen | None = None
        self.waiting: list[str] = []

    def start(self) -> None:
        env = {
            "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
            "HOME": str(self.scratch.home),
            "GUACA_ROOT": str(self.root),
            "GUACA_BIND": f"127.0.0.1:{self.port}",
            "GUACA_TOKEN": self.token,
            "GUAC_LOG": "guac=info,warn",
        }
        if self.minute_ms:
            env["GUACA_PROBE_MINUTE_MS"] = str(self.minute_ms)
        log = open(self.scratch.root / "host.log", "ab")
        self.proc = subprocess.Popen(
            [str(GUACAD)], env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True
        )
        self.scratch.track(self.stop)
        wait_until("the scratch Host answers", self._healthy, 60)

    def _exited(self) -> bool:
        assert self.proc
        if self.proc.poll() is None:
            return False
        if self.proc is not self.noted:
            self.noted = self.proc
            self.scratch.exits.append(self.proc.returncode)
        return True

    def _healthy(self) -> bool:
        assert self.proc
        if self._exited():
            raise Failed(f"the scratch Host exited with status {self.proc.returncode}")
        with urllib.request.urlopen(f"{self.origin}/health", timeout=1) as answer:
            return answer.status == 200

    def stop(self) -> None:
        if not self.proc or self._exited():
            return
        self.noted = self.proc
        self.proc.terminate()
        try:
            self.proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()

    def seed(self, delivery: dict | None = None, count: int = 1) -> str | None:
        self.start()
        self.stop()
        seeded = run([sys.executable, str(SEED), "--db", str(self.db)])
        if seeded.returncode != 0:
            raise Failed(f"could not seed the workspace: {seeded.stderr.strip()}")
        self.waiting = []
        for _ in range(count if delivery is not None else 0):
            assert delivery is not None
            delivery_id = str(uuid.uuid4())
            self.waiting.append(delivery_id)
            now = int(time.time() * 1000)
            with sqlite3.connect(self.db) as conn:
                agent = None
                target: dict = {"kind": "forYou"}
                if delivery.get("agent"):
                    agent = conn.execute(
                        "SELECT id FROM agents WHERE name=?", (delivery["agent"],)
                    ).fetchone()[0]
                    target = {"kind": "channel", "agentId": agent}
                conn.execute(
                    "INSERT INTO outbox (id,kind,destination,dedup_key,group_id,agent_id,title,body,"
                    "target,next_attempt_at,created_at) VALUES (?,'needs_you','clients',?,?,?,?,?,?,?,?)",
                    (delivery_id, f"probe:{delivery_id}", GROUP, agent, DELIVERY_TITLE,
                     DELIVERY_BODY, json.dumps(target), now, now),
                )
        self.start()
        return self.waiting[0] if self.waiting else None

    def delivery(self, delivery_id: str) -> dict:
        with sqlite3.connect(f"file:{self.db}?mode=ro", uri=True) as conn:
            status, offered, delivered = conn.execute(
                "SELECT status, offered_at, delivered_at FROM outbox WHERE id=?", (delivery_id,)
            ).fetchone()
        return {"status": status, "offered": offered is not None, "delivered": delivered is not None}

    def agent_id(self, name: str) -> str:
        with sqlite3.connect(f"file:{self.db}?mode=ro", uri=True) as conn:
            return conn.execute("SELECT id FROM agents WHERE name=?", (name,)).fetchone()[0]

    def said(self, name: str, text: str) -> bool:
        with sqlite3.connect(f"file:{self.db}?mode=ro", uri=True) as conn:
            return conn.execute("SELECT 1 FROM messages WHERE from_agent=? AND to_kind='human' AND instr(parts, ?) > 0",
                                (self.agent_id(name), json.dumps(text)[1:-1])).fetchone() is not None

    def call(self, name: str, **args: Any) -> Any:
        request = urllib.request.Request(
            f"{self.origin}/v1/call",
            data=json.dumps({"name": name, "args": args}).encode(),
            headers={"content-type": "application/json", "authorization": f"Bearer {self.token}"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=30) as answer:
            return json.loads(answer.read())["ok"]

    def use(self, model: StandIn) -> None:
        self.call("update_settings", patch={"provider": "compatible", "baseUrl": model.base,
                                            "apiKey": "probe-stand-in", "defaultModel": "probe/stand-in"})

    def send(self, agent: str, text: str) -> None:
        self.call("send_message", agentId=self.agent_id(agent), text=text)

    def rows(self, kind: str | None = None) -> list[dict]:
        with sqlite3.connect(f"file:{self.db}?mode=ro", uri=True) as conn:
            conn.row_factory = sqlite3.Row
            found = [dict(row) for row in conn.execute(
                "SELECT id, kind, destination, status, title, body, target, last_error, next_attempt_at "
                "FROM outbox ORDER BY created_at")]
        return [row for row in found if kind is None or row["kind"] == kind]


class Client:

    def __init__(self, path: Path) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(20)
        self.sock.connect(str(path))
        self.file = self.sock.makefile("rw")
        self.next = 1

    def ask(self, op: str, **fields: Any) -> Any:
        request = {"id": self.next, "op": op, **fields}
        self.next += 1
        self.file.write(json.dumps(request) + "\n")
        self.file.flush()
        line = self.file.readline()
        if not line:
            raise Failed(f"the app closed the channel during {op}")
        reply = json.loads(line)
        if not reply["ok"]:
            raise Refused(f"{op}: {reply['error']}")
        return reply.get("value")

    def page(self, window: str, **call: Any) -> Any:
        return self.ask("page", window=window, call=call)

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


class App:

    def __init__(self, scratch: Scratch, bundle: str = IDENTIFIER, folder: str = "") -> None:
        self.scratch = scratch
        self.bundle = bundle
        self.path = scratch.apps / folder / f"{APP_NAME}.app"
        shutil.copytree(BUILT_APP, self.path, symlinks=True)
        plist = self.path / "Contents/Info.plist"
        if bundle != IDENTIFIER:
            run(["plutil", "-replace", "CFBundleIdentifier", "-string", bundle, str(plist)], check=True)
        signed = run(["codesign", "--force", "--deep", "--sign", "-", "--identifier", bundle, str(self.path)])
        if signed.returncode != 0:
            raise Failed(f"could not sign the test build: {signed.stderr.strip()}")
        self.socket = scratch.channel / "probe.sock"
        self.client: Client | None = None
        self.pid: int | None = None
        self.placement: tuple[tuple[float, float], list[tuple[str, float, float]]] = ((0, 0), [])
        scratch.track(self.forget)
        scratch.track(self.quit)

    def launch(self, background: bool = True, hidden: bool = True, scroll_bars: str | None = None) -> Client:
        if self.socket.exists():
            self.socket.unlink()
        args = ["open", "-n"]
        if background:
            args.append("-g")
        if hidden:
            args.append("-j")
        env = {
            "HOME": str(self.scratch.home),
            "CFFIXED_USER_HOME": str(self.scratch.home),
            "GUACA_PROBE_SOCKET": str(self.socket),
            "GUACA_PROBE_TRACE": str(self.scratch.trace_path(len(self.scratch.launches) + 1)),
            "GUAC_LOG": "guac=info,warn",
        }
        for key, value in env.items():
            args += ["--env", f"{key}={value}"]
        log = str(self.scratch.root / "app.log")
        args += ["--stdout", log, "--stderr", log, "-a", str(self.path)]
        if scroll_bars:
            args += ["--args", "-AppleShowScrollBars", scroll_bars]
        self.scratch.launches.append(None)
        opened = run(args)
        if opened.returncode != 0:
            raise Failed(f"could not launch the test build: {opened.stderr.strip()}")
        wait_until("the probe channel opens", self.socket.exists, 30)
        self.client = Client(self.socket)
        hello = self.client.ask("hello")
        self.scratch.launches[-1] = hello.get("trace") if type(hello.get("trace")) is bool else None
        self.pid = hello["pid"]
        return self.client

    def alive(self) -> bool:
        if self.pid is None:
            return False
        try:
            os.kill(self.pid, 0)
        except ProcessLookupError:
            return False
        return True

    def state(self) -> dict:
        assert self.client
        return self.client.ask("state")

    def quit(self) -> None:
        if self.client:
            try:
                snapshot = diagnostic_snapshot(self.socket)
                self.scratch.snapshots.append(snapshot)
                self.scratch.snapshots = self.scratch.snapshots[-EVIDENCE_SNAPSHOTS:]
            except Exception:
                pass
        if self.client and self.alive():
            try:
                self.client.ask("quit")
            except (Failed, OSError):
                pass
        if self.client:
            self.client.close()
            self.client = None
        try:
            wait_until("the test build quits", lambda: not self.alive(), 15)
        except Failed:
            if self.pid:
                os.kill(self.pid, 9)
        self.pid = None
        run(["pkill", "-9", "-f", str(self.path / "Contents/MacOS/")])

    def forget(self) -> None:
        run([LSREGISTER, "-u", str(self.path)])



def connect(app: App, host: Host, agents: list[str] = AGENTS) -> None:
    assert app.client
    client = app.client
    wait_until("the window's page answers", lambda: client.page("main", do="ready")["loaded"] == "complete", 30)
    before = client.page("main", do="ready")["since"]
    client.page("main", do="attach", origin=host.origin, token=host.token)

    def drawn() -> bool:
        if agents:
            return client.page("main", do="find", role="button", name="App settings")["count"] == 1
        return any(client.page("main", do="find", role="heading", name=heading)["count"] == 1 for heading in ONBOARDING)

    wait_until(
        "the window reloads and shows the seeded workspace" if agents else "the window reloads and shows the first run",
        lambda: (ready := client.page("main", do="ready"))["since"] != before and ready["loaded"] == "complete"
        and sorted(client.page("main", do="view")["agents"]) == sorted(agents) and drawn(),
        60,
        every=0.25,
    )


def open_notifications(client: Client) -> str:
    client.page("main", do="click", role="button", name="App settings")
    wait_until(
        "Settings opens",
        lambda: client.page("main", do="find", role="tab", name="Notifications")["count"] == 1,
        10,
    )
    client.page("main", do="click", role="tab", name="Notifications")
    return wait_until(
        "the Notifications section shows the test button",
        lambda: client.page("main", do="find", role="button", name="Send a test notification")["count"],
        10,
    )


def pane_text(client: Client) -> str:
    return client.page("main", do="text")


def macos_line(text: str) -> str | None:
    found = re.search(r"(macOS [^.]*\.|This copy of Guaca is not running[^.]*\.)", text)
    return found.group(1) if found else None


class Record:

    def __init__(self, scenario: str, index: int, secrets_: list[str]) -> None:
        self.scenario = scenario
        self.index = index
        self.steps: list[dict] = []
        self.secrets = secrets_
        self.deferred = False

    def check(self, step: str, holds: bool, detail: Any = None, stop: bool = False) -> bool:
        entry: dict = {"step": step, "pass": bool(holds)}
        if detail is not None:
            entry["detail"] = json.loads(redact(json.dumps(detail), self.secrets))
        self.steps.append(entry)
        if stop and not holds:
            raise Failed(step)
        return bool(holds)

    def observe(self, step: str, value: Any) -> None:
        self.steps.append({"step": step, "observed": json.loads(redact(json.dumps(value), self.secrets))})

    @property
    def passed(self) -> bool:
        return not self.deferred and all(step.get("pass", True) for step in self.steps)

    @property
    def outcome(self) -> str:
        return "not run" if self.deferred else "pass" if self.passed else "fail"

    def result(self) -> dict:
        return {"scenario": self.scenario, "run": self.index, "pass": self.passed,
                "deferred": self.deferred, "outcome": self.outcome, "steps": self.steps}



def background_launch(record: Record, app: App, label: str) -> None:
    person_away("launching where the app may take the front")
    watch = FrontWatch()
    try:
        app.launch(background=True, hidden=False)
        try:
            wait_until("the test build exits", lambda: not app.alive(), 10)
            exited = True
        except Failed:
            exited = False
        took = watch.activated(app.pid or -1)
        focused = [w["label"] for w in app.state()["windows"] if w["focused"]]
        hand_back(app, watch.before)
        record.check(f"{label}: still running after ten seconds", not exited)
        record.check(f"{label}: did not become the frontmost app", not took,
                     {"activations": [e for e in watch.events if e.get("pid") == app.pid]})
        record.check(f"{label}: no window took the keyboard", not focused, {"focused": focused})
        record.check(f"{label}: the app that was in front is in front again",
                     front().get("pid") == watch.before.get("pid"))
    finally:
        watch.stop()
        app.quit()


def scenario_launch(record: Record, scratch: Scratch) -> None:
    app = App(scratch, fresh_bundle(), "plain")
    signed = codesign(app.path)
    record.check("the test build is signed as its own bundle", signed["valid"], signed, stop=True)
    try:
        background_launch(record, app, "first background launch of a new bundle")
        background_launch(record, app, "second background launch of the same bundle")

        person_away("launching in the foreground")
        watch = FrontWatch()
        try:
            app.launch(background=False, hidden=False)
            try:
                wait_until("the test build comes to the front", lambda: watch.activated(app.pid or -1), 10)
                took = True
            except Failed:
                took = False
            hand_back(app, watch.before)
            record.check("a normal launch takes the front", took)
            after = front()
            record.check("a normal launch: the app that was in front is in front again",
                         after.get("pid") == watch.before.get("pid"),
                         {"before": watch.before.get("bundle"), "after": after.get("bundle"),
                          "activations": [e.get("bundle") for e in watch.events]})
        finally:
            watch.stop()
            app.quit()
    finally:
        app.forget()


def hand_back(app: App, before: dict) -> None:
    if app.client and front().get("pid") == app.pid:
        app.client.ask("hide")
        wait_until("the app that was in front is in front again",
                   lambda: front().get("pid") != app.pid, 10)


def holds_for(what: str, check: Callable[[], Any], seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not check():
            return False
        time.sleep(0.25)
    return True


def asked(bundle: str) -> str:
    return rf"Sending request for permission for {re.escape(bundle)} "


def prompt(bundle: str, verb: str = "Presenting") -> str:
    return (rf'{verb} <NotificationRecord app:"com\.apple\.notificationcenter\.askpermissions"'
            rf'[^>]*req:"{re.escape(bundle)}"')


def banner(bundle: str) -> str:
    return rf'Presenting <NotificationRecord app:"{re.escape(bundle)}"[^>]*> as banner'


def held_back(log: UnifiedLog, bundle: str) -> str | None:
    pattern = (rf"interruptionSuppression: silence;.*resolutionReason: ([^;]+);"
               rf".*bundleIdentifier: {re.escape(bundle)};")
    for message in log.settled(pattern):
        found = re.search(pattern, message)
        if found:
            return found.group(1)
    return None


def drawn(record: Record, log: UnifiedLog, bundle: str) -> None:
    reason = held_back(log, bundle)
    record.check("macOS does not hold the banner back", reason is None,
                 {"reason": reason} if reason else None, stop=True)


def fresh_bundle() -> str:
    return f"{IDENTIFIER}.fresh{uuid.uuid4().hex[:8]}"


def notification_center() -> int:
    found = run(["pgrep", "-x", "NotificationCenter"]).stdout.split()
    if not found:
        raise Failed("Notification Center is not running")
    return int(found[0])


def on_screen(frame: dict, screen: dict) -> bool:
    return (screen["x"] <= frame["x"] and frame["x"] + frame["width"] <= screen["x"] + screen["width"]
            and screen["y"] <= frame["y"] and frame["y"] + frame["height"] <= screen["y"] + screen["height"])


def press_when_shown(what: str, *press: str) -> Any:
    center = str(notification_center())
    last = ""
    seen: list[dict] = []
    pressed = False

    def attempt() -> Any:
        nonlocal last, pressed
        try:
            if press[0] == "press-group":
                placed = helper("group-frame", center, press[-1])
                frame = {key: placed["frame"][key] for key in ("x", "y", "width", "height")}
                settled = bool(seen) and seen[-1] == frame and on_screen(frame, placed["screen"])
                seen.append(frame)
                if not settled:
                    last = f"the banner is not yet still and whole on screen: {frame}"
                    return None
                pressed = True
            return helper(press[0], center, *press[1:])
        except Failed as why:
            last = str(why)
            if pressed:
                raise
            return None

    try:
        return wait_until(what, attempt, 5, every=0.2)
    except Failed:
        raise Failed(f"{what}: {last}; what names {APP_NAME}: {helper('describe', center, APP_NAME)}") from None


def scenario_permission(record: Record, scratch: Scratch) -> None:
    bundle = fresh_bundle()
    host = Host(scratch)
    record.secrets.append(host.token)
    delivery = host.seed({})
    assert delivery
    app = App(scratch, bundle)
    signed = codesign(app.path)
    record.check("signed as a bundle macOS has never seen", signed["identifier"] == bundle, signed, stop=True)
    log = notification_log(scratch, bundle)
    try:
        app.launch()
        reported = app.state()["notifications"]
        record.check("the app reports that macOS has not asked", reported == "notAsked", reported, stop=True)
        wait_until("the Host offers the delivery", lambda: host.delivery(delivery)["offered"], 15)
        record.check("a delivery is waiting for a window", host.delivery(delivery)["status"] == "pending")
        connect(app, host)
        log.wait_for("the app asks macOS", asked(bundle), 20)
        record.check("connecting with a delivery waiting asks macOS", True)
        log.wait_for("macOS shows its question", prompt(bundle), 10)
        record.check("macOS shows its question", True)
        record.check(
            "nothing is claimed while the question is unanswered",
            holds_for("unclaimed", lambda: host.delivery(delivery)["status"] == "pending", 3),
            host.delivery(delivery),
        )
        record.check("no banner is presented", not log.settled(banner(bundle)))
        record.observe("what the app reports while macOS is asking", app.state()["notifications"])
    finally:
        app.quit()
        try:
            log.wait_for("the question goes when the app quits", prompt(bundle, "Removing displayed"), 10)
            gone = True
        except Failed:
            gone = False
        record.check("macOS takes its question down when the app quits", gone)
        log.stop()
        host.stop()
        app.forget()


BRANCHES = {
    "allowed": "claimed and presented as a banner",
    "notAsked": "macOS asked, nothing claimed",
}


def scenario_notification(record: Record, scratch: Scratch) -> None:
    host = Host(scratch)
    record.secrets.append(host.token)
    delivery = host.seed({})
    assert delivery
    app = App(scratch)
    log = notification_log(scratch, IDENTIFIER)
    try:
        app.launch()
        assert app.client
        client = app.client
        permission = app.state()["notifications"]
        record.observe("what macOS allows the test bundle", permission)
        branch = BRANCHES.get(permission, "nothing claimed, nothing presented")
        record.observe("branch exercised", branch)
        print(f"notification: macOS says {permission}, so this run checks: {branch}", file=sys.stderr)
        connect(app, host)
        if permission == "allowed":
            wait_until("the window claims the delivery", lambda: host.delivery(delivery)["delivered"], 15)
            record.check("the waiting delivery is claimed", True)
            log.wait_for("macOS presents it", banner(IDENTIFIER), 10)
            record.check("macOS presents it as a banner", True)
            drawn(record, log, IDENTIFIER)
        elif permission == "notAsked":
            log.wait_for("the app asks macOS", asked(IDENTIFIER), 20)
            record.check("the app asks macOS before claiming", True)
            record.check("nothing is claimed while unanswered",
                         holds_for("unclaimed", lambda: host.delivery(delivery)["status"] == "pending", 3))
        else:
            record.check("nothing is claimed",
                         holds_for("unclaimed", lambda: host.delivery(delivery)["status"] == "pending", 5))
            record.check("macOS is not asked again", not log.settled(asked(IDENTIFIER)))

        open_notifications(client)
        shown = app.state()["notifications"]
        line = PANE.get(shown, "")
        try:
            wait_until("the pane reads macOS's answer", lambda: line and line in pane_text(client), 5)
            says = True
        except Failed:
            says = False
        record.check("the pane says what macOS says", says,
                     {"permission": shown, "pane": macos_line(pane_text(client))})
        banners = len(log.settled(banner(IDENTIFIER)))
        client.page("main", do="click", role="button", name="Send a test notification")
        if shown == "allowed":
            wait_until("the pane says it was sent", lambda: SENT in pane_text(client), 10)
            log.reaches("macOS presents the test", banner(IDENTIFIER), banners + 1, 10)
            record.check("the test is presented as a banner and the pane says so",
                         len(log.settled(banner(IDENTIFIER))) == banners + 1)
        else:
            record.check("the pane never says it was sent",
                         holds_for("not sent", lambda: SENT not in pane_text(client), 3))
            record.check("macOS presents nothing", len(log.settled(banner(IDENTIFIER))) == banners)
        record.observe("banners presented", len(log.settled(banner(IDENTIFIER))))
    finally:
        app.quit()
        log.stop()
        host.stop()
        app.forget()


def scenario_panel(record: Record, scratch: Scratch) -> None:
    host = Host(scratch)
    record.secrets.append(host.token)
    host.seed()
    app = App(scratch)
    try:
        client = app.launch()
        connect(app, host)
        wait_until("the panel is made for the window's host", lambda: app.state()["menubar"]["attached"], 20)
        record.check("the panel knows the window's host", True)
        client.ask("close", window="main")
        wait_until("the window closes", lambda: not visible(app, "main"), 10)
        record.check("closing the window hides it and keeps the app running", app.alive())
        person_away("opening the panel")
        before = front()
        client.ask("clickIcon")
        wait_until("the panel opens", lambda: app.state()["menubar"]["panelVisible"], 10)
        record.check("a click on the icon opens the panel", True)
        listed = wait_until(
            "the panel lists the group",
            lambda: all(name in client.page("menubar", do="text") for name in AGENTS),
            10,
        )
        record.check("the panel lists every agent in the group", listed, {"agents": AGENTS})
        try:
            wait_until("the test build comes forward", lambda: front().get("pid") == app.pid, 3)
            forward = True
        except Failed:
            forward = False
        record.observe("opening the panel brings the test build forward", forward)
        client.ask("clickIcon")
        wait_until("the panel closes", lambda: not app.state()["menubar"]["panelVisible"], 10)
        record.check("a second click closes it", True)
        try:
            wait_until("the keyboard goes back", lambda: front().get("pid") == before.get("pid"), 5)
            back = True
        except Failed:
            back = False
        record.check("the app that had the keyboard has it again", back,
                     {"before": before.get("bundle"), "after": front().get("bundle")})
    finally:
        app.quit()
        host.stop()
        app.forget()


def visible(app: App, label: str) -> bool:
    return any(w["label"] == label and w["visible"] for w in app.state()["windows"])


class Prompted:

    def __init__(self, record: Record, scratch: Scratch, button: str, count: int = 1, busy: int = 0,
                 minute_ms: int | None = None) -> None:
        self.record = record
        self.minute_ms = minute_ms
        self.scratch = scratch
        self.button = button
        self.count = count
        self.busy = busy
        self.app: App | None = None
        self.host: Host | None = None
        self.log: UnifiedLog | None = None
        self.delivery = ""

    def __enter__(self) -> "Prompted":
        try:
            self._answer()
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def _answer(self) -> None:
        screen_step(f"pressing {self.button}")
        bundle = fresh_bundle()
        self.host = Host(self.scratch, self.minute_ms)
        self.record.secrets.append(self.host.token)
        delivery = self.host.seed({"agent": "Critic"}, self.count)
        assert delivery
        self.delivery = delivery
        self.app = App(self.scratch, bundle)
        self.log = notification_log(self.scratch, bundle)
        self.app.launch()
        connect(self.app, self.host)
        self.log.wait_for("macOS shows its question", prompt(bundle), 20)
        self.record.check("macOS asks about the fresh bundle", True)
        person_away(f"pressing {self.button}")
        if self.busy:
            assert self.app.client
            self.app.client.ask("busy", ms=self.busy)
        pressed = press_when_shown(f"pressing {self.button}", "press", "AXButton", self.button, APP_NAME)
        self.record.check(f"pressed {self.button} on the question about {APP_NAME}", True, pressed)

    def __exit__(self, *_: Any) -> None:
        if self.app:
            self.app.quit()
        if self.log:
            self.log.stop()
        if self.host:
            self.host.stop()
        if self.app:
            self.app.forget()
        self.app = self.log = self.host = None


def scenario_allow(record: Record, scratch: Scratch) -> None:
    with Prompted(record, scratch, "Allow") as it:
        assert it.app and it.host and it.log
        host, app = it.host, it.app
        wait_until("the window claims the delivery", lambda: host.delivery(it.delivery)["delivered"], 15)
        record.check("the waiting delivery is claimed once the answer is yes", True)
        it.log.wait_for("macOS presents it", banner(app.bundle), 10)
        record.check("macOS presents it as a banner", True)
        drawn(record, it.log, app.bundle)
        record.check("the app reports allowed", app.state()["notifications"] == "allowed")
        assert app.client
        client = app.client
        open_notifications(client)
        wait_until("the pane says macOS allows it", lambda: PANE["allowed"] in pane_text(client), 5)
        record.check("the pane says macOS allows notifications", True)


def scenario_button(record: Record, scratch: Scratch) -> None:
    with Prompted(record, scratch, "Allow") as it:
        assert it.app and it.log and it.app.client
        app, client = it.app, it.app.client
        it.log.wait_for("macOS presents the waiting delivery", banner(app.bundle), 15)
        drawn(record, it.log, app.bundle)
        open_notifications(client)
        wait_until("the pane says macOS allows it", lambda: PANE["allowed"] in pane_text(client), 5)
        client.page("main", do="click", role="button", name="Send a test notification")
        shown = it.log.reaches("macOS presents the test", banner(app.bundle), 2, 10)
        record.check("the test button's banner is presented", shown,
                     None if shown else {"pane says sent": SENT in pane_text(client)})


def scenario_busy(record: Record, scratch: Scratch) -> None:
    with Prompted(record, scratch, "Allow", busy=10000) as it:
        assert it.app and it.host and it.log and it.app.client
        client, bundle = it.app.client, it.app.bundle
        critic = it.host.agent_id("Critic")
        it.log.wait_for("macOS presents the delivery", banner(bundle), 15)
        drawn(record, it.log, bundle)
        record.check("a delivery handed over while the main thread is busy is drawn", True)
        record.check("another conversation is open first", client.page("main", do="view")["selected"] != critic)
        screen_step("clicking the banner")
        pressed = scratch.press("clicking the banner")
        press_when_shown("clicking the banner", "press-group", DELIVERY_TITLE)
        try:
            wait_until("the window opens the conversation",
                       lambda: client.page("main", do="view")["selected"] == critic, 15)
        except Failed:
            pressed["missed"] = True
            raise
        record.check("its click opens the conversation", True)


def scenario_deny(record: Record, scratch: Scratch) -> None:
    with Prompted(record, scratch, "Don\u2019t Allow") as it:
        assert it.app and it.host and it.log and it.app.client
        host, app = it.host, it.app
        wait_until("the app reads the answer", lambda: app.state()["notifications"] == "denied", 10)
        record.check("the app reports denied", True)
        client = app.client
        open_notifications(client)
        try:
            wait_until("the pane reads macOS's answer", lambda: PANE["denied"] in pane_text(client), 5)
            says = True
        except Failed:
            says = False
        record.check("the pane says macOS has notifications turned off", says,
                     {"pane": macos_line(pane_text(client))})
        record.check("nothing is claimed",
                     holds_for("unclaimed", lambda: host.delivery(it.delivery)["status"] == "pending", 3))
        record.check("no banner is presented", not it.log.settled(banner(app.bundle)))


def scenario_click(record: Record, scratch: Scratch) -> None:
    with Prompted(record, scratch, "Allow") as it:
        assert it.app and it.host and it.log and it.app.client
        client = it.app.client
        critic = it.host.agent_id("Critic")
        it.log.wait_for("macOS presents the delivery", banner(it.app.bundle), 15)
        drawn(record, it.log, it.app.bundle)
        record.check("the delivery is on screen as a banner", True)
        record.check("another conversation is open first", client.page("main", do="view")["selected"] != critic)
        screen_step("clicking the banner")
        pressed = scratch.press("clicking the banner")
        press_when_shown("clicking the banner", "press-group", DELIVERY_TITLE)
        try:
            wait_until("the window opens the conversation",
                       lambda: client.page("main", do="view")["selected"] == critic, 10)
        except Failed:
            pressed["missed"] = True
            raise
        record.check("the click opens the conversation the delivery is about", True)


def scenario_away(record: Record, scratch: Scratch) -> None:
    with Prompted(record, scratch, "Allow", count=4) as it:
        assert it.app and it.host and it.log
        host, log, bundle = it.host, it.log, it.app.bundle
        wait_until("the window claims every waiting delivery",
                   lambda: all(host.delivery(d)["delivered"] for d in host.waiting), 15)
        record.check("all four waiting deliveries are claimed", True, {"waiting": len(host.waiting)})
        log.wait_for("macOS presents a banner", banner(bundle), 10)
        drawn(record, log, bundle)
        holds_for("one banner", lambda: len(log.matching(banner(bundle))) == 1, 3)
        presented = len(log.settled(banner(bundle)))
        record.check("they are presented as one banner", presented == 1, {"banners": presented})


def scenario_capture(record: Record, scratch: Scratch) -> None:
    out = Path(os.environ.get("GUACA_PROBE_CAPTURES", ROOT / "src-tauri/target/probe/captures"))
    if not helper("access")["screenCapture"]:
        raise Failed("capturing: Screen Recording is not allowed for the app that runs this command "
                     "(System Settings, Privacy & Security, Screen & System Audio Recording)")
    host = Host(scratch)
    record.secrets.append(host.token)
    host.seed()
    app = App(scratch)
    try:
        client = app.launch()
        connect(app, host)
        wait_until("the panel is made", lambda: app.state()["menubar"]["attached"], 20)
        person_away("capturing the test windows")
        client.ask("clickIcon")
        wait_until("the panel opens", lambda: app.state()["menubar"]["panelVisible"], 10)
        out.mkdir(parents=True, exist_ok=True)
        shots = helper("capture", str(app.pid), str(out / f"probe-{record.index}.png"))
        record.check("captured only the test build's windows", bool(shots["files"]), shots)
        client.ask("clickIcon")
    finally:
        app.quit()
        host.stop()
        app.forget()


MINUTE_MS = 6000

PRESENCE_MINUTE_MS = 30000


def ready(record: Record, scratch: Scratch, minute_ms: int | None = None) -> Prompted:
    it = Prompted(record, scratch, "Allow", minute_ms=minute_ms)
    it.__enter__()
    assert it.app and it.host and it.log
    it.log.wait_for("macOS presents the waiting delivery", banner(it.app.bundle), 15)
    it.host.use(StandIn(scratch))
    return it


def click_banner(record: Record, app: App, scope: str, what: str, give_back: bool = True) -> None:
    before = front()
    screen_step(what)
    pressed = app.scratch.press(what)
    press_when_shown(what, "press-group", scope)
    came = bool(wait_quietly(lambda: front().get("pid") == app.pid, 5))
    pressed["missed"] = not came
    record.check(f"{what}: the test build comes forward", came)
    if give_back:
        hand_back(app, before)


def focused(app: App) -> bool:
    return any(w["label"] == "main" and w["focused"] for w in app.state()["windows"])


def wait_quietly(check: Callable[[], Any], seconds: float) -> Any:
    try:
        return wait_until("x", check, seconds)
    except Failed:
        return None


def leave(app: App, how: str) -> None:
    if how == "hide":
        assert app.client
        app.client.ask("hide")
    else:
        run(["osascript", "-e", 'tell application "Finder" to activate'], check=True)
    wait_until("the test build is no longer in front", lambda: front().get("pid") != app.pid, 10)


def scenario_question(record: Record, scratch: Scratch) -> None:
    it = ready(record, scratch)
    try:
        assert it.app and it.host and it.log and it.app.client
        host, app, log, client = it.host, it.app, it.log, it.app.client
        researcher = host.agent_id("Researcher")
        shown = len(log.settled(banner(app.bundle)))
        host.send("Researcher", f"{StandIn.ASK}: ask me something")
        record.check("the question is presented as a banner",
                     log.reaches("macOS presents the question", banner(app.bundle), shown + 1, 20))
        drawn(record, log, app.bundle)
        record.check("its row is the question, claimed",
                     [r["status"] for r in host.rows("needs_you") if "question" in r["title"]] == ["delivered"])
        record.check("another conversation is open first", client.page("main", do="view")["selected"] != researcher)
        click_banner(record, app, "Researcher has a question", "clicking the question")
        wait_until("the window opens the conversation", lambda: client.page("main", do="view")["selected"] == researcher, 15)
        record.check("its click opens the conversation", True)
    finally:
        it.__exit__(None, None, None)


def finished_after_leaving(record: Record, scratch: Scratch, how: str) -> None:
    it = ready(record, scratch, PRESENCE_MINUTE_MS)
    try:
        assert it.app and it.host and it.log and it.app.client
        host, app, log, client = it.host, it.app, it.log, it.app.client
        scribe = host.agent_id("Scribe")
        click_banner(record, app, DELIVERY_TITLE, "clicking the first banner, to be at the window",
                     give_back=False)
        record.check("the window has focus", wait_quietly(lambda: focused(app), 5) is not None, stop=True)
        leave(app, how)
        shown = len(log.settled(banner(app.bundle)))
        host.send("Scribe", "Say something short; this is a probe test.")
        wait_until("the run finishes", lambda: host.rows("outcome"), 30)
        presented = log.reaches("macOS presents the finished run", banner(app.bundle), shown + 1,
                                14 * PRESENCE_MINUTE_MS / 1000 + 20)
        record.check(f"after {how}: the finished run is presented as a banner", presented,
                     None if presented else {"rows": [{k: r[k] for k in ("status", "last_error")} for r in host.rows("outcome")]})
        if not presented:
            return
        drawn(record, log, app.bundle)
        click_banner(record, app, StandIn.REPLY.splitlines()[0], "clicking the finished run")
        wait_until("the window opens the conversation", lambda: client.page("main", do="view")["selected"] == scribe, 15)
        record.check("its click opens the conversation", True)
    finally:
        it.__exit__(None, None, None)


def scenario_hidden(record: Record, scratch: Scratch) -> None:
    finished_after_leaving(record, scratch, "hide")


def scenario_switched(record: Record, scratch: Scratch) -> None:
    finished_after_leaving(record, scratch, "switch")


def scenario_fold(record: Record, scratch: Scratch) -> None:
    it = ready(record, scratch, MINUTE_MS)
    try:
        assert it.app and it.host and it.log and it.app.client
        host, app, log, client = it.host, it.app, it.log, it.app.client
        click_banner(record, app, DELIVERY_TITLE, "clicking the first banner, to be at the window")
        time.sleep(2 * MINUTE_MS / 1000 + 2)
        shown = len(log.settled(banner(app.bundle)))
        host.send("Scribe", "Say something short; this is a probe test.")
        host.send("Manager", "Say something short; this is a probe test.")
        wait_until("both runs finish", lambda: len(host.rows("outcome")) == 2, 30)
        record.check("the gathered banner is presented",
                     log.reaches("macOS presents the gathered item", banner(app.bundle), shown + 1,
                                 12 * MINUTE_MS / 1000 + 20), stop=True)
        drawn(record, log, app.bundle)
        click_banner(record, app, "2 finished", "clicking the gathered banner")
        wait_until("For you opens",
                   lambda: client.page("main", do="find", role="dialog", name="For you")["count"] == 1, 15)
        record.check("its click opens For you", True)
        presented = len(log.settled(banner(app.bundle)))
        record.check("both runs are one banner", presented == shown + 1, {"banners": presented - shown})
    finally:
        it.__exit__(None, None, None)


def scenario_testclick(record: Record, scratch: Scratch) -> None:
    with Prompted(record, scratch, "Allow") as it:
        assert it.app and it.log and it.app.client
        app, client = it.app, it.app.client
        it.log.wait_for("macOS presents the waiting delivery", banner(app.bundle), 15)
        open_notifications(client)
        wait_until("the pane says macOS allows it", lambda: PANE["allowed"] in pane_text(client), 5)
        client.page("main", do="click", role="button", name="Send a test notification")
        record.check("the test banner is presented", it.log.reaches("macOS presents the test", banner(app.bundle), 2, 10), stop=True)
        click_banner(record, app, TEST_BODY, "clicking the test banner")


class Listener:

    def __init__(self, scratch: Scratch) -> None:
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        self.received: list[dict] = []
        listener = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_: Any) -> None:
                pass

            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers.get("content-length", 0))).decode(errors="replace")
                listener.received.append({"title": self.headers.get("Title"), "body": body,
                                          "delivery": self.headers.get("X-Guaca-Delivery"),
                                          "priority": self.headers.get("Priority")})
                self.send_response(200)
                self.end_headers()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/probe"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        scratch.track(self.server.shutdown)

    def titled(self, title: str) -> list[dict]:
        return [push for push in self.received if push["title"] == title]


def answer_the_question(host: Host) -> None:
    asked = wait_until("the question waits for an answer", lambda: host.call("pending_approvals"), 10)
    host.call("answer_question", id=asked[0]["id"], answer=StandIn.ANSWER)


def scenario_push(record: Record, scratch: Scratch) -> None:
    host = Host(scratch, MINUTE_MS)
    record.secrets.append(host.token)
    host.seed()
    host.use(StandIn(scratch))
    phone = Listener(scratch)
    host.call("update_settings", patch={"delivery": {"url": phone.url, "format": "ntfy", "content": "outcome"}})
    try:
        host.send("Researcher", f"{StandIn.ASK}: ask me something")
        pushed = wait_until("the question is pushed", lambda: phone.titled("Needs you"), 20)
        record.check("the question is pushed", pushed[0]["body"].startswith("Researcher has a question"),
                     {"body": pushed[0]["body"], "priority": pushed[0]["priority"]})
        answer_the_question(host)
        answered = wait_until("the answered run is pushed", lambda: phone.titled("Researcher"), 10 * MINUTE_MS / 1000 + 20)
        record.check("the answered run is pushed with its headline", answered[0]["body"] == StandIn.REPLY.splitlines()[0],
                     {"body": answered[0]["body"], "priority": answered[0]["priority"]})
        host.send("Scribe", "Say something short; this is a probe test.")
        done = wait_until("the finished run is pushed", lambda: phone.titled("Scribe"), 10 * MINUTE_MS / 1000 + 20)
        record.check("the finished run is pushed with its headline", done[0]["body"] == StandIn.REPLY.splitlines()[0],
                     {"body": done[0]["body"], "priority": done[0]["priority"]})
        record.check("each is pushed once",
                     holds_for("once", lambda: len(phone.received) == 3, 3),
                     {"pushes": [p["title"] for p in phone.received]})
        record.check("the pushes name what they are about",
                     all(p["delivery"] for p in phone.received))
    finally:
        host.call("update_settings", patch={"delivery": {"url": ""}})
        host.stop()


def scenario_hiddenpush(record: Record, scratch: Scratch) -> None:
    it = ready(record, scratch, MINUTE_MS)
    try:
        assert it.app and it.host and it.log and it.app.client
        host, app = it.host, it.app
        phone = Listener(scratch)
        host.call("update_settings", patch={"delivery": {"url": phone.url, "format": "ntfy", "content": "outcome"}})
        click_banner(record, app, DELIVERY_TITLE, "clicking the first banner, to be at the window",
                     give_back=False)
        record.check("the window has focus", wait_quietly(lambda: focused(app), 5) is not None, stop=True)
        leave(app, "hide")
        host.send("Scribe", "Say something short; this is a probe test.")
        wait_until("the run finishes", lambda: host.rows("outcome"), 30)
        pushed = wait_quietly(lambda: phone.titled("Scribe"), 14 * MINUTE_MS / 1000 + 20)
        record.check("after hide: the finished run is pushed", bool(pushed),
                     {"body": pushed[0]["body"]} if pushed else
                     {"rows": [{k: r[k] for k in ("status", "last_error")} for r in host.rows("outcome")]})
        record.check("it is pushed once", holds_for("once", lambda: len(phone.titled("Scribe")) <= 1, 3),
                     {"pushes": [p["title"] for p in phone.received]})
    finally:
        if it.host:
            it.host.call("update_settings", patch={"delivery": {"url": ""}})
        it.__exit__(None, None, None)


def scenario_refused(record: Record, scratch: Scratch) -> None:
    it = ready(record, scratch)
    try:
        assert it.app and it.host and it.log and it.app.client
        host, app, log, client = it.host, it.app, it.log, it.app.client
        phone = Listener(scratch)
        host.call("update_settings", patch={"delivery": {"url": phone.url, "format": "ntfy", "content": "outcome"}})
        click_banner(record, app, DELIVERY_TITLE, "clicking the first banner, to be at the window",
                     give_back=False)
        shown = len(log.settled(banner(app.bundle)))
        client.ask("refuseNextBanner")
        host.send("Researcher", f"{StandIn.ASK}: ask me something")

        def released() -> dict | None:
            rows = [r for r in host.rows("needs_you") if "question" in r["title"] and r["destination"] == "clients"]
            return rows[0] if rows and rows[0]["status"] == "pending" and rows_released(host, rows[0]["id"]) else None

        row = wait_until("the window gives the question back", released, 20)
        record.check("the refused question is given back", True)
        pushed = wait_until("the given-back question is pushed", lambda: phone.titled("Needs you"), 40)
        record.check("it is pushed although the window is present", bool(pushed),
                     {"body": pushed[0]["body"]})
        record.check("it is pushed once", holds_for("once", lambda: len(phone.titled("Needs you")) == 1, 5))
        record.check("macOS presents no banner for it", len(log.settled(banner(app.bundle))) == shown)
        record.check("the window that gave it back does not take it again",
                     [r["status"] for r in host.rows("needs_you") if r["id"] == row["id"]] == ["pending"])
    finally:
        it.__exit__(None, None, None)


def rows_released(host: Host, delivery: str) -> bool:
    with sqlite3.connect(f"file:{host.db}?mode=ro", uri=True) as conn:
        return (conn.execute("SELECT releases FROM outbox WHERE id=?", (delivery,)).fetchone() or [0])[0] >= 1


def scenario_panelstable(record: Record, scratch: Scratch) -> None:
    host = Host(scratch)
    record.secrets.append(host.token)
    host.seed()
    app = App(scratch)
    before = None
    try:
        client = app.launch()
        connect(app, host)
        wait_until("the panel is made", lambda: app.state()["menubar"]["attached"], 20)
        client.ask("close", window="main")
        wait_until("the window closes", lambda: not visible(app, "main"), 10)
        person_away("opening and reopening the panel")
        before = front()
        client.ask("clickIcon")
        wait_until("the panel opens", lambda: app.state()["menubar"]["panelVisible"], 10)
        client.ask("clickIcon")
        wait_until("the panel closes", lambda: not app.state()["menubar"]["panelVisible"], 10)
        client.ask("clickIcon")

        def stable() -> bool:
            state = app.state()
            return state["menubar"]["panelVisible"] and any(
                w["label"] == "menubar" and w["visible"] and w["focused"] for w in state["windows"]
            )

        wait_until("the panel opens again with the keyboard", stable, 10)
        record.check("the reopened panel stays visible and focused for three seconds",
                     holds_for("the reopened panel stays visible and focused", stable, 3))
    finally:
        if before:
            hand_back(app, before)
        app.quit()
        host.stop()
        app.forget()


def scenario_draft(record: Record, scratch: Scratch) -> None:
    host = Host(scratch)
    record.secrets.append(host.token)
    host.seed()
    app = App(scratch)
    try:
        client = app.launch()
        connect(app, host)
        wait_until("the panel is made", lambda: app.state()["menubar"]["attached"], 20)
        client.ask("close", window="main")
        wait_until("the window closes", lambda: not visible(app, "main"), 10)
        screen_step("reading the panel")
        client.ask("clickIcon")
        wait_until("the panel opens", lambda: app.state()["menubar"]["panelVisible"], 10)
        wait_until("the panel lists the group", lambda: all(a in client.page("menubar", do="text") for a in AGENTS), 10)
        draft = "probe draft meant for Researcher only"

        def field(agent: str) -> str:
            groups = helper("describe", str(app.pid), f"Conversation with {agent}")
            return " ".join(line for group in groups for line in group.split(" | ") if "AXTextArea" in line)

        def open_agent(agent: str) -> None:
            names = client.page("menubar", do="find", role="button")["names"]
            client.page("menubar", do="click", role="button", name=next(n for n in names if n.startswith(agent)))
            wait_until(f"{agent}'s conversation opens",
                       lambda: client.page("menubar", do="find", role="textbox", name=f"Message {agent}")["count"] == 1, 10)

        def back() -> None:
            client.page("menubar", do="click", role="button", name="Back")
            wait_until("the list is back", lambda: client.page("menubar", do="find", role="textbox")["count"] == 0, 10)

        open_agent("Researcher")
        client.page("menubar", do="type", role="textbox", name="Message Researcher", text=draft)
        wait_until("the draft is in Researcher's box", lambda: draft in field("Researcher"), 5)
        record.check("the draft is in Researcher's box", True)
        back()
        open_agent("Critic")
        record.check("Critic's box does not hold it", draft not in field("Critic"), {"critic": field("Critic")[:120]})
        back()
        open_agent("Researcher")
        record.check("coming back, Researcher's box still holds it", wait_quietly(lambda: draft in field("Researcher"), 5) is not None)
        client.ask("clickIcon")
        wait_until("the panel closes", lambda: not app.state()["menubar"]["panelVisible"], 10)
        client.ask("clickIcon")
        wait_until("the panel opens again", lambda: app.state()["menubar"]["panelVisible"], 10)
        if client.page("menubar", do="find", role="textbox", name="Message Researcher")["count"] == 0:
            open_agent("Researcher")
        record.check("after the panel closes and opens, it still holds it",
                     wait_quietly(lambda: draft in field("Researcher"), 5) is not None)
        client.ask("clickIcon")
    finally:
        app.quit()
        host.stop()
        app.forget()


LONG_AWAY_S = 6 * 60


def scenario_longaway(record: Record, scratch: Scratch) -> None:
    with Prompted(record, scratch, "Allow", minute_ms=6000) as it:
        assert it.app and it.host and it.log and it.app.client
        host, app, log = it.host, it.app, it.log
        log.wait_for("macOS presents the waiting delivery", banner(app.bundle), 15)
        host.use(StandIn(scratch))
        before = front()
        screen_step("clicking the first banner, to be at the window")
        pressed = scratch.press("clicking the first banner")
        press_when_shown("clicking the first banner", "press-group", DELIVERY_TITLE)
        try:
            wait_until("the test build comes forward", lambda: front().get("pid") == app.pid, 5)
        except Failed:
            pressed["missed"] = True
            raise
        hand_back(app, before)
        hidden = time.monotonic()
        while time.monotonic() < hidden + LONG_AWAY_S:
            time.sleep(5)
        shown = len(log.matching(banner(app.bundle)))
        host.send("Researcher", f"{StandIn.ASK}: ask me something")
        host.send("Scribe", "Say something short; this is a probe test.")
        wait_until("both runs leave a row", lambda: len(
            [r for r in host.rows() if r["kind"] == "outcome" or "question" in r["title"]]) == 2, 30)
        wait_until("the window takes the question", lambda: any(
            "question" in r["title"] and r["status"] == "delivered" for r in host.rows("needs_you")), 30)
        answer_the_question(host)
        def taken() -> list[dict]:
            return [{k: r[k] for k in ("kind", "status")} for r in host.rows()
                    if r["kind"] == "outcome" or "question" in r["title"]]

        claimed = wait_quietly(lambda: len(taken()) == 3 and all(r["status"] == "delivered" for r in taken()), 90)
        record.check("after six minutes hidden: the window takes the question and both finished runs",
                     claimed is not None, None if claimed else {"rows": taken()})
        if claimed:
            presented = wait_quietly(lambda: len(log.matching(banner(app.bundle))) >= shown + 2, 10)
            record.check("and each is a banner", presented is not None,
                         {"banners": len(log.matching(banner(app.bundle))) - shown})


def scenario_escape(record: Record, scratch: Scratch) -> None:
    host = Host(scratch)
    record.secrets.append(host.token)
    host.seed()
    app = App(scratch)
    try:
        client = app.launch()
        connect(app, host)
        wait_until("the panel is made", lambda: app.state()["menubar"]["attached"], 20)
        client.ask("close", window="main")
        wait_until("the window closes", lambda: not visible(app, "main"), 10)
        run(["open", "-a", "Finder"], check=True)
        wait_until("Finder is in front", lambda: front().get("bundle") == "com.apple.finder", 10)
        screen_step("clicking the icon for real")
        before = front()
        real_click_icon(app, "clicking the icon for real")
        record.check("a real click opens the panel",
                     wait_quietly(lambda: app.state()["menubar"]["panelVisible"], 5) is not None, stop=True)
        keyboard = wait_quietly(lambda: any(w["label"] == "menubar" and w["focused"] for w in app.state()["windows"]), 3)
        record.check("the panel has the keyboard", keyboard is not None,
                     None if keyboard else {"front": front().get("bundle")})
        if keyboard is None:
            closed = None
            record.observe("a real Escape closes the panel", "not reached: the panel never had the keyboard")
            record.observe("the app that was in front is in front again", "not reached: the panel never had the keyboard")
        else:
            real_key(app, "escape", "menubar")
            closed = wait_quietly(lambda: not app.state()["menubar"]["panelVisible"], 5)
            record.check("a real Escape closes the panel", closed is not None)
            record.check("the app that was in front is in front again",
                         wait_quietly(lambda: front().get("pid") == before.get("pid"), 5) is not None,
                         {"before": before.get("bundle"), "after": front().get("bundle")})
        if not closed:
            client.ask("clickIcon")
    finally:
        app.quit()
        host.stop()
        app.forget()


SCROLL_BARS = {"classic": "Always", "overlay": "WhenScrolling"}
NEW_AGENT = "New agentSomebody new in this group"
NO_KEY = "Add an API key before your agents can reply."
ASKER = "Researcher"
UNDO = "Undo⌘Z"
GLYPH_AMBER = 20
GLYPH_OUTLINED = 0.8
GLYPH_EYE = 2
CROWDED = (900, 700)
SETTINGS_SECTIONS = ("General", "Host", "Provider", "Limits", "Permissions", "Machines", "Account", "Appearance",
                     "Notifications", "Shortcuts", "Skills", "Compost", "About")


class AtWindow:

    def __init__(self, record: Record, scratch: Scratch, what: str, scroll_bars: str = "",
                 model: type[StandIn] | None = None, host: Host | None = None, seeded: bool = True,
                 folder: str = "") -> None:
        self.record = record
        self.folder = folder or scroll_bars
        self.seeded = seeded
        self.scratch = scratch
        self.what = what
        self.scroll_bars = scroll_bars
        self.model = model
        self.shared = host
        self.app: App | None = None
        self.host: Host | None = host
        self.stand_in: StandIn | None = None
        self.before: dict | None = None
        self.window: dict = {}

    def __enter__(self) -> "AtWindow":
        try:
            self._open()
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def _open(self) -> None:
        if not self.shared:
            self.host = Host(self.scratch) if self.seeded else Host(self.scratch, root=own_root(self.scratch))
            self.record.secrets.append(self.host.token)
            if self.seeded:
                self.host.seed()
            else:
                self.host.start()
        assert self.host
        if self.model:
            self.stand_in = self.model(self.scratch)
            self.host.use(self.stand_in)
        self.app = App(self.scratch, folder=self.folder)
        screen_step(self.what)
        self.before = front()
        self.app.launch(background=False, hidden=False, scroll_bars=SCROLL_BARS.get(self.scroll_bars))
        connect(self.app, self.host, AGENTS if self.seeded else [])
        app = self.app
        wait_until("the test build is in front", lambda: front().get("pid") == app.pid, 10)
        self.window = wait_until("the window is on screen", lambda: next(
            (w for w in helper("windows", str(app.pid)) if w["layer"] == 0 and w["width"] >= 250), None), 10)

    def __exit__(self, *_: Any) -> None:
        if self.app and self.before and self.app.alive():
            try:
                hand_back(self.app, self.before)
            except (Failed, Refused, OSError):
                pass
        if self.app:
            self.app.quit()
        if self.host and not self.shared:
            self.host.stop()
        if self.app:
            self.app.forget()
        self.app = self.host = None


def count(app: App, role: str, name: str, window: str = "main") -> int:
    assert app.client
    return app.client.page(window, do="find", role=role, name=name)["count"]


def press_in_page(app: App, role: str, name: str) -> None:
    assert app.client
    app.client.page("main", do="click", role=role, name=name)


def has_keys(app: App, window: str = "main") -> bool:
    return any(w.get("label") == window and w.get("focused") for w in app.state()["windows"])


def locked() -> bool:
    return bool(helper("access").get("locked"))


def unlocked(what: str) -> None:
    if locked():
        raise Refused(f"{what}: the screen is locked")


def owns_keys(app: App, what: str, window: str = "main") -> None:
    unlocked(what)
    keys_ready(app, what, window)


def keys_ready(app: App, what: str, window: str = "main") -> None:
    ahead = front()
    if ahead.get("pid") != app.pid:
        raise Refused(f"{what}: {ahead.get('bundle') or 'another app'} is in front, not the test build")
    if not wait_quietly(lambda: has_keys(app, window), 2):
        raise Refused(f"{what}: the test build's {window} window does not have the keyboard")


def covers(window: dict, display: dict) -> bool:
    return (window["x"] <= display["x"] and window["y"] <= display["y"]
            and window["x"] + window["width"] >= display["x"] + display["width"]
            and window["y"] + window["height"] >= display["y"] + display["height"])


def contains(rect: dict, x: float, y: float) -> bool:
    return rect["x"] <= x < rect["x"] + rect["width"] and rect["y"] <= y < rect["y"] + rect["height"]


def overlaps(a: dict, b: dict) -> bool:
    return (a["x"] < b["x"] + b["width"] and b["x"] < a["x"] + a["width"]
            and a["y"] < b["y"] + b["height"] and b["y"] < a["y"] + a["height"])


LOOK_THROUGH = frozenset({"Dock", "Window Server", "loginwindow"})


def in_the_way(seen: dict, x: float, y: float, pid: int | None, main: dict) -> str | None:
    top = next((w for w in seen["windows"] if contains(w, x, y) and w.get("alpha", 1) > 0
                and not (covers(w, seen["display"]) and w.get("owner") in LOOK_THROUGH)), None)
    if top is None:
        return f"no window is at {x:.0f},{y:.0f}"
    if top["pid"] != pid:
        return f"a window of {top.get('owner') or 'process ' + str(top['pid'])} (layer {top['layer']}) is over {x:.0f},{y:.0f}"
    if any(abs(top[key] - main[key]) > 1 for key in ("x", "y", "width", "height")):
        return f"a window of the test build other than its main window (layer {top['layer']}) is over {x:.0f},{y:.0f}"
    return None


class Covered(Refused):
    pass


def clear_at(app: App, x: float, y: float, what: str) -> None:
    unlocked(what)
    blocked = in_the_way(helper("screen"), x, y, app.pid, helper("frame", str(app.pid)))
    if blocked:
        raise Covered(f"{what}: {blocked}")
    keys_ready(app, what)


def cleared(app: App, x: float, y: float, what: str) -> tuple[float, float]:
    try:
        clear_at(app, x, y, what)
        return x, y
    except Covered as why:
        frame = helper("frame", str(app.pid))
        inside = (x - frame["x"], y - frame["y"])
        reach, points = app.placement
        try:
            now = place_window(app, reach, [*points, (what, *inside)])
        except Refused as nowhere:
            raise Refused(f"{why}, and moving the window did not help: {nowhere}") from None
        x, y = now["x"] + inside[0], now["y"] + inside[1]
        clear_at(app, x, y, what)
        return x, y


def real_click(app: App, x: float, y: float, what: str, count: int = 1) -> None:
    person_away(what)
    x, y = cleared(app, x, y, what)
    helper("click", str(app.pid), f"{x:.1f}", f"{y:.1f}", str(count))


def real_drag(app: App, start: tuple[float, float], end: tuple[float, float], what: str) -> dict:
    person_away(what)
    x, y = cleared(app, *start, what)
    return helper("drag", str(app.pid), *(f"{value:.1f}" for value in (x, y, end[0] + x - start[0], end[1] + y - start[1])))


def real_scroll(app: App, x: float, y: float, lines: int, what: str) -> None:
    person_away(what)
    x, y = cleared(app, x, y, what)
    helper("scroll", str(app.pid), f"{x:.1f}", f"{y:.1f}", str(lines))


MENU_BAR_LAYER = 25


def over_icon(seen: dict, x: float, y: float, pid: int | None) -> str | None:
    above = next((w for w in seen["windows"] if contains(w, x, y) and w["layer"] > MENU_BAR_LAYER and w["pid"] != pid
                  and w.get("alpha", 1) > 0 and not (covers(w, seen["display"]) and w.get("owner") in LOOK_THROUGH)), None)
    if above is None:
        return None
    return f"a window of {above.get('owner') or 'process ' + str(above['pid'])} (layer {above['layer']}) is over {x:.0f},{y:.0f}"


def icon_hit(hit: dict, icon: dict, pid: int | None) -> bool:
    top = (hit.get("chain") or [{}])[0]
    return (hit.get("pid") == pid and top.get("role") == "AXMenuBarItem"
            and all(abs(top.get(key, math.inf) - icon[key]) <= 1 for key in ("x", "y", "width", "height")))


def real_click_icon(app: App, what: str) -> None:
    person_away(what)
    unlocked(what)
    icon = helper("icon", str(app.pid))
    x, y = icon["x"] + icon["width"] / 2, icon["y"] + icon["height"] / 2
    blocked = over_icon(helper("screen"), x, y, app.pid)
    if blocked:
        raise Refused(f"{what}: {blocked}")
    hit = helper("hit", f"{x:.1f}", f"{y:.1f}")
    if not icon_hit(hit, icon, app.pid):
        top = (hit.get("chain") or [{}])[0]
        raise Refused(f"{what}: Accessibility finds {top.get('role') or 'nothing'} of process {hit.get('pid')} "
                      f"at {x:.0f},{y:.0f}, not the test build's menu bar icon")
    helper("click-icon", str(app.pid))


def obstructions(seen: dict, pid: int | None) -> list[dict]:
    windows, visible, display = seen["windows"], seen["visible"], seen["display"]
    ours = next((index for index, w in enumerate(windows) if w["pid"] == pid and w["layer"] == 0), len(windows))
    return [w for w in windows[:ours] if w["pid"] != pid and w["layer"] >= 0 and w.get("alpha", 1) > 0
            and not covers(w, display) and overlaps(w, visible)
            and not (w.get("owner") == "Window Server" and w["width"] >= display["width"])]


def overlap_area(a: dict, b: dict) -> float:
    return (max(0, min(a["x"] + a["width"], b["x"] + b["width"]) - max(a["x"], b["x"]))
            * max(0, min(a["y"] + a["height"], b["y"] + b["height"]) - max(a["y"], b["y"])))


def covering(spot: tuple[float, float], points: list[tuple[str, float, float]],
             blocking: list[dict]) -> list[tuple[str, str]]:
    found = []
    for label, x, y in points:
        over = next((w for w in blocking if contains(w, spot[0] + x, spot[1] + y)), None)
        if over:
            found.append((label, over.get("owner") or f"process {over['pid']}"))
    return found


def candidates(width: float, height: float, visible: dict, blocking: list[dict], at: tuple[float, float],
               points: list[tuple[str, float, float]]) -> list[tuple[float, float]]:
    right = visible["x"] + visible["width"] - width
    bottom = visible["y"] + visible["height"] - height
    xs = ({at[0], visible["x"], (visible["x"] + right) / 2, right}
          | {w["x"] + w["width"] for w in blocking} | {w["x"] - width for w in blocking})
    ys = ({at[1], visible["y"], (visible["y"] + bottom) / 2, bottom}
          | {w["y"] + w["height"] for w in blocking} | {w["y"] - height for w in blocking})
    spots = {(round(x), round(y)) for x in xs for y in ys
             if visible["x"] <= x <= right and visible["y"] <= y <= bottom}

    def cost(spot: tuple[float, float]) -> tuple:
        rect = {"x": spot[0], "y": spot[1], "width": width, "height": height}
        return (len(covering(spot, points, blocking)), sum(overlap_area(rect, w) for w in blocking),
                abs(spot[0] - at[0]) + abs(spot[1] - at[1]), spot)

    return sorted(spots, key=cost)


PLACES = 12
EDGE_MARGIN = 100


def inset(visible: dict, width: float, height: float, margin: float) -> dict:
    across = min(margin, max(0, (visible["width"] - width) / 2))
    down = min(margin, max(0, (visible["height"] - height) / 2))
    return {"x": visible["x"] + across, "y": visible["y"] + down,
            "width": visible["width"] - 2 * across, "height": visible["height"] - 2 * down}


def place_window(app: App, reach: tuple[float, float] = (0, 0),
                 points: list[tuple[str, float, float]] = ()) -> dict:
    seen = helper("screen")
    now = helper("frame", str(app.pid))
    width, height = now["width"] + reach[0], now["height"] + reach[1]
    area = inset(seen["visible"], width, height, EDGE_MARGIN if any(reach) else 0)
    spots = candidates(width, height, area, obstructions(seen, app.pid), (now["x"], now["y"]), list(points))
    if not spots:
        raise Refused(f"a {width:.0f} by {height:.0f} window does not fit inside the menu bar and the Dock")
    best: list[tuple[str, str]] = []
    for spot in spots[:PLACES]:
        if (now["x"], now["y"]) != spot:
            helper("place", str(app.pid), str(spot[0]), str(spot[1]))
        taken = wait_quietly(lambda: here if abs(
            (here := helper("frame", str(app.pid)))["x"] - spot[0]) <= 1 and abs(here["y"] - spot[1]) <= 1 else None, 5)
        if not taken:
            now = helper("frame", str(app.pid))
            refused = [("the window", f"macOS kept it at {now['x']:.0f},{now['y']:.0f} instead of {spot[0]},{spot[1]}")]
            best = best or refused
            continue
        now = taken
        live = helper("screen") if points else seen
        covered = [(label, blocked) for label, x, y in points
                   if (blocked := in_the_way(live, now["x"] + x, now["y"] + y, app.pid, now))]
        if not covered:
            app.placement = (reach, list(points))
            return now
        if not best or len(covered) < len(best):
            best = covered
    raise Refused(f"no place on the screen keeps every target clear; at the best one, {best[0][1]} ({best[0][0]})")


def real_key(app: App, chord: str, window: str = "main") -> None:
    person_away(f"pressing {chord}")
    owns_keys(app, f"pressing {chord}", window)
    held = helper("key", chord)["flags"] & HELD_MODIFIERS
    if held:
        try:
            still = f"{helper('release')['flags'] & HELD_MODIFIERS:#x} after release"
        except Failed as why:
            still = f"release failed: {why}"
        raise Failed(f"a modifier stayed down after {chord} (flags {held:#x}, {still})")


def focus_in(app: App, window: str = "main") -> dict:
    assert app.client
    return app.client.page(window, do="focus") or {}


def settled_find(app: App, role: str, name: str) -> list[dict]:
    return wait_quietly(lambda: found if len(found := helper("find", str(app.pid), role, name)) == 1 else None,
                        10) or helper("find", str(app.pid), role, name)


def open_new_agent(app: App) -> None:
    press_in_page(app, "button", "Make something new")
    wait_until("the menu opens", lambda: count(app, "menuitem", NEW_AGENT) == 1, 10)
    press_in_page(app, "menuitem", NEW_AGENT)
    wait_until("New agent opens", lambda: count(app, "dialog", "New agent") == 1, 10)


def open_asking(app: App, agent: str) -> None:
    row = f"{agent}, Has a question"
    wait_until(f"the sidebar shows {agent} has a question", lambda: count(app, "button", row) == 1, 15)
    press_in_page(app, "button", row)


def open_questions(app: App) -> None:
    wait_until("For you counts one question", lambda: count(app, "button", "For you, 1 question") == 1, 15)
    press_in_page(app, "button", "For you, 1 question")
    wait_until("For you opens", lambda: count(app, "button", "Open Questions") == 1, 10)
    press_in_page(app, "button", "Open Questions")
    wait_until("Questions opens", lambda: count(app, "dialog", "Questions") == 1, 10)


def close_dialog(app: App, name: str) -> None:
    press_in_page(app, "button", "Close dialog")
    wait_until(f"{name} closes", lambda: count(app, "dialog", name) == 0, 10)


def scenario_newagent(record: Record, scratch: Scratch) -> None:
    with AtWindow(record, scratch, "opening New agent in the window") as at:
        assert at.app and at.app.client
        app, window = at.app, at.window
        record.check("the window opens at 1280 by 820", (window["width"], window["height"]) == (1280, 820),
                     window, stop=True)
        open_new_agent(app)
        app.client.page("main", do="type", role="textbox", name="Name", text="Probe agent")
        buttons = settled_find(app, "AXButton", "Create agent")
        inside = [b for b in buttons if window["y"] <= b["y"] and b["y"] + b["height"] <= window["y"] + window["height"]
                  and window["x"] <= b["x"] and b["x"] + b["width"] <= window["x"] + window["width"]]
        record.check("New agent shows one Create agent button, inside the window without scrolling",
                     len(buttons) == 1 and len(inside) == 1, {"buttons": buttons, "window": window}, stop=True)
        person_away("pressing Create agent through Accessibility")
        helper("press-one", str(app.pid), "AXButton", "Create agent")
        made = wait_quietly(lambda: "Probe agent" in app.client.page("main", do="view")["agents"], 10)
        record.check("an Accessibility press on Create agent creates the agent", made is not None,
                     None if made else {"agents": app.client.page("main", do="view")["agents"]})


def waiting_glyph(item: dict) -> bool:
    return (item["amber"] >= GLYPH_AMBER and item["outlined"] >= item["sides"] * GLYPH_OUTLINED
            and item["eye"] >= GLYPH_EYE)


def tray_shows(item: dict, waiting: bool) -> bool:
    asking = f"{ASKER} is waiting on you" in item["help"] and item["title"] == "1"
    if waiting:
        return waiting_glyph(item) and asking
    return not item["amber"] and "waiting on you" not in item["help"]


def tray_faults(states: dict) -> list[str]:
    faults = []
    if states["idle"]["amber"]:
        faults.append(f"with nothing waiting the glyph shows {states['idle']['amber']} amber pixels")
    for name in ("waiting", "undone"):
        item = states[name]
        if item["amber"] < GLYPH_AMBER:
            faults.append(f"{name}: the glyph shows {item['amber']} amber pixels while a question waits")
        elif item["outlined"] < item["sides"] * GLYPH_OUTLINED:
            faults.append(f"{name}: a dark outline meets the amber on {item['outlined']} of {item['sides']} sides")
        elif item["eye"] < GLYPH_EYE:
            faults.append(f"{name}: the amber glyph has {item['eye']} dark eye pixels")
        if f"{ASKER} is waiting on you" not in item["help"]:
            faults.append(f"{name}: the tooltip reads {item['help']!r}")
        if item["title"] != "1":
            faults.append(f"{name}: the count beside the glyph reads {item['title']!r}")
    if states["heldPending"] != 1:
        faults.append(f"the held answer was read with {states['heldPending']} questions on the host, not one held")
    if states["held"]["amber"] or "waiting on you" in states["held"]["help"]:
        faults.append(f"while the answer is held the glyph shows {states['held']['amber']} amber pixels "
                      f"and the tooltip reads {states['held']['help']!r}")
    return faults


def scenario_trayquestion(record: Record, scratch: Scratch) -> None:
    with AtWindow(record, scratch, "reading the menu bar icon while a question waits", model=StandIn) as at:
        assert at.app and at.host
        app, host = at.app, at.host
        shot = str(scratch.root / "status-item.png")

        def item() -> dict:
            return helper("status-item", str(app.pid), shot)

        wait_until("the panel is made", lambda: app.state()["menubar"]["attached"], 20)
        states: dict[str, Any] = {"idle": item()}
        host.send(ASKER, f"{StandIn.ASK}: ask me something")
        wait_until("the question waits for an answer", lambda: host.call("pending_approvals"), 30)
        open_questions(app)
        first = f"{StandIn.ANSWER}1"
        wait_until("Questions shows the first choice with its key", lambda: count(app, "button", first) == 1, 15)
        states["waiting"] = wait_quietly(lambda: now if tray_shows(now := item(), True) else None, 15) or item()
        press_in_page(app, "button", first)
        states["heldPending"] = len(host.call("pending_approvals"))
        seen: list[dict] = []

        def held() -> dict | None:
            seen.append(item())
            return seen[-1] if tray_shows(seen[-1], False) else None

        states["held"] = wait_quietly(held, 2) or seen[-1]
        record.check("the held answer still offers Undo", count(app, "button", UNDO) == 1,
                     {"states": states}, stop=True)
        press_in_page(app, "button", UNDO)
        states["undone"] = wait_quietly(lambda: now if tray_shows(now := item(), True) else None, 5) or item()
        faults = tray_faults(states)
        record.check("the menu bar glyph is amber with a dark outline and the tooltip names who waits while a "
                     "question waits, clears while the answer is held, and comes back on Undo", not faults,
                     {"faults": faults, "states": states} if faults else None)


def in_order(text: str, names: list[str]) -> list[str]:
    return sorted((name for name in names if name in text), key=text.index)


def scenario_agentkeys(record: Record, scratch: Scratch) -> None:
    with AtWindow(record, scratch, "moving between agents with the keyboard", model=StandIn) as at:
        assert at.app and at.app.client and at.host
        app, host, client = at.app, at.host, at.app.client
        names = {host.agent_id(name): name for name in AGENTS}

        def shown() -> str | None:
            return names.get(client.page("main", do="view")["selected"])

        def opens(name: str) -> bool:
            return wait_quietly(lambda: shown() == name or None, 5) is not None

        def focus_on(role: str, name: str) -> dict | None:
            return wait_quietly(lambda: now if (now := focus_in(app)).get("role") == role
                                and now.get("name", "").startswith(name) else None, 3)

        wait_until("a conversation is open", lambda: shown() is not None, 10)
        order = in_order(client.page("main", do="text", role="navigation", name="Agent conversations"), AGENTS)
        record.check("the sidebar lists the group", sorted(order) == sorted(AGENTS), order, stop=True)
        record.check("another agent is open first", shown() != order[1], {"shown": shown()}, stop=True)
        real_key(app, "cmd+2")
        record.check("Command 2 opens the second agent in the sidebar", opens(order[1]),
                     {"order": order, "shown": shown()}, stop=True)
        record.check("focus lands in its composer",
                     focus_on("combobox", f"Write to {order[1]}") is not None, focus_in(app))
        real_key(app, "ctrl+tab")
        record.check("Control Tab opens the next agent", opens(order[2]), {"order": order, "shown": shown()}, stop=True)
        record.check("focus lands in its composer after Control Tab",
                     focus_on("combobox", f"Write to {order[2]}") is not None, focus_in(app))
        real_key(app, "ctrl+shift+tab")
        record.check("Control Shift Tab opens the previous agent", opens(order[1]),
                     {"order": order, "shown": shown()}, stop=True)
        away = next(name for name in order if name not in (ASKER, shown()))
        real_key(app, f"cmd+{order.index(away) + 1}")
        record.check(f"Command {order.index(away) + 1} opens {away}", opens(away), {"shown": shown()}, stop=True)
        host.send(ASKER, f"{StandIn.ASK}: ask me something")
        wait_until("the question waits for an answer", lambda: host.call("pending_approvals"), 30)
        real_key(app, f"cmd+{order.index(ASKER) + 1}")
        record.check(f"Command {order.index(ASKER) + 1} opens {ASKER}", opens(ASKER), {"shown": shown()}, stop=True)
        record.check(f"focus lands on {ASKER}'s question",
                     focus_on("button", StandIn.ANSWER) is not None, focus_in(app))
        open_new_agent(app)
        real_key(app, "ctrl+tab")
        real_key(app, f"cmd+{order.index(away) + 1}")
        moved = wait_quietly(lambda: True if shown() != ASKER or count(app, "dialog", "New agent") != 1 else None, 2)
        record.check("with New agent open, Control Tab and a number key change neither the conversation "
                     "nor the dialog", moved is None, {"shown": shown(), "dialogs": count(app, "dialog", "New agent")},
                     stop=True)
        close_dialog(app, "New agent")
        real_key(app, f"cmd+{order.index(away) + 1}")
        record.check(f"once New agent closes, the same Command {order.index(away) + 1} opens {away}", opens(away),
                     {"shown": shown()})


def scenario_menuanswer(record: Record, scratch: Scratch) -> None:
    with AtWindow(record, scratch, "answering from the command menu", model=StandIn) as at:
        assert at.app and at.host
        app, host = at.app, at.host
        host.send(ASKER, f"{StandIn.ASK}: ask me something")
        wait_until("the question waits for an answer", lambda: host.call("pending_approvals"), 30)
        open_asking(app, ASKER)
        wait_until("the window shows the question", lambda: count(app, "button", StandIn.ANSWER) >= 1, 15)
        real_key(app, "cmd+k")
        opened = wait_quietly(lambda: count(app, "dialog", "Command menu") == 1, 5)
        record.check("Command K opens the command menu", opened is not None, stop=True)
        real_key(app, "tab")
        real_key(app, "return")
        answered = wait_quietly(lambda: not host.call("pending_approvals"), 15)
        record.check("Command K, Tab, Return answers the waiting question", answered is not None,
                     None if answered else {"pending": len(host.call("pending_approvals")), "focus": focus_in(app)},
                     stop=True)
        assert at.stand_in
        stand_in = at.stand_in
        given = wait_quietly(lambda: stand_in.answers, 15) or []
        record.check(f"the answer the model receives is {StandIn.ANSWER}, the first choice",
                     any(one.startswith(f"The operator answered: {StandIn.ANSWER}\n") for one in given), given)


def scenario_settingstabs(record: Record, scratch: Scratch) -> None:
    with AtWindow(record, scratch, "moving through Settings with the keyboard") as at:
        assert at.app
        app = at.app
        press_in_page(app, "button", "App settings")
        wait_until("Settings opens", lambda: count(app, "tab", "General") == 1, 10)
        press_in_page(app, "tab", "General")
        first = wait_quietly(lambda: now if ((now := focus_in(app)).get("role"), now.get("name")) == ("tab", "General")
                             else None, 3) or focus_in(app)
        real_key(app, "down")
        moved = wait_quietly(lambda: (now if (now := focus_in(app)).get("role") == "tab"
                                      and now.get("name") != first.get("name") else None), 3)
        record.check("an arrow key moves along the Settings sections", first.get("role") == "tab" and moved,
                     {"first": first, "after": focus_in(app)}, stop=True)
        real_key(app, "tab")
        left = wait_quietly(lambda: now if (now := focus_in(app)).get("role") not in (None, "tab") else None, 3)
        record.check("the next Tab leaves the sections", left is not None, left or focus_in(app))
        real_key(app, "shift+tab")
        back = wait_quietly(lambda: now if ((now := focus_in(app)).get("role"), now.get("name")) == ("tab", moved["name"])
                            else None, 3)
        record.check("Shift Tab comes back to the section chosen, so the sections are one Tab stop",
                     back is not None, back or focus_in(app))


def bars_apart(laid: dict[str, dict]) -> list[str]:
    classic, overlay = laid["classic"], laid["overlay"]
    faults = []
    if classic["sections"]["gutter"] <= 0:
        faults.append(f"classic scroll bars did not take: the section list has a {classic['sections']['gutter']} pt gutter")
    if overlay["sections"]["gutter"] != 0:
        faults.append(f"overlay scroll bars did not take: the section list has a {overlay['sections']['gutter']} pt gutter")
    for mode, one in laid.items():
        box = one["newAgent"]
        off = (box["left"] + box["right"] - box["viewport"]["width"]) / 2
        if abs(off) > 1:
            faults.append(f"newAgent sits {off:+g} pt off the window's center with {mode} scroll bars")
    for key in ("sections", "general", "yourName", "pane", "newAgent"):
        a, b = classic[key], overlay[key]
        if abs(a["width"] - b["width"]) > 1 or abs(a["left"] - b["left"]) > 1:
            faults.append(f"{key} is {a['width']:g} wide at {a['left']:g} with classic scroll bars "
                          f"and {b['width']:g} wide at {b['left']:g} with overlay ones")
    return faults


def ring_faults(mode: str, pointer: dict, keyboard: dict | None) -> list[str]:
    faults = []
    if pointer.get("ring"):
        faults.append(f"with {mode} scroll bars the panel shows a focus ring on {pointer.get('name')!r} "
                      "after a pointer click")
    if not keyboard:
        faults.append(f"with {mode} scroll bars Tab in the panel reached no agent row")
    elif not keyboard["ring"]:
        faults.append(f"with {mode} scroll bars Tab focused {keyboard['name']!r} and drew no ring")
    elif keyboard["clipped"]:
        faults.append(f"with {mode} scroll bars the ring on {keyboard['name']!r} is cut off")
    return faults


def held_still(what: str, read: Callable[[], Any]) -> Any:
    seen: list[Any] = []

    def still() -> Any:
        now = read()
        steady = bool(seen) and seen[-1] == now
        seen.append(now)
        return now if steady else None

    return wait_until(what, still, 5)


def lay_out(app: App) -> dict:
    assert app.client
    client = app.client

    def box(role: str, name: str) -> dict:
        return held_still(f"{name} holds still", lambda: client.page("main", do="box", role=role, name=name))

    press_in_page(app, "button", "App settings")
    wait_until("Settings opens", lambda: count(app, "textbox", "Your name") == 1, 10)
    laid = {"sections": box("tablist", "Settings sections"), "general": box("tab", "General"),
            "yourName": box("textbox", "Your name")}
    press_in_page(app, "tab", "Provider")
    wait_until("Provider opens", lambda: count(app, "tabpanel", "Provider") == 1, 10)
    laid["pane"] = box("tabpanel", "Provider")
    app.client.page("main", do="key", key="Escape")
    wait_until("Settings closes", lambda: count(app, "tablist", "Settings sections") == 0, 10)
    open_new_agent(app)
    laid["newAgent"] = box("dialog", "New agent")
    close_dialog(app, "New agent")
    return laid


def panel_focus(app: App) -> tuple[dict, dict | None]:
    assert app.client and app.pid
    real_click_icon(app, "clicking the icon for real")
    wait_until("the panel opens with the keyboard", lambda: any(
        w["label"] == "menubar" and w["visible"] and w["focused"] for w in app.state()["windows"]), 5)
    wait_until("the panel lists the group", lambda: all(a in app.client.page("menubar", do="text") for a in AGENTS), 10)
    pointer = focus_in(app, "menubar")
    real_key(app, "tab", "menubar")
    keyboard = wait_quietly(lambda: (now if (now := focus_in(app, "menubar")).get("ring") and any(
        now.get("name", "").startswith(agent) for agent in AGENTS) else None), 3) or focus_in(app, "menubar")
    real_key(app, "escape", "menubar")
    wait_until("the panel closes", lambda: not app.state()["menubar"]["panelVisible"], 5)
    return pointer, keyboard


def scenario_scrollbars(record: Record, scratch: Scratch) -> None:
    laid: dict[str, dict] = {}
    faults: list[str] = []
    host = Host(scratch)
    record.secrets.append(host.token)
    host.seed()
    try:
        for mode in SCROLL_BARS:
            with AtWindow(record, scratch, f"measuring the window with {mode} scroll bars", scroll_bars=mode,
                          host=host) as at:
                assert at.app
                laid[mode] = lay_out(at.app)
                pointer, keyboard = panel_focus(at.app)
                faults += ring_faults(mode, pointer, keyboard)
                record.observe(f"the panel's focus with {mode} scroll bars", {"pointer": pointer, "keyboard": keyboard})
    finally:
        host.stop()
    record.check("Settings and New agent lay out the same with classic scroll bars as with overlay ones, New agent centered",
                 not bars_apart(laid), {"faults": bars_apart(laid), "laid": laid} if bars_apart(laid) else None)
    record.check("the panel draws a whole focus ring only after a key press, with either scroll bars",
                 not faults, faults or None)


def crowded_layout(app: App) -> dict:
    assert app.client
    sections = settled_find(app, "AXTabGroup", "Settings sections")
    return {"sections": sections,
            "nav": app.client.page("main", do="box", role="tablist", name="Settings sections"),
            "tabs": {name: helper("find", str(app.pid), "AXRadioButton", name) for name in SETTINGS_SECTIONS},
            "banner": settled_find(app, "AXStaticText", NO_KEY),
            "window": next(w for w in helper("windows", str(app.pid)) if w["layer"] == 0 and w["width"] >= 250)}


def crowded_faults(tag: str, laid: dict) -> list[str]:
    window = laid["window"]
    if (window["width"], window["height"]) != CROWDED:
        return [f"{tag}: the window is {window['width']:g} by {window['height']:g}"]
    if len(laid["sections"]) != 1 or len(laid["banner"]) != 1:
        return [f"{tag}: {len(laid['sections'])} section lists and {len(laid['banner'])} no-key banners on screen"]
    box, banner = laid["sections"][0], laid["banner"][0]
    bottom = window["y"] + window["height"]
    faults = []
    nav = laid["nav"]
    if nav["bottom"] > nav["viewport"]["height"] + 0.5:
        faults.append(f"{tag}: the section list ends {nav['bottom'] - nav['viewport']['height']:g} pt below the window")
    for name, found in laid["tabs"].items():
        if len(found) != 1:
            faults.append(f"{tag}: {len(found)} {name} sections")
        elif found[0]["y"] < box["y"] - 0.5 or found[0]["y"] + found[0]["height"] > box["y"] + box["height"] + 0.5:
            faults.append(f"{tag}: {name} is cut off by the section list")
    if banner["x"] < box["x"] + box["width"] - 0.5:
        faults.append(f"{tag}: the no-key banner starts at {banner['x']:g}, over the section list ending at "
                      f"{box['x'] + box['width']:g}")
    if banner["y"] + banner["height"] > bottom + 0.5:
        faults.append(f"{tag}: the no-key banner is below the window")
    return faults


def scenario_nokey(record: Record, scratch: Scratch) -> None:
    faults: list[str] = []
    host = Host(scratch)
    record.secrets.append(host.token)
    host.seed()
    try:
        for mode in SCROLL_BARS:
            with AtWindow(record, scratch, f"crowding Settings with {mode} scroll bars", scroll_bars=mode,
                          host=host) as at:
                assert at.app
                app = at.app
                helper("size", str(app.pid), *map(str, CROWDED))
                wait_until(f"the window takes {CROWDED[0]} by {CROWDED[1]}", lambda: any(
                    (w["width"], w["height"]) == CROWDED for w in helper("windows", str(app.pid))), 10)
                wait_until("the window asks for an API key", lambda: count(app, "button", "Open settings") == 1, 10)
                press_in_page(app, "button", "App settings")
                wait_until("Settings opens", lambda: count(app, "tablist", "Settings sections") == 1, 10)
                for surface in ("Light", "Dark"):
                    press_in_page(app, "tab", "Appearance")
                    press_in_page(app, "radio", f"Reading surface: {surface}")
                    wait_until(f"the {surface} reading surface is chosen", lambda: [
                        b["value"] for b in helper("find", str(app.pid), "AXRadioButton", f"Reading surface: {surface}")
                    ] == [1], 10)
                    press_in_page(app, "tab", "General")
                    wait_until("General opens", lambda: count(app, "textbox", "Your name") == 1, 10)
                    laid = crowded_layout(app)
                    tag = f"{surface.lower()} with {mode} scroll bars"
                    record.observe(f"Settings without a key, {tag}", laid)
                    faults += crowded_faults(tag, laid)
    finally:
        host.stop()
    record.check(f"without a key at {CROWDED[0]} by {CROWDED[1]}, light and dark, with either scroll bars, all "
                 f"{len(SETTINGS_SECTIONS)} sections show without scrolling and the no-key banner sits in the "
                 "content column", not faults, faults or None)


STYLES = ROOT / "src/styles.css"


def css_length(name: str, source: str | None = None) -> float:
    found = re.search(rf"^\s*--{re.escape(name)}:\s*([\d.]+)(rem|px);$", STYLES.read_text() if source is None else source,
                      re.M)
    if found is None:
        raise SystemExit(f"{STYLES.relative_to(ROOT)} has no --{name} in rem or px, which the probe measures the window's "
                         "top band by")
    return float(found.group(1)) * (16 if found.group(2) == "rem" else 1)


DEFAULT = (1280, 820)
COMPACT = (900, 600)
HEAD = css_length("frame-head-h")
TOPBAR = css_length("topbar-h")
LIGHTS = ("AXCloseButton", "AXMinimizeButton", "AXZoomButton")
BAND_ROLES = ("button", "heading", "textbox", "tab", "link", "combobox", "searchbox")
CONTROLS = tuple(role for role in BAND_ROLES if role != "heading")
CHROME = (("default", DEFAULT, True), ("compact", COMPACT, True), ("first run", DEFAULT, False))
LEAD = "Manager"


def screen_rect(frame: dict, box: dict) -> dict:
    return {"x": frame["x"] + box["left"], "y": frame["y"] + box["top"],
            "width": box["right"] - box["left"], "height": box["bottom"] - box["top"]}


def center(rect: dict) -> tuple[float, float]:
    return rect["x"] + rect["width"] / 2, rect["y"] + rect["height"] / 2


def moved(before: dict, after: dict) -> bool:
    return (any(abs(before[key] - after[key]) > 1 for key in ("x", "y", "width", "height"))
            or bool(before.get("minimized")) != bool(after.get("minimized")))


def light_overlaps(lights: list[dict], rects: list[dict]) -> list[dict]:
    return [{"light": light["kind"], "role": rect["role"], "name": rect["name"]}
            for light in lights for rect in rects if overlaps(light, rect)]


def hit_is(chain: list[dict], name: str) -> bool:
    wanted = " ".join(name.split())
    return any(wanted in " ".join(str(link.get("name", "")).split()) for link in chain[:3])


def on_light(chain: list[dict]) -> bool:
    return any(link.get("subrole") in LIGHTS for link in chain)


def hit_until(x: float, y: float, wanted: Callable[[dict], bool]) -> dict:
    seen: list[dict] = []

    def look() -> dict | None:
        seen.append(helper("hit", f"{x:.1f}", f"{y:.1f}"))
        return seen[-1] if wanted(seen[-1]) else None

    return wait_quietly(look, 1) or seen[-1]


def window_frame(app: App) -> dict:
    return helper("frame", str(app.pid))


SURFACES = ("dialog", "menu", "listbox", "log", "navigation", "main", "searchbox", "combobox")
NATIVE_CONTROLS = frozenset({"AXButton", "AXTextField", "AXTextArea", "AXLink", "AXRadioButton", "AXComboBox",
                             "AXPopUpButton", "AXCheckBox"})


def page_state(app: App, control: dict) -> dict:
    assert app.client
    state = {"view": app.client.page("main", do="view"), "focus": focus_in(app),
             **{role: app.client.page("main", do="find", role=role)["names"] for role in SURFACES}}
    if control["name"] and count(app, control["role"], control["name"]) == 1:
        state["control"] = app.client.page("main", do="text", role=control["role"], name=control["name"])
    return state


def page_changes(before: dict, after: dict) -> list[str]:
    return [key for key in before if before[key] != after.get(key)]


def band_boxes(app: App, band: float, roles: tuple[str, ...] = BAND_ROLES) -> tuple[list[dict], list[str]]:
    assert app.client
    boxes, unmeasured = [], []
    for role in roles:
        names = app.client.page("main", do="find", role=role)["names"]
        for name in sorted({name for name in names if name}):
            if names.count(name) != 1:
                unmeasured.append(f"{names.count(name)} {role}s named {name!r}")
                continue
            box = app.client.page("main", do="box", role=role, name=name)
            if box["top"] < band and box["bottom"] > 0 and box["right"] > box["left"]:
                boxes.append({"role": role, "name": name, **box})
    return boxes, unmeasured


def open_agent(app: App, host: Host, name: str) -> None:
    assert app.client
    client = app.client
    wanted = host.agent_id(name)
    if client.page("main", do="view")["selected"] != wanted:
        row = next(row for row in client.page("main", do="find", role="button")["names"] if row.startswith(f"{name}, "))
        client.page("main", do="click", role="button", name=row)
    wait_until(f"{name}'s conversation opens", lambda: client.page("main", do="view")["selected"] == wanted, 10)


def settle_view(app: App, host: Host | None) -> None:
    assert app.client
    app.client.page("main", do="key", key="Escape")
    if host is None:
        return
    wait_until("the conversations come back", lambda: count(app, "navigation", "Agent conversations") == 1, 10)
    open_agent(app, host, LEAD)
    if count(app, "button", "Conversation") == 1:
        press_in_page(app, "button", "Conversation")


def sized(app: App, size: tuple[int, int]) -> dict:
    helper("size", str(app.pid), *map(str, size))
    wait_until(f"the window takes {size[0]} by {size[1]}", lambda: (
        (now := window_frame(app))["width"], now["height"]) == size, 10)
    return held_still("the window holds still", lambda: window_frame(app))


def placed(app: App, points: list[tuple[str, float, float]], reach: tuple[float, float] = (0, 0)) -> dict:
    place_window(app, reach, points)
    return held_still("the window holds still", lambda: window_frame(app))


def native_band(app: App, frame: dict, band: float) -> list[dict]:
    return [{"x": item["x"], "y": item["y"], "width": item["width"], "height": item["height"],
             "role": item["role"], "name": item["name"][:80]}
            for item in helper("band", str(app.pid), f"{frame['y'] + band:.1f}")]


def band_controls(frame: dict, boxes: list[dict], native: list[dict]) -> list[dict]:
    controls = [{"role": box["role"], "name": box["name"], "x": box["left"], "y": box["top"],
                 "width": box["right"] - box["left"], "height": box["bottom"] - box["top"]}
                for box in boxes if box["role"] in CONTROLS]
    for item in native:
        if item["role"] not in NATIVE_CONTROLS:
            continue
        inside = {**item, "x": item["x"] - frame["x"], "y": item["y"] - frame["y"]}
        if not any(contains(known, *center(inside)) or contains(inside, *center(known)) for known in controls):
            controls.append({**inside, "name": inside["name"] if inside["role"] == "AXTextField" else ""})
    return controls


def control_label(control: dict) -> str:
    x, y = center(control)
    return control["name"] or f"the unnamed {control['role']} at {x:.0f},{y:.0f}"


def on_control(chain: list[dict], control: dict, frame: dict) -> bool:
    if control["name"]:
        return hit_is(chain, control["name"])
    wanted = {**control, "x": frame["x"] + control["x"], "y": frame["y"] + control["y"]}
    return any(all(abs(link.get(key, math.inf) - wanted[key]) <= 1 for key in ("x", "y", "width", "height"))
               for link in chain[:3])


def across_chrome(record: Record, scratch: Scratch, what: str, reach: tuple[float, float],
                  targets: Callable[[App, Host | None, dict, float], list],
                  step: Callable[[App, Host | None, str, dict, float], None]) -> None:
    host = Host(scratch)
    record.secrets.append(host.token)
    host.seed()
    try:
        for tag, size, seeded in CHROME:
            if not seeded:
                host.stop()
            with AtWindow(record, scratch, f"{what}, {tag}", host=host if seeded else None, seeded=seeded,
                          model=StandIn if seeded else None, folder=tag.replace(" ", "-")) as at:
                assert at.app
                frame = sized(at.app, size)
                if seeded:
                    open_agent(at.app, host, LEAD)
                band = HEAD if seeded else TOPBAR
                points = targets(at.app, host if seeded else None, frame, band)
                record.observe(f"{tag}: the points the window is placed to keep clear", points)
                step(at.app, host if seeded else None, tag, placed(at.app, points, reach), band)
    finally:
        host.stop()


def lights_at(record: Record, app: App, host: Host | None, tag: str, frame: dict, band: float) -> None:
    boxes, unmeasured = held_still("the top band holds still", lambda: band_boxes(app, band))
    lights = frame["lights"]
    record.check(f"{tag}: the window has its three lights", sorted(light["kind"] for light in lights) == sorted(LIGHTS),
                 lights, stop=True)
    rects = [{**screen_rect(frame, box), "role": box["role"], "name": box["name"]} for box in boxes]
    native = native_band(app, frame, band)
    record.observe(f"{tag}: the lights and the top band",
                   {"lights": lights, "band": rects, "native": native, "unmeasured": unmeasured})
    crossed = light_overlaps(lights, rects + native)
    record.check(f"{tag}: no light overlaps a control, heading or text box in the top band", not crossed,
                 crossed or None)
    controls = band_controls(frame, boxes, native)
    clicked: list[dict] = []
    for control in controls:
        label = control_label(control)
        now = window_frame(app)
        x, y = cleared(app, now["x"] + center(control)[0], now["y"] + center(control)[1], f"{tag}: clicking {label}")
        before = window_frame(app)
        hit = hit_until(x, y, lambda found: found.get("pid") == app.pid and on_control(found["chain"], control, before)
                        and not on_light(found["chain"]))
        shown = held_still("the page holds still before the click", lambda: page_state(app, control))
        real_click(app, x, y, f"{tag}: clicking {label}")
        clicked.append(control)
        changed = wait_quietly(lambda: page_changes(shown, page_state(app, control)), 3) or []
        record.check(f"{tag}: a real click on {label} opens, selects or focuses something", bool(changed),
                     None if changed else {"view": shown["view"], "focus": shown["focus"]})
        after = held_still("the window holds still after the click", lambda: window_frame(app))
        landed = hit.get("pid") == app.pid and on_control(hit["chain"], control, before)
        record.check(f"{tag}: a real click on {label} lands on it, not on a light, and leaves the window where it was",
                     landed and not on_light(hit["chain"]) and not moved(before, after),
                     None if landed and not on_light(hit["chain"]) and not moved(before, after)
                     else {"at": [x, y], "hit": hit, "before": before, "after": after})
        if has_keys(app):
            real_key(app, "escape")
        settle_view(app, host)
    now = window_frame(app)
    again, _ = held_still("the top band holds still", lambda: band_boxes(app, band))
    unclicked = [control_label(control) for control in band_controls(now, again, native_band(app, now, band))
                 if not any(contains(done, *center(control)) for done in clicked)]
    record.check(f"{tag}: every control in the top band took a click", not unclicked, unclicked or None)


def scenario_lights(record: Record, scratch: Scratch) -> None:
    across_chrome(record, scratch, "clicking beside the window's lights", (0, 0),
                  lambda app, host, frame, band: [(control_label(control), *center(control)) for control in band_controls(
                      frame, held_still("the top band holds still", lambda: band_boxes(app, band))[0],
                      native_band(app, frame, band))],
                  lambda app, host, tag, frame, band: lights_at(record, app, host, tag, frame, band))


DRAG = (60, 40)
EDGE = 8
STEP = 24
STRIP_ROLES = BAND_ROLES + ("navigation", "img", "list")
AX_SOLID = frozenset({"AXButton", "AXStaticText", "AXImage", "AXHeading", "AXTextField", "AXTextArea", "AXLink",
                      "AXRadioButton", "AXCheckBox", "AXPopUpButton", "AXMenuButton", "AXComboBox"})


def strips(seeded: bool, width: float, split: float) -> dict[str, tuple[float, float]]:
    if not seeded:
        return {"first run's top row": (0, width)}
    return {"sidebar head": (0, split), "conversation header": (split, width)}


def blocked_columns(boxes: list[dict], lights: list[dict], frame: dict, band: float) -> list[tuple[float, float]]:
    return ([(box["left"], box["right"]) for box in boxes
             if box["role"] in BAND_ROLES or box["bottom"] - box["top"] <= band + 1]
            + [(light["x"] - frame["x"], light["x"] - frame["x"] + light["width"]) for light in lights])


def empty_points(span: tuple[float, float], y: float, blocked: list[tuple[float, float]],
                 margin: float = EDGE, step: float = STEP) -> list[tuple[float, float]]:
    points = []
    x = span[0] + margin
    while x <= span[1] - margin:
        if not any(left - margin <= x <= right + margin for left, right in blocked):
            points.append((x, y))
        x += step
    return points


def spread(points: list, most: int = 3) -> list:
    if len(points) <= most:
        return points
    return [points[round(index * (len(points) - 1) / (most - 1))] for index in range(most)]


def bare(hit: dict, pid: int | None) -> bool:
    chain = hit.get("chain") or []
    return (hit.get("pid") == pid and bool(chain) and not on_light(chain)
            and not any(link.get("role") in AX_SOLID for link in chain[:2]) and not str(chain[0].get("name", "")).strip())


class Unsettled(Failed):
    def __init__(self, what: str, detail: dict) -> None:
        super().__init__(what)
        self.detail = detail


SETTLE_READINGS = 8


def empty_in(app: App, frame: dict, points: list[tuple[float, float]]) -> tuple[list[tuple[float, float]], list[dict]]:
    def verdicts() -> list[dict]:
        seen = helper("screen")
        found = []
        for point in points:
            x, y = frame["x"] + point[0], frame["y"] + point[1]
            why = in_the_way(seen, x, y, app.pid, frame)
            kind = why
            if why is None:
                hit = helper("hit", f"{x:.1f}", f"{y:.1f}")
                top = (hit.get("chain") or [{}])[0]
                kind = None if bare(hit, app.pid) else f"{top.get('role')} of process {hit.get('pid')}"
                why = kind and (f"Accessibility finds {top.get('role') or 'nothing'} {str(top.get('name', ''))[:40]!r} "
                                f"of process {hit.get('pid')}")
            found.append({"at": list(point), "why": why, "kind": kind})
        return found

    readings = [verdicts()]
    for _ in range(SETTLE_READINGS - 1):
        time.sleep(0.1)
        readings.append(verdicts())
        before, after = readings[-2:]
        if [v["kind"] for v in before] == [v["kind"] for v in after]:
            return ([tuple(v["at"]) for v in after if v["why"] is None],
                    [{"at": v["at"], "why": v["why"]} for v in after if v["why"]])
    before, after = ([{"at": v["at"], "why": v["why"]} for v in one] for one in readings[-2:])
    raise Unsettled(f"what lies at the candidate points did not hold still in {SETTLE_READINGS} readings",
                    {"before": before, "after": after,
                     "differ": [b["at"] for a, b in zip(readings[-2], readings[-1]) if a["kind"] != b["kind"]]})


def followed(before: dict, after: dict, delta: tuple[float, float] = DRAG) -> bool:
    return (abs(after["x"] - before["x"] - delta[0]) <= 3 and abs(after["y"] - before["y"] - delta[1]) <= 3
            and abs(after["width"] - before["width"]) <= 1 and abs(after["height"] - before["height"]) <= 1)


def restore_frame(app: App, frame: dict) -> None:
    now = window_frame(app)
    if abs(now["width"] - frame["width"]) > 1 or abs(now["height"] - frame["height"]) > 1:
        helper("size", str(app.pid), f"{frame['width']:.0f}", f"{frame['height']:.0f}")
    if moved(frame, window_frame(app)):
        helper("place", str(app.pid), f"{frame['x']:.0f}", f"{frame['y']:.0f}")
    wait_until("the window is back where it was", lambda: not moved(frame, window_frame(app)), 5)


def drag_from(app: App, inside: tuple[float, float], what: str) -> dict:
    frame = window_frame(app)
    start = cleared(app, frame["x"] + inside[0], frame["y"] + inside[1], what)
    before = held_still("the window holds still", lambda: window_frame(app))
    posted = real_drag(app, start, (start[0] + DRAG[0], start[1] + DRAG[1]), what)
    after = held_still("the window holds still after the drag", lambda: window_frame(app))
    restore_frame(app, before)
    return {"at": list(start), "before": before, "after": after, "moved": posted.get("moved"), "short": posted.get("short")}


def strip_spans(app: App, host: Host | None, frame: dict, band: float) -> tuple[dict, list, list[dict], list[str]]:
    assert app.client
    client = app.client

    def read() -> tuple[list[dict], list[str], float]:
        boxes, unmeasured = band_boxes(app, band, STRIP_ROLES)
        return boxes, unmeasured, client.page("main", do="box", role="navigation", name="Agent conversations")["right"] if host else 0

    boxes, unmeasured, split = held_still("the top band and the sidebar hold still", read)
    return (strips(host is not None, frame["width"], split), blocked_columns(boxes, frame["lights"], frame, band),
            boxes, unmeasured)


def dragstrips_at(record: Record, app: App, host: Host | None, tag: str, frame: dict, band: float) -> None:
    spans, blocked, boxes, unmeasured = strip_spans(app, host, frame, band)
    for name, span in spans.items():
        found, rejected = empty_in(app, frame, empty_points(span, band / 2, blocked))
        record.check(f"{tag}: the {name} has an empty point to drag from", found,
                     None if found else {"span": span, "blocked": blocked, "rejected": rejected, "unmeasured": unmeasured})
        for x, y in spread(found):
            dragged = drag_from(app, (x, y), f"{tag}: dragging the {name}")
            whole = followed(dragged["before"], dragged["after"]) and dragged["short"] is None
            record.check(f"{tag}: a real drag from an empty point in the {name} moves the window by the drag",
                         whole, None if whole else dragged)
    button = next((box for box in boxes if box["role"] == "button"), None)
    heading = next((box for box in boxes if (box["role"], box["name"]) == ("heading", LEAD)), None) if host else None
    if host:
        record.check(f"{tag}: the band has a button to start a drag on", button is not None)
        record.check(f"{tag}: {LEAD}'s name is in the band to start a drag on", heading is not None)
    starts = ([(f"the {button['name']} button", button)] if button else []) + ([(f"{LEAD}'s name", heading)] if heading else [])
    record.observe(f"{tag}: drags that start on the page", [label for label, _ in starts])
    for label, box in starts:
        dragged = drag_from(app, ((box["left"] + box["right"]) / 2, (box["top"] + box["bottom"]) / 2),
                            f"{tag}: dragging from {label}")
        still = not moved(dragged["before"], dragged["after"]) and dragged["moved"] is False
        record.check(f"{tag}: a real drag that starts on {label} leaves the window where it was, "
                     "its whole path delivered", still, None if still else dragged)
        settle_view(app, host)


def strip_points(app: App, host: Host | None, frame: dict, band: float) -> list[tuple[str, float, float]]:
    spans, blocked, boxes, _ = strip_spans(app, host, frame, band)
    return ([(f"the {name} at {x:.0f}", x, y) for name, span in spans.items()
             for x, y in empty_points(span, band / 2, blocked)]
            + [(box["name"], (box["left"] + box["right"]) / 2, (box["top"] + box["bottom"]) / 2)
               for box in boxes if box["role"] in ("button", "heading")])


def scenario_dragstrips(record: Record, scratch: Scratch) -> None:
    across_chrome(record, scratch, "dragging the window by its strips", DRAG, strip_points,
                  lambda app, host, tag, frame, band: dragstrips_at(record, app, host, tag, frame, band))


DOUBLE_CLICK = {"Maximize": "zoom", "Minimize": "minimize", "None": "none"}
LEGACY = {"1": "minimize", "true": "minimize", "yes": "minimize", "0": "zoom", "false": "zoom", "no": "zoom"}


def double_click_expectation(action: str | None, legacy: str | None) -> str | None:
    if action is not None:
        return DOUBLE_CLICK.get(action)
    return "zoom" if legacy is None else LEGACY.get(legacy.lower())


def global_default(name: str) -> str | None:
    read = run(["defaults", "read", "-g", name])
    return read.stdout.strip() if read.returncode == 0 else None


def double_click_at(record: Record, app: App, point: tuple[float, float], expected: str) -> None:
    now = window_frame(app)
    x, y = cleared(app, now["x"] + point[0], now["y"] + point[1], "double-clicking the window's head")
    start = window_frame(app)
    real_click(app, x, y, "double-clicking the window's head", count=2)
    if expected == "minimize":
        gone = wait_quietly(lambda: window_frame(app)["minimized"] or None, 3)
        record.check("a double-click on an empty point of the head minimizes the window", gone is not None,
                     None if gone else window_frame(app))
        if gone:
            helper("unminimize", str(app.pid))
            wait_until("the window comes back", lambda: not window_frame(app)["minimized"], 5)
        return
    if expected == "none":
        still = holds_for("the window stays as it was", lambda: not moved(start, window_frame(app)), 1.5)
        record.check("a double-click on an empty point of the head leaves the window as it was", still,
                     None if still else {"before": start, "after": window_frame(app)})
        return
    zoomed = wait_quietly(lambda: now if moved(start, now := window_frame(app)) and not now["minimized"] else None, 3)
    record.check("a double-click on an empty point of the head zooms the window", zoomed is not None,
                 None if zoomed else {"before": start, "after": window_frame(app)}, stop=True)
    zoomed = held_still("the zoomed window holds still", lambda: window_frame(app))
    again = (zoomed["x"] + point[0], zoomed["y"] + point[1])
    real_click(app, *again, "double-clicking the zoomed window's head", count=2)
    back = wait_quietly(lambda: True if not moved(start, window_frame(app)) else None, 3)
    record.check("a second double-click at the same point of the head puts the window back", back is not None,
                 None if back else {"before": start, "zoomed": zoomed, "at": list(again), "after": window_frame(app)})


def scenario_doubleclick(record: Record, scratch: Scratch) -> None:
    action, legacy = global_default("AppleActionOnDoubleClick"), global_default("AppleMiniaturizeOnDoubleClick")
    expected = double_click_expectation(action, legacy)
    setting = {"AppleActionOnDoubleClick": action, "AppleMiniaturizeOnDoubleClick": legacy}
    record.observe("what a double-click on a title bar does on this Mac", {**setting, "expected": expected})
    record.check("the double-click setting is one the probe knows how to check", expected is not None,
                 None if expected else setting, stop=True)
    assert expected
    with AtWindow(record, scratch, "double-clicking the window's head", model=StandIn) as at:
        assert at.app and at.host
        app = at.app
        frame = sized(app, DEFAULT)
        open_agent(app, at.host, LEAD)
        spans, blocked, _, unmeasured = strip_spans(app, at.host, frame, HEAD)
        frame = placed(app, [(f"the sidebar head at {x:.0f}", x, y)
                             for x, y in empty_points(spans["sidebar head"], HEAD / 2, blocked)])
        found, rejected = empty_in(app, frame, empty_points(spans["sidebar head"], HEAD / 2, blocked))
        record.check("the sidebar head has an empty point to double-click", found, None if found else
                     {"span": spans["sidebar head"], "blocked": blocked, "rejected": rejected, "unmeasured": unmeasured},
                     stop=True)
        try:
            double_click_at(record, app, found[0], expected)
        finally:
            restore_frame(app, frame)


MAP_SHARE = 0.30
SUMMARY = ("Task map", "Hand-off")
SETTLED = "Hand-off done, "
OLD_COPY = ("Show map", "Hide map", "Hand-off complete")
COLLAB = "Collaboration"
COLLEAGUES = ("Researcher", "Critic")
HELD_FOR = 240


class Held(StandIn):

    MAP = "PROBE-MAP"
    BRIEF = "Pull the full terms of both lease offers and check the mileage."
    DONE = "Done: offer A is cheaper."
    ASKED = "Asked them."

    def __init__(self, scratch: Scratch) -> None:
        super().__init__(scratch)
        self.release = threading.Event()
        scratch.track(self.release.set)

    def answer(self, messages: list[dict]) -> list[dict]:
        system = " ".join(str(m.get("content")) for m in messages if m.get("role") == "system")
        asked = next((m for m in reversed(messages) if m.get("role") == "user"), {})
        usage = {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}

        def say(text: str) -> list[dict]:
            return [{"choices": [{"index": 0, "delta": {"content": text}}]},
                    {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}], "usage": usage}]

        if f"You are {LEAD}" in system:
            if self.MAP in str(asked.get("content") or "") and not any(m.get("role") == "tool" for m in messages):
                call = {"index": 0, "id": "call_map", "type": "function", "function": {
                    "name": "send_message",
                    "arguments": json.dumps({"to": list(COLLEAGUES), "text": self.BRIEF, "intent": "work"})}}
                return [{"choices": [{"index": 0, "delta": {"tool_calls": [call]}}]},
                        {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}], "usage": usage}]
            return say(self.ASKED)
        self.release.wait(HELD_FOR)
        return say(self.DONE)


def map_share(tabs: dict, shown: dict, log: dict) -> float:
    return (shown["bottom"] - shown["top"]) / (log["viewport"]["height"] - tabs["bottom"])


def map_box(app: App, log: dict) -> dict | None:
    frame = window_frame(app)
    found = helper("find", str(app.pid), "AXGroup", "Task map")
    if len(found) != 1:
        return None
    return {"top": max(found[0]["y"] - frame["y"], 0),
            "bottom": min(found[0]["y"] + found[0]["height"] - frame["y"], log["viewport"]["height"])}


def pinned_map(app: App) -> tuple[dict, dict, dict | None]:
    tabs, log = pane_body(app)
    return tabs, log, map_box(app, log)


def map_form(lead: dict, branches: list[dict]) -> str | None:
    if not branches or any(abs(branch["left"] - branches[0]["left"]) > 1 for branch in branches):
        return None
    if all(branch["left"] >= lead["right"] - 1 for branch in branches) and branches[0]["top"] < lead["bottom"]:
        return "graph"
    if all(branch["top"] >= lead["bottom"] - 1 for branch in branches) and branches[0]["left"] < lead["right"]:
        return "list"
    return None


def scroll_lines(box: dict, top: float, bottom: float) -> int:
    if box["top"] < top - 0.5:
        return 2
    if box["bottom"] > bottom + 0.5:
        return -2
    return 0


def summary_name(app: App) -> str | None:
    assert app.client
    return next((name for name in app.client.page("main", do="find", role="button")["names"]
                 if name.startswith(SUMMARY)), None)


def shown_box(app: App, role: str, name: str) -> dict | None:
    assert app.client
    return app.client.page("main", do="box", role=role, name=name) if count(app, role, name) == 1 else None


def pane_body(app: App) -> tuple[dict, dict]:
    assert app.client
    return (app.client.page("main", do="box", role="button", name="Conversation"),
            app.client.page("main", do="box", role="log", name=f"Conversation with {LEAD}"))


def pane_points(tabs: dict, log: dict) -> list[tuple[str, float, float]]:
    middle = (log["left"] + log["right"]) / 2
    return [("the Conversation tab", (tabs["left"] + tabs["right"]) / 2, (tabs["top"] + tabs["bottom"]) / 2),
            ("the top of the pane body", middle, tabs["bottom"] + EDGE),
            ("the middle of the log", middle, (log["top"] + log["bottom"]) / 2),
            ("the bottom of the log", middle, log["bottom"] - EDGE)]


def settled_points(app: App) -> list[tuple[str, float, float]]:
    shown = [("the hand-off summary", shown_box(app, "button", summary_name(app) or ""))]
    shown += [(f"{name}'s node", shown_box(app, "button", name)) for name in (LEAD, *COLLEAGUES)]
    return [(label, (box["left"] + box["right"]) / 2, (box["top"] + box["bottom"]) / 2) for label, box in shown if box]


def placed_for_pane(app: App, size: tuple[int, int]) -> dict:
    sized(app, size)
    return placed(app, pane_points(*held_still("the pane holds still", lambda: pane_body(app))))


GRAPH_FROM = 740


def column_widths(app: App) -> dict[str, float]:
    assert app.client
    sidebar = app.client.page("main", do="box", role="navigation", name="Agent conversations")
    _, log = pane_body(app)
    edge = sidebar["viewport"]["width"]
    return {"outer": edge - sidebar["right"], "content": log["width"] + 2 * (edge - log["right"])}


def reply_box(app: App, log: dict) -> dict | None:
    frame = window_frame(app)
    boxes = [{"left": one["x"] - frame["x"], "right": one["x"] + one["width"] - frame["x"],
              "top": one["y"] - frame["y"], "bottom": one["y"] + one["height"] - frame["y"]}
             for one in helper("find", str(app.pid), "AXStaticText", Held.ASKED)]
    inside = [box for box in boxes if log["left"] <= (box["left"] + box["right"]) / 2 <= log["right"]]
    return max(inside, key=lambda box: box["top"], default=None)


def scroll_to_reply(app: App, shown: dict, tries: int = 30) -> dict | None:
    for _ in range(tries):
        _, log = pane_body(app)
        box = reply_box(app, log)
        if whole_below(box, shown, log):
            return box
        lines = scroll_lines(box, max(shown["bottom"], log["top"]), log["bottom"]) if box else -2
        if lines == 0:
            return box
        x, y = center(screen_rect(window_frame(app), log))
        real_scroll(app, x, y, lines, "scrolling the log to its last message")
    return None


def whole_below(box: dict | None, shown: dict, log: dict) -> bool:
    return (box is not None and box["top"] >= max(shown["bottom"], log["top"]) - 0.5
            and box["bottom"] <= log["bottom"] + 0.5)


def form_at_width(record: Record, app: App, width: float, height: int) -> None:
    window = held_still("the window holds still", lambda: window_frame(app))
    placed_for_pane(app, (round(window["width"] + width - column_widths(app)["content"]), height))
    open_map(app)
    widths = held_still("the column holds still", lambda: column_widths(app))
    shape = held_still("the open map holds still", lambda: map_shape(app))
    wanted = "graph" if width >= GRAPH_FROM else "list"
    holds = abs(widths["content"] - width) < 0.5 and shape["form"] == wanted
    record.check(f"with the column's content box {width:.0f} points wide the map is the {wanted}",
                 holds, widths if holds else {**widths, **shape})


def into_view(app: App, read: Callable[[], dict | None], what: str, tries: int = 30) -> dict | None:
    for _ in range(tries):
        if read() is None:
            return None
        box = held_still(f"{what} holds still", read)
        _, log = pane_body(app)
        lines = scroll_lines(box, log["top"], log["bottom"])
        if lines == 0:
            return box
        x, y = center(screen_rect(window_frame(app), log))
        real_scroll(app, x, y, lines, what)
    return None


def tab_to(app: App, wanted: Callable[[dict], bool], chord: str = "tab", most: int = 80) -> dict | None:
    for _ in range(most):
        now = focus_in(app)
        if wanted(now):
            return now
        real_key(app, chord)
        wait_quietly(lambda: focus_in(app) != now or None, 1)
    now = focus_in(app)
    return now if wanted(now) else None


def node_counts(app: App) -> list[int]:
    return [count(app, "button", name) for name in (LEAD, *COLLEAGUES)]


def unfolded(app: App) -> bool:
    return node_counts(app) == [1] * (1 + len(COLLEAGUES))


def on_strip(focus: dict) -> bool:
    return focus.get("role") == "button" and str(focus.get("name", "")).startswith(SETTLED)


def collab_shown(app: App) -> bool:
    return count(app, "heading", COLLAB) == 1


def close_collab(app: App) -> None:
    if collab_shown(app):
        press_in_page(app, "button", f"Close {COLLAB}")
        wait_until("the Collaboration pane closes", lambda: not collab_shown(app) or None, 5)


def opens_collab(record: Record, app: App, how: str, act: Callable[[], None]) -> None:
    act()
    focus = wait_quietly(lambda: now if collab_shown(app) and (now := focus_in(app)).get("role") == "heading"
                         and now.get("name") == COLLAB else None, 5)
    record.check(f"{how} opens the Collaboration pane and puts the focus in it", focus is not None,
                 None if focus else {"shown": collab_shown(app), "focus": focus_in(app)})


def open_map(app: App) -> None:
    name = wait_until("the hand-off line shows", lambda: summary_name(app), 10)
    if not unfolded(app):
        press_in_page(app, "button", name)
        wait_until("the map unfolds", lambda: unfolded(app) or None, 5)


def toggles(record: Record, app: App, how: str, act: Callable[[], None], keeps_focus: bool) -> None:
    before = summary_name(app) or ""
    folding = unfolded(app)
    act()
    shown = wait_quietly(lambda: node_counts(app) == [0 if folding else 1] * (1 + len(COLLEAGUES)) or None, 5)
    after = summary_name(app) or ""
    focus = focus_in(app)
    kept = not keeps_focus or on_strip(focus)
    stayed = not collab_shown(app)
    passed = shown is not None and after.startswith(SETTLED) and kept and stayed
    record.check(f"{how} {'folds' if folding else 'unfolds'} the settled map in place, "
                 f"{'hiding' if folding else 'showing'} every node" + (" and keeps focus on the line" if keeps_focus else ""),
                 passed, None if passed else {"before": before, "after": after, "nodes": node_counts(app),
                                              "focus": focus, "collaboration": stayed is False})


def map_shape(app: App) -> dict:
    lead = shown_box(app, "button", LEAD)
    branches = [box for box in (shown_box(app, "button", name) for name in COLLEAGUES) if box]
    return {"form": map_form(lead, branches) if lead else None, "lead": lead, "branches": branches}


def scenario_taskmap(record: Record, scratch: Scratch) -> None:
    with AtWindow(record, scratch, "reading the task map", model=Held) as at:
        assert at.app and at.app.client and at.host and isinstance(at.stand_in, Held)
        app, host, held, client = at.app, at.host, at.stand_in, at.app.client
        open_agent(app, host, LEAD)
        placed_for_pane(app, DEFAULT)
        host.send(LEAD, f"{Held.MAP}: compare the two lease offers")
        wait_until("the task map is in flight", lambda: (summary_name(app) or "").startswith("Task map"), 30)
        name = summary_name(app) or ""
        if name.endswith("Show map"):
            press_in_page(app, "button", name)
            wait_until("the map in flight opens", lambda: (summary_name(app) or "").endswith("Hide map"), 5)
        tabs, log, shown = held_still("the pinned map holds still", lambda: pinned_map(app))
        record.check("Accessibility finds the one map in flight", shown is not None, stop=True)
        assert shown
        share = map_share(tabs, shown, log)
        record.observe("the share of the pane body the map in flight takes", round(share, 3))
        record.check(f"at {DEFAULT[0]} by {DEFAULT[1]} the map in flight takes at most {MAP_SHARE:.0%} of the pane body, "
                     "from the tab row's bottom to the viewport's bottom, composer included",
                     share <= MAP_SHARE, None if share <= MAP_SHARE else {"tabs": tabs, "map": shown, "log": log})
        record.check("the map in flight ends above the log", log["top"] >= shown["bottom"] - 0.5,
                     None if log["top"] >= shown["bottom"] - 0.5 else {"map": shown, "log": log})
        wait_until("the lead's reply is in the conversation", lambda: host.said(LEAD, Held.ASKED), 30)
        reply = scroll_to_reply(app, shown)
        record.check("with the map pinned, real scrolling shows the log's last message whole, below the map",
                     whole_below(reply, shown, log), None if whole_below(reply, shown, log) else
                     {"message": reply, "map": shown, "log": log})
        held.release.set()
        wait_until("the hand-off settles", lambda: (summary_name(app) or "").startswith(SETTLED), 60)
        name = summary_name(app) or ""
        quiet = (name.startswith(f"{SETTLED}{len(COLLEAGUES)} of {len(COLLEAGUES)} answered: ")
                 and not any(word in name for word in OLD_COPY))
        record.check("settled, the hand-off is one quiet line named for its state and count, with no Show map or Hide map",
                     quiet, name)
        placed(app, [*app.placement[1], *held_still("the settled line holds still", lambda: settled_points(app))])
        record.observe(f"at {DEFAULT[0]} by {DEFAULT[1]} the column is this many points wide", column_widths(app))
        close_collab(app)
        box = into_view(app, lambda: shown_box(app, "button", summary_name(app) or ""), "scrolling to the line")
        record.check("the hand-off line can be scrolled into view", box is not None, stop=True)
        assert box
        opens_collab(record, app, f"at {DEFAULT[0]} by {DEFAULT[1]} a real click on the line",
                     lambda: real_click(app, *center(screen_rect(window_frame(app), box)), "clicking the line"))
        close_collab(app)
        record.check("Tab reaches the hand-off line", tab_to(app, on_strip) is not None, focus_in(app), stop=True)
        opens_collab(record, app, f"at {DEFAULT[0]} by {DEFAULT[1]} Return on the line", lambda: real_key(app, "return"))
        close_collab(app)
        form_at_width(record, app, GRAPH_FROM, DEFAULT[1])
        placed(app, [*app.placement[1], *held_still("the settled map holds still", lambda: settled_points(app))])
        for _ in range(2):
            box = into_view(app, lambda: shown_box(app, "button", summary_name(app) or ""), "scrolling to the line")
            record.check("where the pane cannot open, the hand-off line can be scrolled into view", box is not None,
                         stop=True)
            assert box
            toggles(record, app, "where the pane cannot open, a real click on the line",
                    lambda: real_click(app, *center(screen_rect(window_frame(app), box)), "clicking the line"), False)
        record.check("Tab reaches the hand-off line", tab_to(app, on_strip) is not None, focus_in(app), stop=True)
        for _ in range(2):
            toggles(record, app, "where the pane cannot open, Return on the line", lambda: real_key(app, "return"), True)
        open_map(app)
        for name in (LEAD, *COLLEAGUES):
            box = into_view(app, lambda: shown_box(app, "button", name), f"scrolling to {name}")
            record.check(f"in the graph scrolling brings {name}'s node into view", box is not None,
                         None if box else {"shown": count(app, "button", name)})
        if not on_strip(focus_in(app)):
            tab_to(app, on_strip)
        seen: list[str] = []

        def reached(focus: dict) -> bool:
            seen.append(str(focus.get("name")))
            return all(name in seen for name in (LEAD, *COLLEAGUES))

        record.check(f"Tab from the line reaches {LEAD}, {COLLEAGUES[0]} and {COLLEAGUES[1]} by name",
                     tab_to(app, reached, most=12) is not None, {"focus order": seen})
        back = tab_to(app, lambda focus: (focus.get("role"), focus.get("name")) == ("button", COLLEAGUES[0]),
                      "shift+tab", 8)
        record.check(f"Shift Tab comes back to {COLLEAGUES[0]}", back is not None, focus_in(app), stop=True)
        real_key(app, "return")
        wanted = host.agent_id(COLLEAGUES[0])
        opened = wait_quietly(lambda: client.page("main", do="view")["selected"] == wanted or None, 5)
        record.check(f"Return on {COLLEAGUES[0]} opens {COLLEAGUES[0]}'s conversation", opened is not None,
                     None if opened else client.page("main", do="view"))
        open_agent(app, host, LEAD)
        form_at_width(record, app, GRAPH_FROM - 1, DEFAULT[1])
        placed_for_pane(app, COMPACT)
        open_map(app)
        shape = held_still("the open map holds still", lambda: map_shape(app))
        widths = column_widths(app)
        record.observe(f"at {COMPACT[0]} by {COMPACT[1]} the column is this many points wide", widths)
        listed = shape["form"] == "list" and widths["content"] < GRAPH_FROM
        record.check(f"at {COMPACT[0]} by {COMPACT[1]} the map is the stacked list, the colleagues below the brief, "
                     f"in a column whose content box is under {GRAPH_FROM} points wide", listed,
                     widths if listed else {**widths, **shape})
        for name in (LEAD, *COLLEAGUES):
            box = into_view(app, lambda: shown_box(app, "button", name), f"scrolling to {name}")
            record.check(f"at {COMPACT[0]} by {COMPACT[1]} scrolling brings {name}'s row into view", box is not None,
                         None if box else {"shown": count(app, "button", name)})
        box = into_view(app, lambda: shown_box(app, "button", summary_name(app) or ""), "scrolling to the line")
        record.check("in the list the hand-off line can be scrolled into view", box is not None, stop=True)
        if not on_strip(focus_in(app)):
            tab_to(app, on_strip)
        seen.clear()
        record.check(f"in the list Tab from the line reaches {LEAD}, {COLLEAGUES[0]} and {COLLEAGUES[1]} by name",
                     tab_to(app, reached, most=12) is not None, {"focus order": seen})


SCENARIOS: dict[str, Callable[[Record, Scratch], None]] = {
    "launch": scenario_launch,
    "permission": scenario_permission,
    "notification": scenario_notification,
    "panel": scenario_panel,
    "panelstable": scenario_panelstable,
    "allow": scenario_allow,
    "button": scenario_button,
    "busy": scenario_busy,
    "deny": scenario_deny,
    "click": scenario_click,
    "away": scenario_away,
    "capture": scenario_capture,
    "longaway": scenario_longaway,
    "question": scenario_question,
    "hidden": scenario_hidden,
    "switched": scenario_switched,
    "fold": scenario_fold,
    "testclick": scenario_testclick,
    "push": scenario_push,
    "hiddenpush": scenario_hiddenpush,
    "refused": scenario_refused,
    "draft": scenario_draft,
    "escape": scenario_escape,
    "newagent": scenario_newagent,
    "menuanswer": scenario_menuanswer,
    "settingstabs": scenario_settingstabs,
    "agentkeys": scenario_agentkeys,
    "scrollbars": scenario_scrollbars,
    "nokey": scenario_nokey,
    "trayquestion": scenario_trayquestion,
    "lights": scenario_lights,
    "dragstrips": scenario_dragstrips,
    "doubleclick": scenario_doubleclick,
    "taskmap": scenario_taskmap,
}

SUMMARIES: dict[str, str] = {
    "launch": "A background launch stays in the background; a normal launch comes to the front.",
    "permission": "A bundle macOS has never seen: not asked, then asked when a delivery waits.",
    "notification": "Whatever this Mac allows the test bundle, a delivery and the test button do what the pane says.",
    "panel": "The menu bar panel opens, lists the group, and closing it hands the keyboard back.",
    "panelstable": "A channel-close followed immediately by a channel-reopen leaves the panel visible and focused for three seconds.",
    "allow": "Screen: Allow on the question, and the waiting delivery is shown as a banner.",
    "button": "Screen: once macOS allows the bundle, the Settings test button raises a banner.",
    "busy": "Screen: a delivery handed over while the window's main thread is busy is drawn, and its click opens the conversation.",
    "deny": "Screen: Don't Allow on the question, and the pane says notifications are off.",
    "click": "Screen: a delivery's banner, clicked, opens the conversation it is about.",
    "away": "Screen: four deliveries waiting when the window connects are one banner, and all four are taken.",
    "capture": "Screen: one image of the test build's panel and one of its window, and nothing else.",
    "longaway": "Screen: Guaca hidden for six minutes; a question and a finished run are each a banner.",
    "question": "Screen: a run that asks the operator a question is a banner at once, and its click opens the conversation.",
    "hidden": "Screen: at the window once, then Guaca hidden; a run that finishes is a banner.",
    "switched": "Screen: at the window once, then another app in front; a run that finishes is a banner.",
    "fold": "Screen: two runs that finish while the operator is away are one banner, and its click opens For you.",
    "testclick": "Screen: a click on the Settings test banner brings Guaca forward.",
    "push": "Every window closed: a question and a finished run each reach the push address once.",
    "hiddenpush": "Screen: at the window once, then Guaca hidden; a run that finishes reaches the push address once.",
    "refused": "Screen: a banner the system refuses is given back, and pushed once although the window is present.",
    "draft": "Screen: a draft typed to one agent in the panel is not on another, and is there when you come back; read through Accessibility.",
    "escape": "Screen: a real click on the icon gives the panel the keyboard; a real Escape closes it and gives the keyboard back.",
    "newagent": "Screen: at 1280 by 820, New agent shows one Create agent button without scrolling, and an Accessibility press on it creates the agent.",
    "menuanswer": "Screen: with a question waiting, real Command K, Tab and Return answer it.",
    "settingstabs": "Screen: the Settings sections are one Tab stop; real arrow keys move along them and the next Tab leaves.",
    "agentkeys": "Screen: real Command number and Control Tab keys open agents in sidebar order, focus lands in the composer or on a waiting question, and neither acts behind New agent.",
    "scrollbars": "Screen: Settings and New agent lay out the same with classic scroll bars as with overlay ones, New agent centered, and the panel draws a whole focus ring only after a key press.",
    "trayquestion": "Screen: with a question waiting the menu bar glyph is amber with a dark outline, its tooltip names who waits and its count reads 1; it clears while the answer is held behind Undo and comes back on Undo.",
    "nokey": "Screen: without a key at 900 by 700, light and dark, with either scroll bars, every Settings section shows without scrolling and the no-key banner sits in the content column.",
    "lights": "Screen: at 1280 by 820, at 900 by 600 and on the first run, no window light overlaps a control or heading in the top band, and a real click on each control there lands on it and leaves the window where it was.",
    "dragstrips": "Screen: at 1280 by 820, at 900 by 600 and on the first run, a real drag from an empty point in each drag strip moves the window by the drag, and one that starts on a button or the agent's name does not.",
    "doubleclick": "Screen: a real double-click on an empty point of the window's head zooms, minimizes or leaves the window as this Mac's title bar setting says, read and never written.",
    "taskmap": "Screen: a hand-off held in flight pins a map that takes at most 30% of the pane body; settled, it is one quiet line that a real click or Return turns into the Collaboration pane at 1280 wide and unfolds in place under 64rem, Tab reaches each node and Return opens Researcher; at 900 by 600 it is the stacked list and every colleague scrolls into view.",
}



def sweep() -> int:
    listed = run([LSREGISTER, "-dump"]).stdout
    copies = set(re.findall(rf"path:\s+(/\S[^\n]*?/target/probe/apps/guaca-probe-[^/\n]+/{re.escape(APP_NAME)}\.app)", listed))
    stale = sorted(path for path in copies if not Path(path).exists())
    for path in stale:
        run([LSREGISTER, "-u", path])
    return len(stale)


def build() -> None:
    steps = [
        (["pnpm", "tauri", "build", "--debug", "--bundles", "app", "--features", "probe",
          "--config", "src-tauri/tauri.probe.conf.json"], ROOT),
        (["cargo", "build", "--no-default-features", "--features", "server,probe-host", "--bin", "guacad"], TAURI),
    ]
    for args, cwd in steps:
        built = subprocess.run(args, cwd=cwd, stdout=sys.stderr, stderr=sys.stderr)
        if built.returncode != 0:
            raise SystemExit(f"build failed: {' '.join(args)}")


def attempt(name: str, index: int, keep: bool) -> tuple[Record, dict]:
    scratch = Scratch()
    record = Record(name, index, [])
    evidence = None
    started = time.monotonic()
    try:
        SCENARIOS[name](record, scratch)
    except Deferred as why:
        record.deferred = True
        record.steps.append({"step": str(why), "deferred": True})
    except (Failed, Refused) as why:
        if not record.steps or record.steps[-1].get("pass", True):
            record.check(str(why), False, why.detail if isinstance(why, Unsettled) else None)
    except Exception as error:
        record.steps.append({"step": f"the probe itself failed: {error!r}", "pass": False})
    finally:
        scratch.stop_all()
        if not record.passed and not record.deferred:
            evidence = scratch.retain_failure(record.secrets)
        if keep:
            record.steps.append({"step": "scratch kept", "observed": str(scratch.root)})
        else:
            scratch.close()
    entry = record.result()
    if not record.passed and not record.deferred:
        entry["evidence"] = str(evidence) if evidence else None
    entry["seconds"] = round(time.monotonic() - started, 1)
    missed = [line[:200] for log in scratch.logs for line in log.missed]
    if missed:
        entry["streamMissed"] = missed
    return record, entry


def summarize(results: list[dict]) -> dict:
    ran = [r for r in results if r["outcome"] != "not run"]
    never_ran = [name for name in dict.fromkeys(r["scenario"] for r in results)
                 if not any(r["scenario"] == name for r in ran)]
    counts = {outcome: sum(r["outcome"] == outcome for r in results) for outcome in ("pass", "fail", "not run")}
    by_scenario: dict[str, list[list]] = {}
    for result in ran:
        by_scenario.setdefault(result["scenario"], []).append(
            [(s["step"], s.get("pass"), s.get("observed")) for s in result["steps"]]
        )
    return {
        "pass": counts["fail"] == 0 and not never_ran,
        "counts": counts,
        "notRun": [{"scenario": r["scenario"], "run": r["run"], "reason": r["steps"][-1]["step"]}
                   for r in results if r["outcome"] == "not run"],
        "neverRan": never_ran,
        "runs": results,
        "identical": {name: all(r == runs[0] for r in runs) for name, runs in by_scenario.items()},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=USAGE, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("scenarios", nargs="*", help="which to run; all of them if none")
    parser.add_argument("--runs", type=int, default=3, help="times in a row to run each (default 3)")
    parser.add_argument("--no-build", action="store_true", help="reuse the last test build")
    parser.add_argument("--keep", action="store_true", help="leave scratch directories for inspection")
    parser.add_argument("--list", action="store_true", help="list the scenarios and exit")
    args = parser.parse_args()

    if args.list:
        for name in SCENARIOS:
            print(f"{name:14} {SUMMARIES.get(name, '')}")
        return 0
    if sys.platform != "darwin":
        print("the probe drives macOS; run it on a Mac", file=sys.stderr)
        return 2
    unknown = [name for name in args.scenarios if name not in SCENARIOS]
    if unknown:
        print(f"no such scenario: {', '.join(unknown)} (see --list)", file=sys.stderr)
        return 2
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    if not args.no_build:
        build()
    if not BUILT_APP.exists() or not GUACAD.exists():
        print("no test build; run without --no-build", file=sys.stderr)
        return 2

    awake = subprocess.Popen(["caffeinate", "-u", "-d", "-i", "-w", str(os.getpid())])
    results = []
    try:
        for name in args.scenarios or list(SCENARIOS):
            for index in range(1, args.runs + 1):
                _, entry = attempt(name, index, args.keep)
                results.append(entry)
                said = {"pass": "pass", "fail": "FAIL", "not run": f"not run, {entry['steps'][-1]['step']}"}
                print(f"{name} run {index}: {said[entry['outcome']]}", file=sys.stderr)
    finally:
        awake.terminate()

    summary = summarize(results)
    summary["forgotten"] = sweep()
    print(json.dumps(summary, indent=2))
    return 0 if summary["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
