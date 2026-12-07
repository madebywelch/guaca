import ast
import json
import math
import re
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

import probe


SECRET = "fake-secret-never-retain"


class Channel:
    def __init__(self, path, answer):
        self.answer = answer
        self.requests = []
        self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.socket.bind(str(path))
        self.socket.listen()
        self.socket.settimeout(0.4)
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def serve(self):
        for _ in range(2):
            try:
                connection = self.socket.accept()[0]
            except OSError:
                return
            with connection:
                with connection.makefile("rb") as stream:
                    request = json.loads(stream.readline())
                self.requests.append(request)
                value = self.answer(request)
                try:
                    connection.sendall(json.dumps({"id": request["id"], "ok": True, "value": value}).encode() + b"\n")
                except BrokenPipeError:
                    pass

    def close(self):
        self.thread.join(timeout=1)
        self.socket.close()


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="probe-unit-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        built = self.root / "built.app"
        (built / "Contents").mkdir(parents=True)
        for name, value in {
            "BUILT_APP": built,
            "APPS": self.root / "apps",
            "FAILURES": self.root / "failures",
            "run": Mock(return_value=subprocess.CompletedProcess([], 0, "", "")),
        }.items():
            patcher = patch.object(probe, name, value, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.scratch = None
        self.client = None

    def answer(self, request):
        if request["op"] == "state":
            return {
                "pid": 42, "identifier": SECRET, "notifications": SECRET,
                "windows": [{"label": "main", "visible": True, "focused": False, "minimized": False,
                             "title": SECRET}, {"label": SECRET, "visible": True}],
                "menubar": {"attached": True, "panel": True, "panelVisible": False,
                            "title": SECRET, "tooltip": SECRET, "glyph": SECRET},
                "payload": SECRET,
            }
        return {"rows": [{"phase": "select.committed", "id": 7, "value": 2, "ms": 12.5,
                           "message": SECRET},
                          {"phase": SECRET, "id": 7, "value": 2, "ms": 12.5},
                          {"phase": "select.committed", "id": SECRET, "value": 2, "ms": 12.5}],
                "ms": 13, "token": SECRET}

    def scenario(self, record, scratch, *, error=True, diagnostic=None):
        self.scratch = scratch
        for path in (scratch.root / "app.log", scratch.root / "host.log", scratch.host / "config.json"):
            path.write_text(SECRET)
        row = {"phase": "toggle.enter", "id": 7, "value": 2, "us": 100, "main": True, "body": SECRET}
        invalid = [{**row, key: value} for key, value in (
            ("phase", SECRET), ("phase", {}), ("id", SECRET), ("id", True), ("id", -1),
            ("id", 2**64), ("value", SECRET), ("value", float("nan")),
            ("us", SECRET), ("us", float("inf")), ("main", SECRET))]
        (scratch.channel / "native.jsonl").write_text(
            "\n".join(json.dumps(value) for value in [row, *invalid]) + "\n" + SECRET + "\n")
        app = probe.App(scratch)
        self.client = app.client = Mock()
        channel = Channel(app.socket, diagnostic or self.answer)
        self.addCleanup(channel.close)
        try:
            if error:
                raise probe.Failed("original failure " + SECRET)
            record.check("a non-stopping failure", False)
        finally:
            app.quit()

    def run_attempt(self, scenario):
        with patch.dict(probe.SCENARIOS, {"unit": scenario}), patch.object(
            probe.App, "alive", lambda app: app.client is not None
        ):
            return probe.attempt("unit", 1, False)

    def evidence(self, entry):
        directory = Path(entry["evidence"])
        self.assertTrue(directory.is_relative_to(self.root / "failures"))
        self.assertFalse(self.scratch.root.exists())
        self.assertFalse(self.scratch.apps.exists())
        self.assertEqual([path.name for path in directory.iterdir()], ["evidence.json"])
        self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
        self.assertEqual(directory.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual((directory / "evidence.json").stat().st_mode & 0o777, 0o600)
        text = (directory / "evidence.json").read_text()
        self.assertNotIn(SECRET, text)
        return json.loads(text)

    def test_exception_in_scenario_finally_retains_evidence_after_cleanup(self):
        record, entry = self.run_attempt(self.scenario)
        self.assertFalse(record.passed)
        self.assertEqual(entry["steps"][-1], {"step": "original failure " + SECRET, "pass": False})
        evidence = self.evidence(entry)
        self.assertEqual(evidence["native"]["rows"], [
            {"phase": "toggle.enter", "id": 7, "value": 2, "us": 100, "main": True}])
        snapshot = evidence["snapshots"][0]
        self.assertEqual(snapshot["page"], {"rows": [
            {"phase": "select.committed", "id": 7, "value": 2, "ms": 12.5}], "ms": 13})
        self.assertEqual(snapshot["state"], {
            "windows": {"main": {"visible": True, "focused": False, "minimized": False}},
            "menubar": {"attached": True, "panel": True, "panelVisible": False}})
        self.client.ask.assert_called_once_with("quit")
        self.client.close.assert_called_once()

    def test_an_unsettled_failure_records_its_readings_redacted(self):
        def scenario(record, scratch):
            self.scratch = scratch
            record.secrets.append(SECRET)
            raise probe.Unsettled("what lies at the candidate points did not hold still in 8 readings",
                                  {"before": [{"at": [80, 28], "why": None}], "after": [{"at": [80, 28], "why": SECRET}]})

        record, entry = self.run_attempt(scenario)
        self.assertFalse(record.passed)
        self.assertEqual(entry["steps"][-1]["step"], "what lies at the candidate points did not hold still in 8 readings")
        self.assertEqual(entry["steps"][-1]["detail"]["before"], [{"at": [80, 28], "why": None}])
        self.assertNotIn(SECRET, json.dumps(entry["steps"][-1]))

    def test_a_host_that_exits_leaves_the_tail_of_its_log_with_its_token_redacted(self):
        def scenario(record, scratch):
            self.scratch = scratch
            host = probe.Host(scratch)
            record.secrets.append(host.token)
            (scratch.root / "host.log").write_text("x" * (probe.HOST_LOG_BYTES * 2) + "\nlistening\n"
                                                   f"error: data directory is locked, token {host.token}\n"
                                                   "opening #token=abc123\n")
            host.proc = Mock(poll=Mock(return_value=1), returncode=1)
            host._healthy()

        record, entry = self.run_attempt(scenario)
        self.assertEqual(entry["steps"][-1], {"step": "the scratch Host exited with status 1", "pass": False})
        exited = self.evidence(entry)["hostExited"]
        self.assertEqual(self.scratch.exits, [1])
        self.assertEqual(exited["statuses"], [1])
        self.assertEqual(exited["log"][-3:], ["listening", "error: data directory is locked, token <redacted>",
                                              "opening #token=<redacted>"])
        self.assertLessEqual(sum(len(line) for line in exited["log"]), probe.HOST_LOG_BYTES)

    def test_a_host_that_exits_partway_through_is_recorded_when_it_is_stopped(self):
        def scenario(record, scratch):
            self.scratch = scratch
            host = probe.Host(scratch)
            host.proc = Mock(poll=Mock(return_value=3), returncode=3)
            scratch.track(host.stop)
            calm = probe.Host(scratch)
            calm.proc = Mock(poll=Mock(side_effect=[None, 0, 0]), returncode=0)
            calm.stop()
            calm.stop()
            record.check("the reply arrives", False)

        record, entry = self.run_attempt(scenario)
        self.assertEqual(self.evidence(entry)["hostExited"]["statuses"], [3])

    def test_a_failure_with_no_host_exit_copies_no_host_log(self):
        self.assertNotIn("hostExited", self.evidence(self.run_attempt(self.scenario)[1]))

    def test_the_first_run_host_has_its_own_root_and_database(self):
        scratch = probe.Scratch()
        self.addCleanup(scratch.close)
        shared, first = probe.Host(scratch), probe.Host(scratch, root=probe.own_root(scratch))
        self.assertEqual(shared.db, scratch.host / "data/guac.db")
        self.assertNotEqual(first.root, scratch.host)
        self.assertEqual(first.db, first.root / "data/guac.db")
        self.assertEqual(first.root.stat().st_mode & 0o777, 0o700)
        self.assertNotEqual(probe.own_root(scratch), first.root)
        with patch.object(probe.subprocess, "Popen") as popen, patch.object(probe, "wait_until"):
            first.start()
        self.assertEqual(popen.call_args.kwargs["env"]["GUACA_ROOT"], str(first.root))

    def test_non_stopping_failure_and_unique_attempt_directories(self):
        def scenario(record, scratch):
            self.scenario(record, scratch, error=False)
        first = self.run_attempt(scenario)[1]
        second = self.run_attempt(scenario)[1]
        self.assertNotEqual(first["evidence"], second["evidence"])
        self.assertEqual(len(self.evidence(second)["snapshots"]), 1)

    def test_missing_or_unreadable_native_trace(self):
        for unreadable in (False, True):
            with self.subTest(unreadable=unreadable):
                def scenario(record, scratch):
                    self.scratch = scratch
                    if unreadable:
                        (scratch.channel / "native.jsonl").mkdir()
                    record.check("failed before launch", False)
                evidence = self.evidence(self.run_attempt(scenario)[1])
                self.assertEqual(evidence["native"], {"readable": False, "rows": []})

    def test_existing_evidence_is_never_overwritten(self):
        with patch.object(probe.uuid, "uuid4", return_value=Mock(hex="same-attempt")):
            first = self.run_attempt(self.scenario)[1]
            path = Path(first["evidence"]) / "evidence.json"
            before = path.read_bytes()
            second = self.run_attempt(self.scenario)[1]
        self.assertIsNone(second["evidence"])
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(self.scratch.root.exists())

    def test_failed_diagnostics_do_not_replace_failure_or_skip_cleanup(self):
        def diagnostic(request):
            return {"rows": SECRET, "ms": SECRET} if request["op"] == "page" else SECRET
        entry = self.run_attempt(lambda record, scratch: self.scenario(
            record, scratch, diagnostic=diagnostic))[1]
        evidence = self.evidence(entry)
        self.assertEqual(entry["steps"][-1]["step"], "original failure " + SECRET)
        self.assertEqual(evidence["snapshots"][0]["page"], {"rows": []})
        self.client.close.assert_called_once()

    def test_capture_exception_still_quits_and_cleans_up(self):
        with patch.object(probe, "diagnostic_snapshot", side_effect=RuntimeError(SECRET)):
            entry = self.run_attempt(self.scenario)[1]
        self.assertEqual(self.evidence(entry)["snapshots"], [])
        self.assertEqual(entry["steps"][-1]["step"], "original failure " + SECRET)
        self.client.ask.assert_called_once_with("quit")
        self.client.close.assert_called_once()

    def test_trace_read_error_keeps_other_evidence(self):
        original = Path.open

        def open_(path, *args, **kwargs):
            if path.name == "native.jsonl" and args == ("rb",):
                raise PermissionError(SECRET)
            return original(path, *args, **kwargs)

        with patch.object(Path, "open", open_):
            entry = self.run_attempt(self.scenario)[1]
        evidence = self.evidence(entry)
        self.assertEqual(evidence["native"], {"readable": False, "rows": []})
        self.assertEqual(len(evidence["snapshots"]), 1)

    def test_evidence_write_error_does_not_skip_cleanup(self):
        original = probe.os.open

        def open_(path, *args, **kwargs):
            if Path(path).name == "evidence.json":
                raise PermissionError(SECRET)
            return original(path, *args, **kwargs)

        with patch.object(probe.os, "open", open_):
            entry = self.run_attempt(self.scenario)[1]
        self.assertIsNone(entry["evidence"])
        self.assertFalse(self.scratch.root.exists())
        self.assertFalse(self.scratch.apps.exists())
        self.assertEqual(entry["steps"][-1]["step"], "original failure " + SECRET)

    def test_native_and_page_rows_are_bounded(self):
        native = {"phase": "toggle.completed", "id": 1, "value": False, "us": 2, "main": True}
        page = {"phase": "notification.remembered", "id": 1, "value": True, "ms": 2}
        self.assertEqual(probe.evidence_rows([native] * 5000, probe.NATIVE_PHASES, "us"), [native] * 4096)
        self.assertEqual(probe.evidence_rows([page] * 600, probe.PAGE_PHASES, "ms"), [page] * 256)

    def test_launch_passes_native_trace_path(self):
        scratch = probe.Scratch()
        self.addCleanup(scratch.close)
        app = probe.App(scratch)
        with patch.object(probe, "Client") as client, patch.object(probe, "wait_until"):
            client.return_value.ask.return_value = {"pid": 42}
            app.launch()
        args = probe.run.call_args.args[0]
        trace = f"GUACA_PROBE_TRACE={scratch.channel}/native.jsonl"
        self.assertIn(trace, args)
        self.assertEqual(args[args.index(trace) - 1], "--env")
        app.client = app.pid = None

    def launch(self, scratch, app, hello):
        with patch.object(probe, "Client") as client, patch.object(probe, "wait_until"):
            client.return_value.ask.return_value = hello
            app.launch()
        args = probe.run.call_args.args[0]
        return next(arg.split("=", 1)[1] for arg in args if arg.startswith("GUACA_PROBE_TRACE="))

    def write_trace(self, path, *phases):
        rows = [{"phase": phase, "id": 0, "value": 0, "us": index, "main": True}
                for index, phase in enumerate(phases)]
        Path(path).write_text("".join(json.dumps(row) + "\n" for row in rows))

    def append_trace(self, path, *phases):
        with open(path, "a") as trace:
            for phase in phases:
                trace.write(json.dumps({"phase": phase, "id": 9, "value": 3, "us": 50, "main": True}) + "\n")

    def retained(self, scratch):
        directory = scratch.retain_failure()
        self.assertIsNotNone(directory)
        return json.loads((directory / "evidence.json").read_text())

    def test_relaunch_in_one_run_writes_a_trace_per_launch(self):
        scratch = probe.Scratch()
        self.addCleanup(scratch.close)
        first, second = probe.App(scratch), probe.App(scratch, folder="second")
        paths = [self.launch(scratch, first, {"pid": 42, "trace": True}),
                 self.launch(scratch, first, {"pid": 43, "trace": True}),
                 self.launch(scratch, second, {"pid": 44, "trace": True})]
        first.client = first.pid = second.client = second.pid = None
        self.assertEqual(paths, [str(scratch.channel / name) for name in
                                 ("native.jsonl", "native-2.jsonl", "native-3.jsonl")])
        self.write_trace(paths[0], "trace.opened", "app.did_hide")
        self.write_trace(paths[1], "trace.opened")
        self.write_trace(paths[2], "trace.opened", "window.open", "window.reveal")
        evidence = self.retained(scratch)
        self.assertEqual(evidence["traces"], [
            {"launch": 1, "health": "healthy", "events": 1},
            {"launch": 2, "health": "healthy", "events": 0},
            {"launch": 3, "health": "healthy", "events": 2}])
        self.assertEqual([row["phase"] for row in evidence["native"]["rows"]], [
            "trace.opened", "app.did_hide", "trace.opened", "trace.opened", "window.open", "window.reveal"])
        self.assertTrue(evidence["native"]["readable"])

    def test_a_writer_that_cannot_open_its_file_reads_as_failed(self):
        scratch = probe.Scratch()
        self.addCleanup(scratch.close)
        app = probe.App(scratch)
        refused = self.launch(scratch, app, {"pid": 42, "trace": False})
        silent = self.launch(scratch, app, {"pid": 43, "trace": True})
        empty = self.launch(scratch, app, {"pid": 44, "trace": True})
        app.client = app.pid = None
        self.write_trace(refused, "trace.opened")
        Path(empty).write_text("")
        evidence = self.retained(scratch)
        self.assertEqual(evidence["traces"], [
            {"launch": 1, "health": "writer failed", "events": 0},
            {"launch": 2, "health": "writer failed", "events": 0},
            {"launch": 3, "health": "writer failed", "events": 0}])
        self.assertNotIn(silent, json.dumps(evidence))

    def test_a_missed_banner_press_is_attributed(self):
        outcomes = {
            (): "no native response arrived",
            ("notification.response",): "a native response arrived and no click was emitted",
            ("notification.response", "notification.default", "notification.clicked"):
                "a click was emitted and the page did not act",
        }
        for after, attribution in outcomes.items():
            with self.subTest(after=after):
                scratch = probe.Scratch()
                self.addCleanup(scratch.close)
                app = probe.App(scratch)
                path = self.launch(scratch, app, {"pid": 42, "trace": True})
                app.client = app.pid = None
                self.write_trace(path, "trace.opened")
                self.append_trace(path, "notification.response", "notification.clicked")
                scratch.press("clicking the first banner")
                self.append_trace(path, "window.reveal")
                missed = scratch.press("clicking the second banner")
                self.append_trace(path, *after)
                missed["missed"] = True
                evidence = self.retained(scratch)
                self.assertEqual(evidence["presses"], [
                    {"press": "clicking the second banner", "attribution": attribution}])

    def test_a_missed_press_without_a_healthy_trace_is_not_attributed(self):
        scratch = probe.Scratch()
        self.addCleanup(scratch.close)
        app = probe.App(scratch)
        self.launch(scratch, app, {"pid": 42, "trace": False})
        app.client = app.pid = None
        scratch.press("clicking the test banner")["missed"] = True
        self.assertEqual(self.retained(scratch)["presses"], [
            {"press": "clicking the test banner",
             "attribution": "the native trace writer failed, so the press cannot be attributed"}])

    def test_a_press_that_worked_is_not_attributed(self):
        scratch = probe.Scratch()
        self.addCleanup(scratch.close)
        scratch.press("clicking the banner")
        self.assertEqual(self.retained(scratch)["presses"], [])

    def test_silent_channel_has_a_bounded_capture(self):
        def diagnostic(request):
            time.sleep(0.15)
            return self.answer(request)
        with patch.object(probe, "DIAGNOSTIC_TIMEOUT", 0.03, create=True):
            started = time.monotonic()
            entry = self.run_attempt(lambda record, scratch: self.scenario(
                record, scratch, diagnostic=diagnostic))[1]
        self.assertLess(time.monotonic() - started, 0.5)
        self.assertEqual(self.evidence(entry)["snapshots"][0], {})
        self.client.close.assert_called_once()

    def test_success_and_deferral_leave_no_evidence(self):
        for deferred in (False, True):
            def scenario(record, scratch):
                self.scratch = scratch
                if deferred:
                    raise probe.Deferred("try later")
            _, entry = self.run_attempt(scenario)
            self.assertNotIn("evidence", entry)
            self.assertFalse(self.scratch.root.exists())
        self.assertFalse((self.root / "failures").exists())


class PanelStableTests(unittest.TestCase):
    def test_close_hidden_reopen_stays_focused_or_detects_late_hide(self):
        for outcome in ("stable", "hidden", "unfocused"):
            with self.subTest(outcome=outcome):
                clock = [0.0]
                opened = [False]
                main = [True]
                client = Mock()
                app = Mock(client=client)
                app.launch.return_value = client

                def ask(op, **fields):
                    if op == "close":
                        main[0] = False
                    if op == "clickIcon":
                        opened[0] = not opened[0]

                def state():
                    panel = opened[0] and not (outcome == "hidden" and clock[0] >= 0.75)
                    focused = panel and not (outcome == "unfocused" and clock[0] >= 0.75)
                    return {"menubar": {"attached": True, "panelVisible": panel}, "windows": [
                        {"label": "main", "visible": main[0]},
                        {"label": "menubar", "visible": panel, "focused": focused}]}

                client.ask.side_effect = ask
                app.state.side_effect = state
                record = probe.Record("panelstable", 1, [])
                with patch.object(probe, "Host"), patch.object(probe, "App", return_value=app), \
                     patch.object(probe, "connect"), patch.object(probe, "person_away"), \
                     patch.object(probe, "front", return_value={"pid": 1}), patch.object(probe, "hand_back"), \
                     patch.object(probe.time, "monotonic", side_effect=lambda: clock[0]), \
                     patch.object(probe.time, "sleep", side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds)):
                    probe.scenario_panelstable(record, Mock())
                self.assertEqual(record.passed, outcome == "stable")
                self.assertEqual(client.ask.call_args_list, [
                    call("close", window="main"), call("clickIcon"), call("clickIcon"), call("clickIcon")])
                self.assertGreaterEqual(clock[0], 3 if outcome == "stable" else 0.75)
                app.quit.assert_called_once()
                app.forget.assert_called_once()



class Clock:
    def __init__(self):
        self.now = 0.0

    def sleep(self, seconds):
        self.now += seconds


class LapsingHost:
    WINDOW_S = 60

    def __init__(self, clock, phone=None):
        self.clock = clock
        self.phone = phone
        self.token = "probe-token"
        self.asked_at = None
        self.answered = False
        self.outbox = []
        self.calls = []

    def lapsed(self):
        return not self.answered and self.asked_at is not None and self.clock.now - self.asked_at >= self.WINDOW_S

    def seed(self):
        pass

    def use(self, model):
        pass

    def stop(self):
        pass

    def finish(self, agent):
        self.outbox.append({"kind": "outcome", "title": agent, "status": "pending"})
        if self.phone is not None and not self.lapsed():
            self.phone.push(agent, probe.StandIn.REPLY.splitlines()[0])

    def send(self, agent, text):
        self.calls.append(("send", agent))
        if probe.StandIn.ASK in text:
            self.asked_at = self.clock.now
            self.outbox.append({"kind": "needs_you", "title": "Researcher has a question", "status": "delivered"})
            if self.phone is not None:
                self.phone.push("Needs you", "Researcher has a question. It waits for your answer for up to ten minutes.")
        elif self.asked_at is not None and not self.answered and self.phone is not None:
            self.outbox.append({"kind": "outcome", "title": agent, "status": "pending"})
        else:
            self.finish(agent)

    def call(self, name, **args):
        self.calls.append((name, args))
        if name == "pending_approvals":
            return [] if self.answered or self.lapsed() else [{"id": "question"}]
        if name == "answer_question":
            self.answered = True
            self.finish("Researcher")
        return None

    def rows(self, kind=None):
        if self.lapsed() and not any(r["title"] == "Researcher" for r in self.outbox):
            self.finish("Researcher")
            for row in self.outbox:
                if row["title"] != "Researcher":
                    row["status"] = "delivered"
        elif self.answered and self.clock.now - self.asked_at >= self.WINDOW_S:
            for row in self.outbox:
                row["status"] = "delivered"
        return [dict(r) for r in self.outbox if kind is None or r["kind"] == kind]


class Phone:
    def __init__(self):
        self.received = []
        self.url = "http://127.0.0.1:1/probe"

    def push(self, title, body):
        self.received.append({"title": title, "body": body, "priority": "3", "delivery": "probe"})

    def titled(self, title):
        return [p for p in self.received if p["title"] == title]


class ScaledWindowTests(unittest.TestCase):
    def clocked(self, clock):
        return (patch.object(probe.time, "monotonic", side_effect=lambda: clock.now),
                patch.object(probe.time, "sleep", side_effect=clock.sleep))

    def test_push_answers_the_question_before_a_second_run_can_be_gathered_with_it(self):
        clock, phone = Clock(), Phone()
        host = LapsingHost(clock, phone)
        record = probe.Record("push", 1, [])
        ticking, sleeping = self.clocked(clock)
        with patch.object(probe, "Host", return_value=host), patch.object(probe, "StandIn"), \
             patch.object(probe, "Listener", return_value=phone), ticking, sleeping:
            probe.StandIn.ASK = "PROBE-ASK"
            probe.StandIn.REPLY = "Probe test run finished.\nscripted"
            probe.StandIn.ANSWER = "First"
            probe.scenario_push(record, Mock())
        names = [c[0] if c[0] != "send" else ("send", c[1]) for c in host.calls]
        self.assertLess(names.index("answer_question"), names.index(("send", "Scribe")))
        self.assertTrue(record.passed, record.steps)
        self.assertEqual([p["title"] for p in phone.received], ["Needs you", "Researcher", "Scribe"])

    def test_longaway_answers_the_question_once_the_window_has_taken_it(self):
        clock = Clock()
        host = LapsingHost(clock)
        banners = []
        app = Mock(pid=7, bundle="probe.bundle")
        log = Mock()
        log.matching.side_effect = lambda _: banners
        it = Mock(app=app, host=host, log=log)
        prompted = Mock()
        prompted.return_value.__enter__ = Mock(return_value=it)
        prompted.return_value.__exit__ = Mock(return_value=False)

        def rows(kind=None, real=host.rows):
            found = real(kind)
            banners[:] = ["banner"] * (1 + any(r["kind"] == "outcome" and r["status"] == "delivered" for r in host.outbox))
            return found
        host.rows = rows
        record = probe.Record("longaway", 1, [])
        ticking, sleeping = self.clocked(clock)
        with patch.object(probe, "Prompted", prompted), patch.object(probe, "StandIn"), \
             patch.object(probe, "screen_step"), patch.object(probe, "press_when_shown"), \
             patch.object(probe, "front", return_value={"pid": 7}), patch.object(probe, "hand_back"), \
             patch.object(probe, "LONG_AWAY_S", 0), ticking, sleeping:
            probe.StandIn.ASK = "PROBE-ASK"
            probe.StandIn.REPLY = "Probe test run finished."
            probe.StandIn.ANSWER = "First"
            probe.scenario_longaway(record, Mock())
        self.assertTrue(record.passed, record.steps)
        self.assertTrue(host.answered)
        self.assertEqual(sorted(r["title"] for r in host.outbox),
                         ["Researcher", "Researcher has a question", "Scribe"])


class PersonAwayTests(unittest.TestCase):
    def away(self, idle, since_own):
        with patch.object(probe, "idle_seconds", return_value=idle), \
             patch.object(probe.time, "monotonic", return_value=1000.0), \
             patch.dict(probe.OWN_INPUT, {"at": 1000.0 - since_own}):
            probe.person_away("clicking")

    def test_input_after_the_probe_own_input_is_a_person(self):
        with self.assertRaises(probe.Deferred):
            self.away(idle=1.0, since_own=3.0)

    def test_input_with_no_probe_input_is_a_person(self):
        with self.assertRaises(probe.Deferred):
            self.away(idle=1.0, since_own=float("inf"))

    def test_the_probe_own_click_and_key_are_not_a_person(self):
        self.away(idle=2.0, since_own=2.0)
        self.away(idle=2.2, since_own=2.0)

    def test_an_idle_mac_is_away(self):
        self.away(idle=probe.AWAY, since_own=float("inf"))

    def test_only_helpers_that_post_input_are_stamped(self):
        done = subprocess.CompletedProcess([], 0, '{"seconds": 9}', "")
        for args, stamped in ((("click-icon", "7"), True), (("key", "tab"), True), (("idle",), False),
                              (("press-group", "x"), False)):
            with patch.object(probe, "run", return_value=done), \
                 patch.object(probe.time, "monotonic", return_value=55.0), \
                 patch.object(probe, "HELPER", Mock(exists=Mock(return_value=True), stat=Mock(return_value=Mock(st_mtime=2)))), \
                 patch.object(probe, "HELPER_SOURCE", Mock(stat=Mock(return_value=Mock(st_mtime=1)))), \
                 patch.dict(probe.OWN_INPUT, {"at": -1.0}):
                probe.helper(*args)
                self.assertEqual(probe.OWN_INPUT["at"] == 55.0, stamped, args)


class SummaryTests(unittest.TestCase):
    def entry(self, scenario, run, outcome):
        steps = [{"step": "clicking: someone is using the Mac; try again later", "deferred": True}] \
            if outcome == "not run" else [{"step": "a step", "pass": outcome == "pass"}]
        return {"scenario": scenario, "run": run, "pass": outcome == "pass", "deferred": outcome == "not run",
                "outcome": outcome, "steps": steps}

    def test_a_put_off_run_is_counted_apart_and_never_as_a_pass(self):
        summary = probe.summarize([self.entry("escape", 1, "pass"), self.entry("escape", 2, "not run")])
        self.assertEqual(summary["counts"], {"pass": 1, "fail": 0, "not run": 1})
        self.assertEqual(summary["notRun"], [{"scenario": "escape", "run": 2,
                                              "reason": "clicking: someone is using the Mac; try again later"}])
        self.assertTrue(summary["pass"])
        self.assertEqual(summary["neverRan"], [])

    def test_a_scenario_that_never_ran_fails_the_probe(self):
        summary = probe.summarize([self.entry("launch", 1, "pass")] +
                                  [self.entry("escape", n, "not run") for n in (1, 2, 3)])
        self.assertFalse(summary["pass"])
        self.assertEqual(summary["neverRan"], ["escape"])
        self.assertNotIn("escape", summary["identical"])

    def test_a_failure_fails_the_probe(self):
        summary = probe.summarize([self.entry("push", 1, "fail"), self.entry("push", 2, "pass")])
        self.assertFalse(summary["pass"])
        self.assertEqual(summary["counts"]["fail"], 1)

    def test_a_put_off_attempt_records_not_run(self):
        record = probe.Record("escape", 2, [])
        record.deferred = True
        self.assertEqual(record.result()["outcome"], "not run")
        self.assertFalse(record.result()["pass"])


class SettingsCopyTests(unittest.TestCase):
    dialog = (probe.ROOT / "src/components/SettingsPage.tsx").read_text()

    def test_the_pane_lines_are_every_line_the_dialog_can_show(self):
        block = self.dialog.split("const MAC_ACCESS", 1)[1].split("};", 1)[0]
        self.assertEqual(set(probe.PANE), set(re.findall(r"^  (\w+):", block, re.M)))
        for line in probe.PANE.values():
            self.assertIn(f'"{line}"', block)

    def test_the_test_banner_is_the_one_the_dialog_sends(self):
        self.assertIn(f'"{probe.TEST_BODY}"', self.dialog)


class PresenceWindowTests(unittest.TestCase):
    def test_a_window_that_stays_says_so_before_the_scaled_away_window_ends(self):
        view = (probe.ROOT / "src/lib/view.ts").read_text()
        heartbeat = int(re.search(r"^export const HEARTBEAT_MS = ([\d_]+);$", view, re.M).group(1).replace("_", ""))
        rust = (probe.ROOT / "src-tauri/src/domain/view.rs").read_text()
        away = re.search(r"^pub const AWAY_AFTER_MS: i64 = ([\d *]+);$", rust, re.M).group(1)
        scaled_away = math.prod(int(n) for n in away.split("*")) * probe.PRESENCE_MINUTE_MS // 60_000
        self.assertGreater(scaled_away, heartbeat)


class ScrollBarTests(unittest.TestCase):
    def box(self, left, width, gutter=0):
        return {"left": left, "right": left + width, "width": width, "gutter": gutter,
                "viewport": {"width": 1280, "height": 820}}

    def laid(self, shift=0, classic_gutter=15, overlay_gutter=0):
        def one(gutter, shift):
            return {"sections": self.box(179, 186, gutter), "newAgent": self.box(336 + shift, 608),
                    "general": self.box(187, 153), "yourName": self.box(389 + shift, 688),
                    "pane": self.box(365 + shift, 736, 10)}
        return {"classic": one(classic_gutter, shift), "overlay": one(overlay_gutter, 0)}

    def test_a_layout_pushed_aside_by_classic_bars_is_a_fault(self):
        faults = probe.bars_apart(self.laid(shift=-17))
        self.assertIn("newAgent sits -17 pt off the window's center with classic scroll bars", faults)
        self.assertTrue(any(f.startswith("yourName is 688 wide at 372") for f in faults), faults)

    def test_a_mode_that_did_not_take_is_a_fault_rather_than_a_pass(self):
        faults = probe.bars_apart(self.laid(classic_gutter=0))
        self.assertEqual(faults, ["classic scroll bars did not take: the section list has a 0 pt gutter"])
        self.assertEqual(probe.bars_apart(self.laid(overlay_gutter=15)),
                         ["overlay scroll bars did not take: the section list has a 15 pt gutter"])

    def held(self, reads):
        values = iter(reads)

        def polls(what, check, *_, **__):
            for _ in reads:
                value = check()
                if value:
                    return value
            raise probe.Failed(what)

        with patch.object(probe, "wait_until", side_effect=polls):
            try:
                return probe.held_still("New agent holds still", lambda: next(values))
            except probe.Failed as why:
                return why

    def test_a_dialog_still_growing_is_measured_only_once_it_holds_still(self):
        growing = [self.box(342.08, 595.84), self.box(340.694, 598.612)]
        self.assertIsInstance(self.held(growing), probe.Failed)
        self.assertEqual(self.held([*growing, self.box(336, 608), self.box(336, 608)]), self.box(336, 608))

    def test_the_same_layout_in_both_modes_has_no_fault(self):
        self.assertEqual(probe.bars_apart(self.laid()), [])

    def test_a_ring_after_a_pointer_click_or_a_cut_off_ring_is_a_fault(self):
        row = {"role": "button", "name": "Researcher, idle"}
        self.assertEqual(probe.ring_faults("classic", {**row, "ring": True, "clipped": False},
                                           {**row, "ring": True, "clipped": False}),
                         ["with classic scroll bars the panel shows a focus ring on 'Researcher, idle' after a pointer click"])
        self.assertEqual(probe.ring_faults("classic", {}, {**row, "ring": True, "clipped": True}),
                         ["with classic scroll bars the ring on 'Researcher, idle' is cut off"])
        self.assertEqual(probe.ring_faults("overlay", {}, {**row, "ring": False, "clipped": False}),
                         ["with overlay scroll bars Tab focused 'Researcher, idle' and drew no ring"])
        self.assertEqual(probe.ring_faults("overlay", {}, None),
                         ["with overlay scroll bars Tab in the panel reached no agent row"])
        self.assertEqual(probe.ring_faults("overlay", {}, {**row, "ring": True, "clipped": False}), [])

    def test_launch_sets_scroll_bars_for_the_app_alone(self):
        scratch = probe.Scratch()
        self.addCleanup(scratch.close)
        with patch.object(probe, "run") as run, patch.object(probe.shutil, "copytree"), \
                patch.object(probe, "Client") as client, patch.object(probe, "wait_until"):
            run.return_value = subprocess.CompletedProcess([], 0, "", "")
            client.return_value.ask.return_value = {"pid": 42}
            app = probe.App(scratch)
            app.launch(background=False, hidden=False, scroll_bars="Always")
            classic = run.call_args.args[0]
            app.launch()
            plain = run.call_args.args[0]
        app.client = app.pid = None
        self.assertEqual(classic[-4:], [str(app.path), "--args", "-AppleShowScrollBars", "Always"])
        self.assertNotIn("--args", plain)

    def test_a_real_key_is_stamped_as_the_probe_own_input(self):
        done = subprocess.CompletedProcess([], 0, '{"key": "tab"}', "")
        with patch.object(probe, "run", return_value=done), \
             patch.object(probe.time, "monotonic", return_value=77.0), \
             patch.object(probe, "HELPER", Mock(exists=Mock(return_value=True), stat=Mock(return_value=Mock(st_mtime=2)))), \
             patch.object(probe, "HELPER_SOURCE", Mock(stat=Mock(return_value=Mock(st_mtime=1)))), \
             patch.dict(probe.OWN_INPUT, {"at": -1.0}):
            probe.helper("key", "tab")
            self.assertEqual(probe.OWN_INPUT["at"], 77.0)

    def test_a_modifier_left_down_after_a_real_key_fails_the_step(self):
        app = Mock(pid=42)
        for name in ("has_keys", "locked"):
            ready = patch.object(probe, name, return_value=name == "has_keys")
            ready.start()
            self.addCleanup(ready.stop)
        with patch.object(probe, "person_away"), patch.object(probe, "front", return_value={"pid": 42}), \
             patch.object(probe, "helper", return_value={"key": "cmd+2", "flags": 0x100100}) as helper:
            with self.assertRaisesRegex(probe.Failed, "a modifier stayed down after cmd\\+2 .*0x100000 after release"):
                probe.real_key(app, "cmd+2")
        self.assertIn("release", probe.REAL_INPUT)
        self.assertEqual([c.args for c in helper.call_args_list], [("key", "cmd+2"), ("release",)])
        refused = [{"key": "cmd+2", "flags": 0x100000}, probe.Failed("the release was refused")]
        with patch.object(probe, "person_away"), patch.object(probe, "front", return_value={"pid": 42}), \
             patch.object(probe, "helper", side_effect=refused):
            with self.assertRaisesRegex(probe.Failed, "stayed down after cmd\\+2 .*release failed: the release was refused"):
                probe.real_key(app, "cmd+2")
        with patch.object(probe, "person_away"), patch.object(probe, "front", return_value={"pid": 42}), \
             patch.object(probe, "helper", return_value={"key": "cmd+2", "flags": 0x100}):
            probe.real_key(app, "cmd+2")


def screen(*windows):
    return {"display": {"x": 0, "y": 0, "width": 1920, "height": 1080},
            "visible": {"x": 0, "y": 25, "width": 1920, "height": 990}, "windows": list(windows)}


def window(pid, x, y, width, height, layer=0, owner=""):
    return {"pid": pid, "owner": owner, "layer": layer, "alpha": 1, "x": x, "y": y, "width": width, "height": height}


OURS = window(42, 100, 100, 1280, 820, owner="Guaca Probe")
SHIELD = window(7, 0, 0, 1920, 1080, layer=2147483631, owner="loginwindow")
ALERT = window(9, 600, 300, 400, 200, layer=8, owner="UserNotificationCenter")
BANNER = window(11, 1500, 40, 380, 120, layer=23, owner="NotificationCenter")


class GuardTests(unittest.TestCase):
    def guarded(self, seen, kind="click", ahead=42, keys=True, locked=False, after=None, place=None):
        app = Mock(pid=42, placement=((60, 40), [("Search", 95, 26)]))
        posted = []
        screens = iter([seen, after or seen])
        shown = [seen]

        def helper(*args):
            if args[0] == "access":
                return {"locked": locked}
            posted.append(args)
            if args[0] == "screen":
                shown[0] = next(screens)
                return shown[0]
            if args[0] == "frame":
                ours = next(w for w in shown[0]["windows"] if w["pid"] == 42)
                return {key: ours[key] for key in ("x", "y", "width", "height")}
            return {}

        nowhere = probe.Refused("no place on the screen keeps every target clear")
        steps = {"click": lambda: probe.real_click(app, 700, 400, "clicking Search"),
                 "drag": lambda: probe.real_drag(app, (700, 400), (760, 440), "dragging the header"),
                 "scroll": lambda: probe.real_scroll(app, 700, 400, -4, "scrolling the log")}
        with patch.object(probe, "helper", side_effect=helper), patch.object(probe, "person_away"), \
             patch.object(probe, "front", return_value={"pid": ahead, "bundle": "com.apple.finder"}), \
             patch.object(probe, "has_keys", return_value=keys), \
             patch.object(probe, "place_window", side_effect=place or nowhere) as placing, \
             patch.object(probe, "wait_quietly", side_effect=lambda check, _: check() or None):
            try:
                steps[kind]()
            except probe.Refused as why:
                self.placing, self.posted = placing, posted
                return str(why), [args[0] for args in posted]
        self.placing, self.posted = placing, posted
        return None, [args[0] for args in posted]


    def test_a_full_display_overlay_is_looked_through_to_the_window_below(self):
        dock = window(5, 0, 0, 1920, 1080, layer=20, owner="Dock")
        self.assertIsNone(probe.in_the_way(screen(SHIELD, dock, OURS), 700, 400, 42, OURS))

    def test_a_full_display_window_of_any_other_owner_is_in_the_way(self):
        cover = window(13, 0, 0, 1920, 1080, layer=20, owner="ScreenSaverEngine")
        self.assertEqual(probe.in_the_way(screen(cover, OURS), 700, 400, 42, OURS),
                         "a window of ScreenSaverEngine (layer 20) is over 700,400")
        self.assertIsNone(probe.in_the_way(screen({**cover, "alpha": 0}, OURS), 700, 400, 42, OURS))

    def test_a_click_on_the_status_item_is_refused_when_locked_or_covered_and_posted_when_clear(self):
        icon = {"x": 1700, "y": 2, "width": 24, "height": 22}
        item = window(42, 1700, 0, 24, 30, layer=25, owner="Guaca Probe")
        menu = window(14, 1500, 0, 300, 200, layer=101, owner="Control Center")
        bar = window(0, 0, 0, 1920, 30, layer=24, owner="Window Server")
        items = window(0, 1600, 0, 300, 30, layer=25, owner="Window Server")
        desk = window(0, 0, 0, 1920, 1080, layer=-2147483602, owner="Window Server")
        alert = window(9, 1600, 0, 300, 200, layer=0, owner="UserNotificationCenter")
        badge = window(15, 1690, 0, 60, 40, layer=26, owner="Bartender")
        ours = {"pid": 42, "chain": [{"role": "AXMenuBarItem", "subrole": "", "name": "", **icon}]}
        clock = {"pid": 77, "chain": [{"role": "AXMenuBarItem", "subrole": "", "name": "", **icon}]}
        wrong = {"pid": 42, "chain": [{"role": "AXMenuBar", "subrole": "", "name": "", **icon}]}
        posted = ["icon", "screen", "hit", "click-icon"]
        for seen, locked, hit, outcome, calls_made in (
                (screen(item), True, ours, "clicking the icon: the screen is locked", []),
                (screen(menu, item), False, ours,
                 "clicking the icon: a window of Control Center (layer 101) is over 1712,13", ["icon", "screen"]),
                (screen(badge, items, bar, desk), False, ours,
                 "clicking the icon: a window of Bartender (layer 26) is over 1712,13", ["icon", "screen"]),
                (screen(items, bar, alert, desk), False, ours, None, posted),
                (screen(items, bar), False, clock, "clicking the icon: Accessibility finds AXMenuBarItem of process 77 "
                 "at 1712,13, not the test build's menu bar icon", posted[:3]),
                (screen(items, bar), False, wrong, "clicking the icon: Accessibility finds AXMenuBar of process 42 "
                 "at 1712,13, not the test build's menu bar icon", posted[:3]),
                (screen(items, bar), False, ours, None, posted),
                (screen(SHIELD, item), False, ours, None, posted)):
            calls = []

            def helper(*args):
                if args[0] == "access":
                    return {"locked": locked}
                calls.append(args[0])
                return {"icon": icon, "screen": seen, "hit": hit}.get(args[0], {})

            with self.subTest(outcome=outcome), patch.object(probe, "helper", side_effect=helper), \
                 patch.object(probe, "person_away"):
                try:
                    probe.real_click_icon(Mock(pid=42), "clicking the icon")
                    why = None
                except probe.Refused as refused:
                    why = str(refused)
                self.assertEqual((why, calls), (outcome, calls_made))

    def test_a_drag_that_falls_short_reports_how_far(self):
        short = {"dragged": [700, 400, 760, 440], "short": [15, 10]}
        with patch.object(probe, "person_away"), patch.object(probe, "cleared", side_effect=lambda app, x, y, what: (x, y)), \
             patch.object(probe, "helper", return_value=short) as helper:
            self.assertEqual(probe.real_drag(Mock(pid=42), (700, 400), (760, 440), "dragging the header"), short)
        self.assertEqual(helper.call_args.args, ("drag", "42", "700.0", "400.0", "760.0", "440.0"))

    def test_every_helper_that_posts_input_is_called_only_from_a_guard(self):
        guards = {"real_click", "real_drag", "real_scroll", "real_key", "real_click_icon"}
        tree = ast.parse(Path(probe.__file__).read_text())
        unguarded = []
        for function in ast.walk(tree):
            if not isinstance(function, ast.FunctionDef) or function.name in guards:
                continue
            for call in ast.walk(function):
                if (isinstance(call, ast.Call) and getattr(call.func, "id", None) == "helper" and call.args
                        and isinstance(call.args[0], ast.Constant) and call.args[0].value in probe.REAL_INPUT):
                    unguarded.append((function.name, call.args[0].value))
        self.assertEqual(unguarded, [])

    def test_a_foreign_alert_over_the_point_is_named(self):
        self.assertEqual(probe.in_the_way(screen(ALERT, OURS), 700, 400, 42, OURS),
                         "a window of UserNotificationCenter (layer 8) is over 700,400")
        self.assertIsNone(probe.in_the_way(screen(ALERT, OURS), 300, 400, 42, OURS))

    def test_a_point_over_another_window_of_the_test_build_is_in_the_way(self):
        tooltip = window(42, 650, 380, 120, 30, layer=101, owner="Guaca Probe")
        self.assertEqual(probe.in_the_way(screen(tooltip, OURS), 700, 400, 42, OURS),
                         "a window of the test build other than its main window (layer 101) is over 700,400")
        self.assertIsNone(probe.in_the_way(screen(tooltip, OURS), 300, 400, 42, OURS))

    def test_a_point_on_no_window_is_named(self):
        self.assertEqual(probe.in_the_way(screen(SHIELD, OURS), 1800, 1000, 42, OURS), "no window is at 1800,1000")

    def test_input_over_a_foreign_window_that_no_place_clears_is_refused_before_any_event_is_posted(self):
        for kind in ("click", "drag", "scroll"):
            with self.subTest(kind=kind):
                why, posted = self.guarded(screen(ALERT, OURS), kind)
                self.assertIn("UserNotificationCenter (layer 8) is over 700,400, and moving the window did not help: "
                              "no place on the screen keeps every target clear", why)
                self.assertEqual(posted, ["screen", "frame", "frame"])

    def test_a_covered_target_moves_the_window_with_it_added_and_is_posted_where_it_now_is(self):
        moved_to = window(42, 500, 30, 1280, 820, owner="Guaca Probe")
        for kind, what in (("click", "clicking Search"), ("drag", "dragging the header"), ("scroll", "scrolling the log")):
            with self.subTest(kind=kind):
                why, posted = self.guarded(screen(ALERT, OURS), kind, after=screen(ALERT, moved_to),
                                           place=lambda app, reach, points: moved_to)
                self.assertIsNone(why)
                self.assertEqual(posted, ["screen", "frame", "frame", "screen", "frame", kind])
                self.assertEqual(self.placing.call_args.args[1:], ((60, 40), [("Search", 95, 26), (what, 600, 300)]))
                self.assertEqual(self.posted[-1][1:4], ("42", "1100.0", "330.0"))
        self.assertEqual(self.posted[-1][1:], ("42", "1100.0", "330.0", "-4"))
        self.guarded(screen(ALERT, OURS), "drag", after=screen(ALERT, moved_to), place=lambda app, reach, points: moved_to)
        self.assertEqual(self.posted[-1][1:], ("42", "1100.0", "330.0", "1160.0", "370.0"))

    def test_input_while_the_screen_is_locked_is_refused_though_the_shield_is_looked_through(self):
        why, posted = self.guarded(screen(SHIELD, OURS), locked=True)
        self.assertEqual((why, posted), ("clicking Search: the screen is locked", []))
        with patch.object(probe, "person_away"), patch.object(probe, "locked", return_value=True), \
             patch.object(probe, "helper") as helper:
            with self.assertRaisesRegex(probe.Refused, "pressing tab: the screen is locked"):
                probe.real_key(Mock(pid=42), "tab")
        helper.assert_not_called()

    def test_input_while_another_app_is_in_front_is_refused(self):
        why, posted = self.guarded(screen(OURS), ahead=99)
        self.assertEqual(why, "clicking Search: com.apple.finder is in front, not the test build")
        self.assertEqual(posted, ["screen", "frame"])

    def test_input_while_the_main_window_lacks_the_keyboard_is_refused(self):
        why, posted = self.guarded(screen(OURS), keys=False)
        self.assertEqual(why, "clicking Search: the test build's main window does not have the keyboard")
        self.assertEqual(posted, ["screen", "frame"])

    def test_clear_input_is_posted_once(self):
        for kind in ("click", "drag", "scroll"):
            with self.subTest(kind=kind):
                self.assertEqual(self.guarded(screen(SHIELD, OURS), kind), (None, ["screen", "frame", kind]))

    def test_a_real_key_needs_the_window_it_is_for_to_have_the_keyboard(self):
        app = Mock(pid=42)
        with patch.object(probe, "person_away"), patch.object(probe, "front", return_value={"pid": 42}), \
             patch.object(probe, "has_keys", return_value=False) as keys, patch.object(probe, "locked", return_value=False), \
             patch.object(probe, "wait_quietly", side_effect=lambda check, _: check() or None), \
             patch.object(probe, "helper") as helper:
            with self.assertRaisesRegex(probe.Refused, "pressing tab: the test build's menubar window does not have"):
                probe.real_key(app, "tab", "menubar")
        keys.assert_called_with(app, "menubar")
        helper.assert_not_called()

    def test_mouse_input_is_stamped_as_the_probe_own_input(self):
        done = subprocess.CompletedProcess([], 0, '{"clicked": [1, 2]}', "")
        for name in ("click", "drag", "scroll"):
            with patch.object(probe, "run", return_value=done), \
                 patch.object(probe.time, "monotonic", return_value=31.0), \
                 patch.object(probe, "HELPER", Mock(exists=Mock(return_value=True), stat=Mock(return_value=Mock(st_mtime=2)))), \
                 patch.object(probe, "HELPER_SOURCE", Mock(stat=Mock(return_value=Mock(st_mtime=1)))), \
                 patch.dict(probe.OWN_INPUT, {"at": -1.0}):
                probe.helper(name, "1", "2", "1")
                self.assertEqual(probe.OWN_INPUT["at"], 31.0, name)


MINI = {"display": {"x": 0, "y": 0, "width": 1920, "height": 1080},
        "visible": {"x": 0, "y": 30, "width": 1920, "height": 1050}}
STRIP = window(0, 0, 0, 1920, 30, layer=24, owner="Window Server")
ICON = window(4, 1700, 0, 30, 30, layer=25, owner="Control Center")
STUCK = window(9, 830, 188, 260, 250, layer=8, owner="UserNotificationCenter")
BELOW = window(3, 0, 30, 1920, 1050, owner="Terminal")
TARGETS = [("Search", 200, 28), ("the log", 640, 700)]


class PlacementTests(unittest.TestCase):
    def test_only_windows_above_the_test_build_and_inside_the_visible_frame_obstruct_it(self):
        seen = {**MINI, "windows": [STRIP, ICON, SHIELD, STUCK, OURS, BELOW]}
        self.assertEqual(probe.obstructions(seen, 42), [STUCK])

    def test_the_first_candidate_keeps_every_target_clear_of_an_alert_the_window_cannot_avoid(self):
        spots = probe.candidates(1280, 820, MINI["visible"], [STUCK], (320, 130), TARGETS)
        self.assertEqual(probe.covering(spots[0], TARGETS, [STUCK]), [])
        self.assertTrue(probe.overlaps({"x": spots[0][0], "y": spots[0][1], "width": 1280, "height": 820}, STUCK))
        self.assertIn((0, 30), spots)
        self.assertEqual(probe.covering((700, 170), TARGETS, [STUCK]), [("Search", "UserNotificationCenter")])

    def test_with_no_targets_the_least_covered_place_comes_first(self):
        corner = window(9, 1700, 900, 200, 150, layer=8)
        spot = probe.candidates(1280, 820, MINI["visible"], [corner], (600, 200), [])[0]
        self.assertEqual(probe.overlap_area({"x": spot[0], "y": spot[1], "width": 1280, "height": 820}, corner), 0)

    def placed(self, first, live, points=TARGETS, at=(320, 130), size=(1280, 820)):
        moves = []

        def helper(*args):
            if args[0] == "screen":
                return {**MINI, "windows": live(moves)} if moves or helper.read else {**MINI, "windows": first}
            if args[0] == "place":
                moves.append((float(args[2]), float(args[3])))
                return {}
            x, y = moves[-1] if moves else at
            return {"x": x, "y": y, "width": size[0], "height": size[1]}

        helper.read = False

        def screen_then(*args):
            value = helper(*args)
            if args[0] == "screen":
                helper.read = True
            return value

        with patch.object(probe, "helper", side_effect=screen_then):
            try:
                return probe.place_window(Mock(pid=42), points=points), moves
            except probe.Refused as why:
                return str(why), moves

    def ours_at(self, moves):
        x, y = moves[-1] if moves else (320, 130)
        return window(42, x, y, 1280, 820)

    def test_a_place_whose_targets_are_clear_when_measured_is_kept(self):
        frame, moves = self.placed([STUCK, OURS], lambda moves: [STRIP, STUCK, self.ours_at(moves)])
        self.assertEqual(len(moves), 1)
        self.assertEqual(probe.covering(moves[0], TARGETS, [STUCK]), [])
        self.assertEqual((frame["x"], frame["y"]), moves[0])

    def test_a_target_found_covered_when_measured_moves_the_window_on(self):
        first = probe.candidates(1280, 820, MINI["visible"], [STUCK], (320, 130), TARGETS)[0]
        late = window(10, first[0] + 180, first[1] + 8, 40, 40, layer=8, owner="SecurityAgent")
        frame, moves = self.placed([STUCK, OURS], lambda moves: [late, STUCK, self.ours_at(moves)])
        self.assertEqual(moves[0], first)
        self.assertGreater(len(moves), 1)
        self.assertEqual(probe.covering((frame["x"], frame["y"]), TARGETS, [late, STUCK]), [])

    def test_no_place_that_clears_every_target_is_refused_naming_the_window_and_the_target(self):
        wall = window(9, 0, 30, 1920, 400, layer=8, owner="UserNotificationCenter")
        why, moves = self.placed([wall, OURS], lambda moves: [wall, self.ours_at(moves)])
        self.assertTrue(why.startswith("no place on the screen keeps every target clear; at the best one, "
                                       "a window of UserNotificationCenter (layer 8) is over"), why)
        self.assertTrue(why.endswith("(Search)"), why)
        self.assertLessEqual(len(moves), probe.PLACES)

    def test_a_spot_macos_will_not_take_moves_the_window_on_to_the_next_candidate(self):
        moves = []

        def helper(*args):
            if args[0] == "screen":
                return {**MINI, "windows": [STUCK, self.ours_at(moves[1:])]}
            if args[0] == "place":
                moves.append((float(args[2]), float(args[3])))
                return {}
            x, y = moves[-1] if len(moves) > 1 else (320, 130)
            return {"x": x, "y": y, "width": 1280, "height": 820}

        with patch.object(probe, "helper", side_effect=helper), \
             patch.object(probe, "wait_quietly", side_effect=lambda check, _: check() or None):
            frame = probe.place_window(Mock(pid=42), points=TARGETS)
        self.assertEqual(len(moves), 2)
        self.assertEqual((frame["x"], frame["y"]), moves[1])

        def stuck(*args):
            return {**MINI, "windows": [STUCK, window(42, 700, 170, 1280, 820)]} if args[0] == "screen" else (
                {} if args[0] == "place" else {"x": 700, "y": 170, "width": 1280, "height": 820})

        with patch.object(probe, "helper", side_effect=stuck), \
             patch.object(probe, "wait_quietly", side_effect=lambda check, _: check() or None):
            with self.assertRaisesRegex(probe.Refused, "at the best one, macOS kept it at 700,170 instead of .* \\(the window\\)"):
                probe.place_window(Mock(pid=42), points=TARGETS)

    def test_without_targets_the_window_goes_to_the_least_covered_place_once(self):
        frame, moves = self.placed([STUCK, OURS], lambda moves: [STUCK, self.ours_at(moves)], points=())
        self.assertLessEqual(len(moves), 1)

    def test_a_window_that_will_be_dragged_keeps_clear_of_every_screen_edge_before_and_after_the_drag(self):
        self.assertEqual(probe.inset(MINI["visible"], 960, 640, probe.EDGE_MARGIN),
                         {"x": 100, "y": 130, "width": 1720, "height": 850})
        self.assertEqual(probe.inset(MINI["visible"], 1340, 860, probe.EDGE_MARGIN),
                         {"x": 100, "y": 125, "width": 1720, "height": 860})
        self.assertEqual(probe.inset(MINI["visible"], 1340, 860, 0), MINI["visible"])
        moves = []

        def helper(*args):
            if args[0] == "screen":
                return {**MINI, "windows": [OURS]}
            if args[0] == "place":
                moves.append((float(args[2]), float(args[3])))
                return {}
            x, y = moves[-1] if moves else (0, 66)
            return {"x": x, "y": y, "width": 900, "height": 600}

        with patch.object(probe, "helper", side_effect=helper):
            frame = probe.place_window(Mock(pid=42), (60, 40))
        visible = MINI["visible"]
        self.assertGreaterEqual(frame["x"] - visible["x"], probe.EDGE_MARGIN)
        self.assertGreaterEqual(frame["y"] - visible["y"], probe.EDGE_MARGIN)
        self.assertGreaterEqual(visible["x"] + visible["width"] - (frame["x"] + 960), probe.EDGE_MARGIN)
        self.assertGreaterEqual(visible["y"] + visible["height"] - (frame["y"] + 640), probe.EDGE_MARGIN)
        with patch.object(probe, "helper", side_effect=helper):
            moves.clear()
            self.assertEqual((probe.place_window(Mock(pid=42))["x"], moves), (0, []))

    def test_a_window_too_big_for_the_visible_frame_is_refused(self):
        why, moves = self.placed([OURS], lambda moves: [OURS], size=(2000, 820))
        self.assertEqual(why, "a 2000 by 820 window does not fit inside the menu bar and the Dock")
        self.assertEqual(moves, [])


LIGHT_FRAMES = [{"kind": kind, "x": 113 + 20 * index, "y": 118, "width": 14, "height": 16}
                for index, kind in enumerate(("AXCloseButton", "AXMinimizeButton", "AXZoomButton"))]
FRAME = {"x": 100, "y": 100, "width": 1280, "height": 820, "minimized": False, "lights": LIGHT_FRAMES}


def page_box(left, top, width, height):
    return {"left": left, "top": top, "right": left + width, "bottom": top + height, "width": width,
            "viewport": {"width": 1280, "height": 820}}


class ChromeTests(unittest.TestCase):
    def test_lengths_are_read_from_the_tokens_in_rem_or_px(self):
        self.assertEqual(probe.css_length("frame-head-h", ":root {\n  --frame-head-h: 3.5rem;\n}"), 56)
        self.assertEqual(probe.css_length("topbar-h", ".topbar {\n  --topbar-h: 44px;\n}"), 44)
        with self.assertRaises(SystemExit):
            probe.css_length("frame-head-h", ":root {\n  --frame-head-h: calc(2rem + 4px);\n}")
        self.assertEqual((probe.HEAD, probe.TOPBAR), (56, 44))

    def test_a_control_under_a_light_is_an_overlap_and_one_beside_it_is_not(self):
        under = {**probe.screen_rect(FRAME, page_box(30, 14, 30, 24)), "role": "button", "name": "Search"}
        beside = {**probe.screen_rect(FRAME, page_box(80, 14, 30, 24)), "role": "button", "name": "Search"}
        self.assertEqual(probe.light_overlaps(LIGHT_FRAMES, [under]),
                         [{"light": "AXMinimizeButton", "role": "button", "name": "Search"},
                          {"light": "AXZoomButton", "role": "button", "name": "Search"}])
        self.assertEqual(probe.light_overlaps(LIGHT_FRAMES, [beside]), [])

    def test_a_hit_names_the_control_or_lands_on_a_light(self):
        chain = [{"role": "AXStaticText", "subrole": "", "name": "Conversation"},
                 {"role": "AXButton", "subrole": "", "name": "Conversation"}]
        self.assertTrue(probe.hit_is(chain, "Conversation"))
        self.assertFalse(probe.hit_is(chain, "Now"))
        self.assertFalse(probe.on_light(chain))
        self.assertTrue(probe.on_light([{"role": "AXButton", "subrole": "AXZoomButton", "name": ""}]))

    def test_a_window_moved_resized_or_minimized_has_moved(self):
        self.assertFalse(probe.moved(FRAME, {**FRAME, "x": 100.5}))
        self.assertTrue(probe.moved(FRAME, {**FRAME, "x": 160}))
        self.assertTrue(probe.moved(FRAME, {**FRAME, "height": 1015}))
        self.assertTrue(probe.moved(FRAME, {**FRAME, "minimized": True}))

    def test_the_first_run_is_connected_to_without_agents(self):
        documents = iter([1, 1, 2, 2])
        asked = []

        def page(window, do, **call):
            asked.append((do, call.get("name")))
            if do == "ready":
                return {"loaded": "complete", "since": next(documents)}
            if do == "view":
                return {"agents": []}
            if do == "find":
                return {"count": int(call["name"] == "Connect your AI")}
            return None

        probe.connect(Mock(client=Mock(page=Mock(side_effect=page))), Mock(origin="http://127.0.0.1:1", token="t"), [])
        self.assertIn(("find", "Connect your AI"), asked)
        self.assertNotIn(("find", "App settings"), asked)

    def lights(self, boxes, hit_chain, after=FRAME, misses=0, effect=True, native=(), keys=True, later=None,
               text_only=False):
        record = probe.Record("lights", 1, [])
        names = {}
        for role, name, _ in boxes:
            names.setdefault(role, []).append(name)
        clicked = []

        def page(window, do, role=None, name=None, **_):
            if do == "find":
                shown = names.get(role, []) + (["Search"] if role == "dialog" and clicked and effect else [])
                return {"names": shown, "count": shown.count(name)}
            if do in ("view", "focus"):
                return {}
            if do == "text":
                return "Search is open" if clicked and (effect or (text_only and role is None)) else "Manager"
            return next(box for r, n, box in boxes if (r, n) == (role, name))

        hits = [{"pid": None, "chain": []}] * misses + [{"pid": 42, "chain": hit_chain}]
        self.looked = 0
        bands = [list(native), list(native if later is None else later)]

        def helper(*args):
            if args[0] == "band":
                return bands[0] if not clicked else bands[1]
            if args[0] != "hit":
                return dict(after if clicked else FRAME)
            self.looked += 1
            return hits[min(self.looked, len(hits)) - 1]

        self.stills = []

        def still(what, read):
            self.stills.append(what)
            return read()

        def poll(check, seconds):
            for _ in range(5):
                if (found := check()):
                    return found
            return None

        app = Mock(pid=42, client=Mock(page=Mock(side_effect=page)))
        with patch.object(probe, "helper", side_effect=helper), \
             patch.object(probe, "real_click", side_effect=lambda *_: clicked.append(True)) as click, \
             patch.object(probe, "has_keys", return_value=keys), patch.object(probe, "real_key") as key, \
             patch.object(probe, "held_still", side_effect=still), \
             patch.object(probe, "cleared", side_effect=lambda app, x, y, what: (x, y)), \
             patch.object(probe, "wait_quietly", side_effect=poll), patch.object(probe, "settle_view"):
            try:
                probe.lights_at(record, app, None, "default", FRAME, 56)
            except probe.Failed:
                pass
        self.key = key
        return record, click

    def test_a_click_that_changes_nothing_on_the_page_fails_and_escape_is_posted_only_with_the_keyboard(self):
        search = [("button", "Search", page_box(80, 14, 30, 24))]
        mine = [{"role": "AXButton", "subrole": "", "name": "Search"}]
        record, _ = self.lights(search, mine, effect=False)
        self.assertFalse(record.passed)
        self.assertIn({"step": "default: a real click on Search opens, selects or focuses something", "pass": False,
                       "detail": {"view": {}, "focus": {}}}, record.steps)
        self.key.assert_called_once()
        self.assertEqual(self.key.call_args.args[1:], ("escape",))
        record, _ = self.lights(search, mine, keys=False)
        self.assertTrue(record.passed, record.steps)
        self.key.assert_not_called()

    def test_page_text_that_changes_elsewhere_does_not_prove_a_click_and_the_page_is_steady_first(self):
        search = [("button", "Search", page_box(80, 14, 30, 24))]
        mine = [{"role": "AXButton", "subrole": "", "name": "Search"}]
        record, _ = self.lights(search, mine, effect=False, text_only=True)
        self.assertFalse(record.passed)
        record, _ = self.lights(search, mine)
        self.assertTrue(record.passed, record.steps)
        self.assertIn("the page holds still before the click", self.stills)

    def test_an_unnamed_control_beside_the_lights_is_found_by_its_frame_and_clicked(self):
        icon = {"x": 290, "y": 112, "width": 28, "height": 28, "role": "AXButton", "name": ""}
        chain = [{"role": "AXButton", "subrole": "", "name": "", "x": 290, "y": 112, "width": 28, "height": 28}]
        record, click = self.lights([], chain, native=[icon])
        self.assertTrue(record.passed, record.steps)
        click.assert_called_once()
        self.assertEqual(click.call_args.args[1:3], (304.0, 126.0))
        self.assertIn("default: a real click on the unnamed AXButton at 204,26 lands on it, not on a light, "
                      "and leaves the window where it was", [step["step"] for step in record.steps])
        elsewhere = [{**chain[0], "x": 400}]
        record, _ = self.lights([], elsewhere, native=[icon])
        self.assertFalse(record.passed)

    def test_two_same_named_controls_are_each_clicked_and_one_left_over_fails(self):
        left = {"x": 290, "y": 112, "width": 28, "height": 28, "role": "AXButton", "name": "Copy"}
        right = {**left, "x": 330}
        chain = [{"role": "AXButton", "subrole": "", "name": "", "x": 290, "y": 112, "width": 28, "height": 28}]
        record, click = self.lights([], chain, native=[left, right])
        self.assertEqual(click.call_count, 2)
        record, click = self.lights([], chain, native=[left], later=[left, right])
        self.assertEqual(click.call_count, 1)
        self.assertIn({"step": "default: every control in the top band took a click", "pass": False,
                       "detail": ["the unnamed AXButton at 244,26"]}, record.steps)

    def test_plain_text_under_a_light_fails_though_the_page_names_no_control_there(self):
        about = {"x": 125, "y": 120, "width": 120, "height": 14, "role": "AXStaticText", "name": "Independent agent",
                 "value": None}
        record, click = self.lights([], [], native=[about])
        self.assertFalse(record.passed)
        crossed = next(step for step in record.steps if "no light overlaps" in step["step"])
        self.assertIn({"light": "AXCloseButton", "role": "AXStaticText", "name": "Independent agent"}, crossed["detail"])
        click.assert_not_called()
        record, _ = self.lights([], [], native=[{**about, "x": 300}])
        self.assertTrue(record.passed, record.steps)

    def test_a_click_beside_the_lights_that_lands_on_its_control_passes(self):
        record, click = self.lights([("button", "Search", page_box(80, 14, 30, 24)),
                                     ("heading", "Manager", page_box(300, 400, 80, 24))],
                                    [{"role": "AXButton", "subrole": "", "name": "Search"}])
        self.assertTrue(record.passed, record.steps)
        click.assert_called_once()
        self.assertEqual(click.call_args.args[1:3], (195.0, 126.0))

    def test_a_hit_that_finds_nothing_at_first_is_looked_at_again_and_a_lasting_miss_fails_naming_it(self):
        search = [("button", "Search", page_box(80, 14, 30, 24))]
        mine = [{"role": "AXButton", "subrole": "", "name": "Search"}]
        record, click = self.lights(search, mine, misses=2)
        self.assertTrue(record.passed, record.steps)
        self.assertEqual(self.looked, 3)
        record, _ = self.lights(search, mine, misses=9)
        self.assertFalse(record.passed)
        self.assertEqual(self.looked, 5)
        landed = next(step for step in record.steps if "lands on it" in step["step"])
        self.assertEqual(landed["detail"]["hit"], {"pid": None, "chain": []})

    def test_a_click_that_lands_on_a_light_or_moves_the_window_fails(self):
        on_light = [{"role": "AXButton", "subrole": "AXZoomButton", "name": "Search"}]
        record, _ = self.lights([("button", "Search", page_box(80, 14, 30, 24))], on_light)
        self.assertFalse(record.passed)
        mine = [{"role": "AXButton", "subrole": "", "name": "Search"}]
        record, _ = self.lights([("button", "Search", page_box(80, 14, 30, 24))], mine, {**FRAME, "y": 160})
        self.assertFalse(record.passed)

    def test_the_window_is_placed_to_keep_the_band_controls_clear_before_each_window_is_checked(self):
        boxes = [{"role": "button", "name": "Search", **page_box(80, 14, 30, 24)},
                 {"role": "heading", "name": "Manager", **page_box(300, 16, 90, 24)}]
        self.assertEqual([(probe.control_label(c), *probe.center(c)) for c in probe.band_controls(FRAME, boxes, [])],
                         [("Search", 95.0, 26.0)])
        record = probe.Record("lights", 1, [])
        stepped = []
        at = Mock(app=Mock(pid=42))
        window = Mock(__enter__=Mock(return_value=at), __exit__=Mock(return_value=False))
        order = []
        shared = Mock(token="t", stop=Mock(side_effect=lambda: order.append("stop")))
        window.__enter__.side_effect = lambda: order.append("open") or at
        with patch.object(probe, "Host", return_value=shared), patch.object(probe, "AtWindow", return_value=window) as probe_windows, \
             patch.object(probe, "sized", return_value=FRAME), patch.object(probe, "open_agent"), \
             patch.object(probe, "placed", side_effect=lambda app, points, reach: {**FRAME, "x": 0, "y": 30}) as place:
            probe.across_chrome(record, Mock(), "clicking", (60, 40), lambda app, host, frame, band: [("Search", 95, band)],
                                lambda app, host, tag, frame, band: stepped.append((tag, frame["x"], frame["y"], band)))
        self.assertEqual([c.args[1:] for c in place.call_args_list],
                         [([("Search", 95, 56)], (60, 40))] * 2 + [([("Search", 95, 44)], (60, 40))])
        self.assertEqual(stepped, [("default", 0, 30, 56), ("compact", 0, 30, 56), ("first run", 0, 30, 44)])
        self.assertEqual([(c.kwargs["folder"], c.kwargs["model"], c.kwargs["seeded"]) for c in probe_windows.call_args_list],
                         [("default", probe.StandIn, True), ("compact", probe.StandIn, True), ("first-run", None, False)])
        self.assertEqual(order[:4], ["open", "open", "stop", "open"])

    def test_a_heading_under_a_light_fails_and_is_never_clicked(self):
        record, click = self.lights([("heading", "Manager", page_box(10, 14, 80, 24))], [])
        self.assertFalse(record.passed)
        click.assert_not_called()


class DragStripTests(unittest.TestCase):
    def test_empty_points_keep_their_distance_from_every_control_column(self):
        points = probe.empty_points((0, 248), 28, [(10, 70), (150, 230)])
        self.assertEqual([x for x, _ in points], [80, 104, 128])
        self.assertEqual({y for _, y in points}, {28})
        self.assertEqual(probe.empty_points((0, 100), 28, [(0, 100)]), [])

    def test_columns_come_from_band_controls_short_landmarks_and_lights_but_not_tall_landmarks(self):
        boxes = [{"role": "button", "name": "Search", **page_box(120, 12, 28, 28)},
                 {"role": "navigation", "name": "Window", **page_box(100, 6, 140, 40)},
                 {"role": "navigation", "name": "Agent conversations", **page_box(0, 0, 248, 700)}]
        self.assertEqual(probe.blocked_columns(boxes, LIGHT_FRAMES[:1], FRAME, 56), [(120, 148), (100, 240), (13, 27)])

    def test_three_points_are_spread_across_a_strip(self):
        self.assertEqual(probe.spread(list(range(10))), [0, 4, 9])
        self.assertEqual(probe.spread([5, 6]), [5, 6])

    def test_a_point_is_empty_only_on_a_bare_part_of_the_test_build(self):
        group = {"role": "AXGroup", "subrole": "", "name": ""}
        self.assertTrue(probe.bare({"pid": 42, "chain": [group, {"role": "AXWebArea", "name": ""}]}, 42))
        self.assertFalse(probe.bare({"pid": 7, "chain": [group]}, 42))
        self.assertFalse(probe.bare({"pid": 42, "chain": [{"role": "AXStaticText", "name": "Manager"}, group]}, 42))
        self.assertFalse(probe.bare({"pid": 42, "chain": [group, {"role": "AXButton", "name": "Now"}]}, 42))
        self.assertFalse(probe.bare({"pid": 42, "chain": [{"role": "AXButton", "subrole": "AXCloseButton", "name": ""}]}, 42))
        self.assertFalse(probe.bare({"pid": 42, "chain": []}, 42))

    def test_a_window_follows_a_drag_only_by_its_delta_and_size(self):
        self.assertTrue(probe.followed(FRAME, {**FRAME, "x": 161, "y": 139}))
        self.assertFalse(probe.followed(FRAME, FRAME))
        self.assertFalse(probe.followed(FRAME, {**FRAME, "x": 160, "y": 140, "width": 1340}))
        self.assertFalse(probe.followed(FRAME, {**FRAME, "x": 160, "y": 100}))
        self.assertFalse(probe.followed(FRAME, {**FRAME, "x": 160, "y": 180}))

    def test_a_point_under_another_app_window_is_not_empty_though_accessibility_finds_it_bare(self):
        bare = {"pid": 42, "chain": [{"role": "AXGroup", "subrole": "", "name": ""}]}
        seen = screen(window(9, 195, 100, 200, 60, layer=8, owner="UserNotificationCenter"), OURS)
        with patch.object(probe, "helper", side_effect=lambda *args: seen if args[0] == "screen" else bare) as helper:
            found, rejected = probe.empty_in(Mock(pid=42), FRAME, [(80, 28), (104, 28)])
        self.assertEqual(found, [(80, 28)])
        self.assertEqual(rejected, [{"at": [104, 28], "why": "a window of UserNotificationCenter (layer 8) is over 204,128"}])
        self.assertEqual([c.args[0] for c in helper.call_args_list], ["screen", "hit", "screen", "hit"])

    def test_points_are_judged_once_what_lies_there_holds_still_and_each_rejection_names_its_cause(self):
        seen = screen(OURS)
        text = {"pid": 42, "chain": [{"role": "AXStaticText", "subrole": "", "name": "Manager"}]}
        group = {"pid": 42, "chain": [{"role": "AXGroup", "subrole": "", "name": ""}]}
        hits = iter([text, group, group])
        with patch.object(probe, "helper", side_effect=lambda *args: seen if args[0] == "screen" else next(hits)):
            self.assertEqual(probe.empty_in(Mock(pid=42), FRAME, [(80, 28)]), ([(80, 28)], []))
        with patch.object(probe, "helper", side_effect=lambda *args: seen if args[0] == "screen" else text):
            self.assertEqual(probe.empty_in(Mock(pid=42), FRAME, [(80, 28)]),
                             ([], [{"at": [80, 28], "why": "Accessibility finds AXStaticText 'Manager' of process 42"}]))

    def test_points_that_change_once_settle_within_the_reading_bound_and_a_changing_name_is_no_change(self):
        seen = screen(OURS)
        text = {"pid": 42, "chain": [{"role": "AXStaticText", "subrole": "", "name": "Manager"}]}
        typing = {"pid": 42, "chain": [{"role": "AXStaticText", "subrole": "", "name": "Manager is typing"}]}
        group = {"pid": 42, "chain": [{"role": "AXGroup", "subrole": "", "name": ""}]}
        hits = iter([group, text, typing])
        with patch.object(probe, "helper", side_effect=lambda *args: seen if args[0] == "screen" else next(hits)) as helper:
            self.assertEqual(probe.empty_in(Mock(pid=42), FRAME, [(80, 28)]),
                             ([], [{"at": [80, 28], "why": "Accessibility finds AXStaticText 'Manager is typing' of process 42"}]))
        self.assertEqual([c.args[0] for c in helper.call_args_list].count("screen"), 3)

    def test_points_that_never_settle_fail_with_the_last_two_readings_and_the_points_that_differ(self):
        seen = screen(OURS)
        text = {"pid": 42, "chain": [{"role": "AXStaticText", "subrole": "", "name": "Manager"}]}
        group = {"pid": 42, "chain": [{"role": "AXGroup", "subrole": "", "name": ""}]}
        hits = iter([group, text] * probe.SETTLE_READINGS)
        with patch.object(probe, "helper", side_effect=lambda *args: seen if args[0] == "screen" else next(hits)) as helper, \
             self.assertRaises(probe.Unsettled) as raised:
            probe.empty_in(Mock(pid=42), FRAME, [(80, 28)])
        self.assertEqual([c.args[0] for c in helper.call_args_list].count("screen"), probe.SETTLE_READINGS)
        self.assertEqual(raised.exception.detail, {
            "before": [{"at": [80, 28], "why": None}],
            "after": [{"at": [80, 28], "why": "Accessibility finds AXStaticText 'Manager' of process 42"}],
            "differ": [[80, 28]]})

    def test_a_strip_drag_that_reports_a_shortfall_fails(self):
        record, _ = self.strips(short=True)
        failed = [s["step"] for s in record.steps if not s.get("pass", True)]
        self.assertTrue(failed and all("moves the window by the drag" in step for step in failed), failed)

    def strips(self, header_moves=True, button_moves=False, boxes=None, short=False):
        record = probe.Record("dragstrips", 1, [])
        boxes = boxes or [("button", "Search", page_box(120, 12, 28, 28)), ("heading", "Manager", page_box(300, 16, 90, 24)),
                          ("button", "Now", page_box(700, 14, 50, 26)),
                          ("navigation", "Agent conversations", page_box(0, 56, 248, 700))]
        names = {}
        for role, name, _ in boxes:
            names.setdefault(role, []).append(name)
        window = dict(FRAME)

        def page(window_, do, role=None, name=None, **_):
            if do == "find":
                return {"names": names.get(role, []), "count": names.get(role, []).count(name)}
            if do == "key":
                return None
            return next(box for r, n, box in boxes if (r, n) == (role, name))

        def on_control(x, y):
            return any(box["left"] <= x - window["x"] <= box["right"] and box["top"] <= y - window["y"] <= box["bottom"]
                       for _, _, box in boxes if box["top"] < 56)

        def helper(*args):
            if args[0] == "hit":
                return {"pid": 42, "chain": [{"role": "AXGroup", "subrole": "", "name": ""}]}
            if args[0] == "screen":
                return screen({**window, "pid": 42, "owner": "Guaca Probe", "layer": 0, "alpha": 1})
            if args[0] == "place":
                window.update(x=float(args[2]), y=float(args[3]))
            return dict(window)

        def drag(app, start, end, what):
            control = on_control(*start)
            moves = (button_moves and control) or (not control and (header_moves or start[0] - window["x"] < 248))
            if moves:
                window.update(x=window["x"] + end[0] - start[0], y=window["y"] + end[1] - start[1])
            return {"moved": bool(moves) and not short, "short": [6, 4] if short and moves else None}

        app = Mock(pid=42, client=Mock(page=Mock(side_effect=page)))
        with patch.object(probe, "helper", side_effect=helper), patch.object(probe, "real_drag", side_effect=drag), \
             patch.object(probe, "held_still", side_effect=lambda what, read: read()), \
             patch.object(probe, "cleared", side_effect=lambda app, x, y, what: (x, y)), \
             patch.object(probe, "settle_view"):
            probe.dragstrips_at(record, app, Mock(), "default", dict(FRAME), 56)
        return record, window

    def test_drags_from_empty_strip_points_move_and_drags_from_the_page_do_not(self):
        record, window = self.strips()
        self.assertTrue(record.passed, [s for s in record.steps if not s.get("pass", True)])
        self.assertEqual(len([s for s in record.steps if "moves the window by the drag" in s["step"]]), 6)
        self.assertEqual((window["x"], window["y"]), (100, 100))

    def test_the_window_is_placed_to_keep_every_strip_point_and_drag_start_clear(self):
        boxes = [("button", "Search", page_box(120, 12, 28, 28)), ("heading", "Manager", page_box(300, 16, 90, 24)),
                 ("navigation", "Agent conversations", page_box(0, 56, 248, 700))]
        names = {}
        for role, name, _ in boxes:
            names.setdefault(role, []).append(name)

        def page(window_, do, role=None, name=None, **_):
            if do == "find":
                return {"names": names.get(role, []), "count": names.get(role, []).count(name)}
            return next(box for r, n, box in boxes if (r, n) == (role, name))

        app = Mock(pid=42, client=Mock(page=Mock(side_effect=page)))
        with patch.object(probe, "held_still", side_effect=lambda what, read: read()):
            points = probe.strip_points(app, Mock(), {**FRAME, "width": 1280}, 56)
        labels = [label for label, _, _ in points]
        self.assertEqual(labels[-2:], ["Search", "Manager"])
        self.assertEqual(points[-1], ("Manager", 345.0, 28.0))
        self.assertEqual(labels[0], "the sidebar head at 80")
        self.assertIn("the conversation header at 1264", labels)
        self.assertFalse([x for _, x, _ in points[:-2] if 112 <= x <= 156 or 292 <= x <= 398])

    def test_a_drag_whose_start_moves_the_window_first_is_measured_from_where_the_window_went(self):
        window = dict(FRAME)

        def clear(app, x, y, what):
            window.update(x=500, y=30)
            return x - 100 + 500, y - 100 + 30

        def drag(app, start, end, what):
            window.update(x=window["x"] + end[0] - start[0], y=window["y"] + end[1] - start[1])
            return {"moved": True, "short": None}

        def helper(*args):
            if args[0] == "place":
                window.update(x=float(args[2]), y=float(args[3]))
            return dict(window)

        with patch.object(probe, "helper", side_effect=helper), patch.object(probe, "cleared", side_effect=clear), \
             patch.object(probe, "real_drag", side_effect=drag) as real, \
             patch.object(probe, "held_still", side_effect=lambda what, read: read()):
            dragged = probe.drag_from(Mock(pid=42), (120, 28), "dragging the sidebar head")
        self.assertEqual(real.call_args.args[1:3], ((620, 58), (680, 98)))
        self.assertTrue(probe.followed(dragged["before"], dragged["after"]))
        self.assertEqual((window["x"], window["y"]), (500, 30))

    def test_a_strip_that_does_not_drag_fails(self):
        record, _ = self.strips(header_moves=False)
        failed = [s["step"] for s in record.steps if not s.get("pass", True)]
        self.assertTrue(failed and all("conversation header moves the window" in step for step in failed), failed)

    def test_a_seeded_band_without_a_button_or_the_agent_name_to_drag_from_fails(self):
        nav = ("navigation", "Agent conversations", page_box(0, 56, 248, 700))
        record, _ = self.strips(boxes=[("heading", "Manager", page_box(300, 16, 90, 24)), nav])
        failed = [s["step"] for s in record.steps if not s.get("pass", True)]
        self.assertEqual(failed, ["default: the band has a button to start a drag on"])
        record, _ = self.strips(boxes=[("button", "Now", page_box(700, 14, 50, 26)), nav])
        failed = [s["step"] for s in record.steps if not s.get("pass", True)]
        self.assertEqual(failed, ["default: Manager's name is in the band to start a drag on"])

    def test_a_drag_from_a_button_that_moves_the_window_fails(self):
        record, window = self.strips(button_moves=True)
        failed = [s["step"] for s in record.steps if not s.get("pass", True)]
        self.assertEqual(failed, ["default: a real drag that starts on the Now button leaves the window where it was, "
                                  "its whole path delivered",
                                  "default: a real drag that starts on Manager's name leaves the window where it was, "
                                  "its whole path delivered"])
        self.assertEqual((window["x"], window["y"]), (100, 100))


class DoubleClickTests(unittest.TestCase):
    def test_each_known_setting_names_what_to_expect_and_others_are_not_guessed(self):
        self.assertEqual(probe.double_click_expectation(None, None), "zoom")
        self.assertEqual(probe.double_click_expectation("Maximize", None), "zoom")
        self.assertEqual(probe.double_click_expectation("Minimize", None), "minimize")
        self.assertEqual(probe.double_click_expectation("None", "1"), "none")
        self.assertEqual(probe.double_click_expectation("Maximize", "1"), "zoom")
        self.assertIsNone(probe.double_click_expectation("Fill", None))
        self.assertIsNone(probe.double_click_expectation("Fill", "0"))

    def test_the_older_key_decides_only_while_the_newer_one_is_unset(self):
        for legacy, expected in (("0", "zoom"), ("false", "zoom"), ("NO", "zoom"), ("1", "minimize"),
                                 ("true", "minimize"), ("YES", "minimize"), ("2", None), ("sometimes", None)):
            with self.subTest(legacy=legacy):
                self.assertEqual(probe.double_click_expectation(None, legacy), expected)

    def test_an_unknown_setting_is_reported_and_nothing_is_launched(self):
        record = probe.Record("doubleclick", 1, [])
        answers = {"AppleActionOnDoubleClick": subprocess.CompletedProcess([], 0, "Fill\n", ""),
                   "AppleMiniaturizeOnDoubleClick": subprocess.CompletedProcess([], 1, "", "does not exist")}
        with patch.object(probe, "run", side_effect=lambda args: answers[args[-1]]) as run, \
             patch.object(probe, "AtWindow") as at:
            with self.assertRaises(probe.Failed):
                probe.scenario_doubleclick(record, None)
        at.assert_not_called()
        self.assertTrue(all(call.args[0][:3] == ["defaults", "read", "-g"] for call in run.call_args_list))
        self.assertEqual(record.steps[-1]["detail"], {"AppleActionOnDoubleClick": "Fill",
                                                      "AppleMiniaturizeOnDoubleClick": None})

    shift = 0

    def clicked(self, expected, does, at=None):
        record = probe.Record("doubleclick", 1, [])
        window = dict(FRAME, **(at or {}))
        zoomed = {"x": 0, "y": 25, "width": 1920, "height": 990}
        clicks = []

        def click(app, x, y, what, count=1):
            clicks.append((x - window["x"], y - window["y"], count))
            if does == "zoom":
                window.update(FRAME if window["width"] == 1920 else zoomed)
            elif does == "zoom once" and len(clicks) == 1:
                window.update(zoomed)
            elif does == "minimize":
                window["minimized"] = True

        def helper(*args):
            if args[0] == "unminimize":
                window["minimized"] = False
            return dict(window)

        def clear(app, x, y, what):
            window.update(x=window["x"] + self.shift, y=window["y"])
            return x + self.shift, y

        with patch.object(probe, "helper", side_effect=helper), patch.object(probe, "real_click", side_effect=click), \
             patch.object(probe, "cleared", side_effect=clear), \
             patch.object(probe, "held_still", side_effect=lambda what, read: read()), \
             patch.object(probe, "holds_for", side_effect=lambda what, check, seconds: bool(check())), \
             patch.object(probe, "wait_quietly", side_effect=lambda check, seconds: check() or None):
            try:
                probe.double_click_at(record, Mock(pid=42), (120, 28), expected)
            except probe.Failed:
                pass
        return record, window, clicks

    def test_zoom_is_seen_and_a_second_double_click_at_the_same_point_puts_it_back(self):
        record, window, clicks = self.clicked("zoom", "zoom")
        self.assertTrue(record.passed, record.steps)
        self.assertEqual(clicks, [(120, 28, 2), (120, 28, 2)])
        self.assertFalse(probe.moved(FRAME, window))

    def test_a_zoom_that_does_not_come_back_or_never_happens_fails(self):
        self.assertFalse(self.clicked("zoom", "zoom once")[0].passed)
        record, _, clicks = self.clicked("zoom", "nothing")
        self.assertFalse(record.passed)
        self.assertEqual(len(clicks), 1)

    def test_minimize_is_seen_and_undone_through_accessibility(self):
        record, window, _ = self.clicked("minimize", "minimize")
        self.assertTrue(record.passed, record.steps)
        self.assertFalse(window["minimized"])
        self.assertFalse(self.clicked("minimize", "zoom")[0].passed)

    def test_a_head_point_that_moves_the_window_first_is_judged_from_where_the_window_went(self):
        self.shift = 400
        self.assertTrue(self.clicked("none", "nothing")[0].passed)
        record, _, clicks = self.clicked("zoom", "zoom once")
        self.assertEqual(clicks[0], (120, 28, 2))

    def test_a_double_click_waits_for_a_window_that_was_given_a_model(self):
        answers = {"AppleActionOnDoubleClick": subprocess.CompletedProcess([], 1, "", ""),
                   "AppleMiniaturizeOnDoubleClick": subprocess.CompletedProcess([], 0, "0\n", "")}
        with patch.object(probe, "run", side_effect=lambda args: answers[args[-1]]), \
             patch.object(probe, "AtWindow", side_effect=probe.Failed("stop")) as at:
            with self.assertRaises(probe.Failed):
                probe.scenario_doubleclick(probe.Record("doubleclick", 1, []), None)
        self.assertTrue(at.call_args.kwargs["model"])

    def test_the_point_is_taken_from_where_the_window_is_when_the_double_click_starts(self):
        record, _, clicks = self.clicked("none", "nothing", at={"x": 500, "y": 300})
        self.assertTrue(record.passed, record.steps)
        self.assertEqual(clicks, [(120, 28, 2)])

    def test_the_failed_run_sidebar_head_still_offers_the_gap_between_the_lights_and_its_buttons(self):
        blocked = [(1234, 1264), (207, 239), (414.8, 524.2), (171, 203), (528.2, 576.4), (135, 167), (320, 402.8),
                   (414.8, 576.4), (135, 239), (8, 24), (31, 47), (54, 70)]
        self.assertEqual(probe.empty_points((0, 247), 28, blocked), [(80, 28), (104, 28)])

    def test_the_sidebar_split_is_read_once_it_holds_still(self):
        splits = iter([247, 300, 300])
        page = Mock(side_effect=lambda window, do, **call: {"right": next(splits)})
        with patch.object(probe, "band_boxes", return_value=([], [])), patch.object(probe, "wait_until",
                 side_effect=lambda what, check, seconds: next(v for v in iter(check, object()) if v)):
            spans, _, _, _ = probe.strip_spans(Mock(client=Mock(page=page)), Mock(), dict(FRAME), 56)
        self.assertEqual(spans["sidebar head"], (0, 300))

    def test_none_means_the_window_stays_as_it_was(self):
        self.assertTrue(self.clicked("none", "nothing")[0].passed)
        self.assertFalse(self.clicked("none", "zoom")[0].passed)


class TaskMapTests(unittest.TestCase):
    def test_the_last_message_counts_as_shown_only_whole_below_the_map_and_inside_the_log(self):
        shown, log = {"top": 60, "bottom": 273}, page_box(248, 273, 1032, 395)
        self.assertTrue(probe.whole_below({"top": 600, "bottom": 620}, shown, log))
        self.assertFalse(probe.whole_below({"top": 260, "bottom": 280}, shown, log))
        self.assertFalse(probe.whole_below({"top": 660, "bottom": 680}, shown, log))
        self.assertFalse(probe.whole_below(None, shown, log))

    def test_the_last_reply_is_the_instance_inside_the_log_even_with_a_snippet_in_the_sidebar(self):
        log = page_box(248, 273, 1032, 395)
        reply = {"x": 400, "y": 700, "width": 80, "height": 18}
        snippet = {"x": 130, "y": 210, "width": 90, "height": 14}
        with patch.object(probe, "window_frame", return_value=FRAME), \
             patch.object(probe, "helper", return_value=[snippet, reply]) as helper:
            self.assertEqual(probe.reply_box(Mock(pid=42), log), {"left": 300, "right": 380, "top": 600, "bottom": 618})
        self.assertEqual(helper.call_args.args, ("find", "42", "AXStaticText", probe.Held.ASKED))
        with patch.object(probe, "window_frame", return_value=FRAME), patch.object(probe, "helper", return_value=[snippet]):
            self.assertIsNone(probe.reply_box(Mock(pid=42), log))

    def test_a_reply_accessibility_does_not_expose_yet_is_scrolled_toward_until_it_shows_whole(self):
        tabs, log = page_box(260, 23, 90, 32), page_box(248, 273, 1032, 395)
        reads = iter([None, None, {"left": 300, "right": 380, "top": 600, "bottom": 618}])
        with patch.object(probe, "pane_body", return_value=(tabs, log)), \
             patch.object(probe, "reply_box", side_effect=lambda app, log: next(reads)), \
             patch.object(probe, "window_frame", return_value=FRAME), patch.object(probe, "real_scroll") as scroll:
            box = probe.scroll_to_reply(Mock(), {"top": 60, "bottom": 273})
        self.assertEqual(box["top"], 600)
        self.assertEqual([c.args[3] for c in scroll.call_args_list], [-2, -2])

    def test_the_lead_reply_is_waited_for_in_the_host_transcript(self):
        scratch = probe.Scratch()
        self.addCleanup(scratch.close)
        host = probe.Host(scratch)
        host.db.parent.mkdir(parents=True)
        with sqlite3.connect(host.db) as conn:
            conn.execute("CREATE TABLE agents (id TEXT, name TEXT)")
            conn.execute("CREATE TABLE messages (from_agent TEXT, to_kind TEXT, parts TEXT)")
            conn.execute("INSERT INTO agents VALUES ('a1', 'Manager'), ('a2', 'Researcher')")
            conn.execute("INSERT INTO messages VALUES ('a2', 'human', ?)", (json.dumps([{"text": probe.Held.ASKED}]),))
        self.assertFalse(host.said("Manager", probe.Held.ASKED))
        with sqlite3.connect(host.db) as conn:
            conn.execute("INSERT INTO messages VALUES ('a1', 'agent', ?)", (json.dumps([{"text": probe.Held.ASKED}]),))
        self.assertFalse(host.said("Manager", probe.Held.ASKED))
        with sqlite3.connect(host.db) as conn:
            conn.execute("INSERT INTO messages VALUES ('a1', 'human', ?)", (json.dumps([{"text": probe.Held.ASKED}]),))
        self.assertTrue(host.said("Manager", probe.Held.ASKED))

    def test_a_row_between_the_tabs_and_the_log_top_is_scrolled_into_the_log(self):
        tabs, log = page_box(260, 12, 90, 32), page_box(248, 273, 652, 395)
        rows = iter([page_box(300, 200, 90, 24)] * 2 + [page_box(300, 400, 90, 24)] * 2)
        with patch.object(probe, "pane_body", return_value=(tabs, log)), \
             patch.object(probe, "held_still", side_effect=lambda what, read: read()), \
             patch.object(probe, "window_frame", return_value=FRAME), patch.object(probe, "real_scroll") as scroll:
            self.assertEqual(probe.into_view(Mock(), lambda: next(rows), "scrolling to the reply")["top"], 400)
        self.assertEqual([c.args[3] for c in scroll.call_args_list], [2])

    def widths(self, viewport, sidebar, log):
        boxes = {"navigation": {**sidebar, "viewport": {"width": viewport, "height": 820}}, "log": log,
                 "button": page_box(sidebar["right"] + 12, 23, 90, 32)}
        app = Mock(client=Mock(page=Mock(side_effect=lambda window, do, role=None, name=None: boxes[role])))
        return probe.column_widths(app)

    def test_the_content_box_is_where_the_capped_log_is_centered_out_to_the_viewport_edge(self):
        self.assertEqual(self.widths(987, page_box(0, 0, 247, 820), page_box(249.5, 273, 736, 395)),
                         {"outer": 740, "content": 739})
        self.assertEqual(self.widths(988, page_box(0, 0, 247, 820), page_box(250, 273, 736, 395)),
                         {"outer": 741, "content": 740})
        self.assertEqual(self.widths(900, page_box(0, 0, 211, 820), page_box(212, 273, 688, 395)),
                         {"outer": 689, "content": 688})

    def form(self, width, read, form):
        record = probe.Record("taskmap", 1, [])
        with patch.object(probe, "window_frame", return_value=FRAME), \
             patch.object(probe, "held_still", side_effect=lambda what, read: read()), \
             patch.object(probe, "placed_for_pane") as place, patch.object(probe, "open_map"), \
             patch.object(probe, "column_widths", side_effect=[{"outer": 1033, "content": 1032}, read]), \
             patch.object(probe, "map_shape", return_value={"form": form}):
            probe.form_at_width(record, Mock(), width, 820)
        return record, place.call_args.args[1]

    def test_the_window_is_sized_so_the_content_box_is_exactly_the_width_where_the_form_changes(self):
        record, size = self.form(740, {"outer": 741, "content": 740}, "graph")
        self.assertEqual(size, (988, 820))
        self.assertTrue(record.passed, record.steps)
        self.assertEqual(record.steps[-1]["detail"], {"outer": 741, "content": 740})
        record, size = self.form(739, {"outer": 740, "content": 739}, "list")
        self.assertEqual(size, (987, 820))
        self.assertTrue(record.passed, record.steps)
        self.assertEqual(record.steps[-1]["detail"], {"outer": 740, "content": 739})
        self.assertFalse(self.form(740, {"outer": 740, "content": 739}, "list")[0].passed)
        self.assertFalse(self.form(740, {"outer": 741, "content": 740}, "list")[0].passed)
        self.assertFalse(self.form(740, {"outer": 742, "content": 741}, "graph")[0].passed)

    def test_the_share_is_the_map_own_box_over_the_pane_body_from_the_tabs_to_the_viewport_bottom(self):
        tabs, log = page_box(260, 23, 90, 32), page_box(248, 273, 1032, 395)
        self.assertAlmostEqual(probe.map_share(tabs, {"top": 60, "bottom": 273}, log), 213 / 765)
        self.assertLessEqual(probe.map_share(tabs, {"top": 60, "bottom": 273}, log), probe.MAP_SHARE)
        self.assertGreater(probe.map_share(tabs, {"top": 52, "bottom": 290}, log), probe.MAP_SHARE)

    def test_the_map_box_is_the_one_task_map_region_cut_at_the_viewport(self):
        log = page_box(248, 260, 1032, 500)
        for found, wanted in (([{"x": 348, "y": 152, "width": 900, "height": 204}], {"top": 52, "bottom": 256}),
                              ([{"x": 348, "y": 152, "width": 900, "height": 2000}], {"top": 52, "bottom": 820}),
                              ([], None),
                              ([{"x": 348, "y": 152, "width": 900, "height": 204}] * 2, None)):
            with self.subTest(found=len(found)), patch.object(probe, "window_frame", return_value=FRAME), \
                 patch.object(probe, "helper", return_value=found) as helper:
                self.assertEqual(probe.map_box(Mock(pid=42), log), wanted)
            self.assertEqual(helper.call_args.args, ("find", "42", "AXGroup", "Task map"))

    def test_colleagues_beside_the_lead_are_a_graph_and_below_it_a_list(self):
        lead = page_box(300, 200, 90, 24)
        self.assertEqual(probe.map_form(lead, [page_box(620, 180, 100, 24), page_box(620, 260, 90, 24)]), "graph")
        self.assertEqual(probe.map_form(lead, [page_box(300, 260, 100, 24), page_box(300, 330, 90, 24)]), "list")
        self.assertIsNone(probe.map_form(lead, [page_box(620, 180, 100, 24), page_box(300, 330, 90, 24)]))
        self.assertIsNone(probe.map_form(lead, []))

    def test_colleagues_that_do_not_share_a_left_edge_or_start_below_the_root_are_no_form(self):
        lead = page_box(300, 200, 90, 24)
        self.assertIsNone(probe.map_form(lead, [page_box(620, 180, 100, 24), page_box(700, 260, 90, 24)]))
        self.assertIsNone(probe.map_form(lead, [page_box(300, 260, 100, 24), page_box(340, 330, 90, 24)]))
        self.assertIsNone(probe.map_form(lead, [page_box(620, 240, 100, 24), page_box(620, 300, 90, 24)]))

    LINE = "Hand-off done, 2 of 2 answered: Manager → Researcher, Critic · 2m. Done: offer A is cheaper."

    def toggled(self, before, after, focus, keeps_focus, collab=0, name=LINE):
        record = probe.Record("taskmap", 1, [])
        nodes = dict(before)

        def counted(app, role, wanted):
            return collab if role == "heading" else nodes[wanted]

        with patch.object(probe, "summary_name", return_value=name), \
             patch.object(probe, "count", side_effect=counted), \
             patch.object(probe, "focus_in", return_value=focus), \
             patch.object(probe, "wait_quietly", side_effect=lambda check, _: check() or None):
            probe.toggles(record, Mock(), "Return on the line", lambda: nodes.update(after), keeps_focus)
        return record

    def test_a_fold_that_leaves_a_node_shown_or_an_unfold_that_brings_one_back_missing_fails(self):
        hidden = {"Manager": 0, "Researcher": 0, "Critic": 0}
        shown = {"Manager": 1, "Researcher": 1, "Critic": 1}
        line = {"role": "button", "name": self.LINE}
        self.assertTrue(self.toggled(shown, hidden, line, True).passed)
        self.assertTrue(self.toggled(hidden, shown, line, True).passed)
        self.assertFalse(self.toggled(shown, {**hidden, "Critic": 1}, line, True).passed)
        self.assertFalse(self.toggled(hidden, {**shown, "Researcher": 0}, line, True).passed)

    def test_a_line_that_opens_the_pane_or_loses_its_settled_name_does_not_count_as_folding_in_place(self):
        hidden = {"Manager": 0, "Researcher": 0, "Critic": 0}
        shown = {"Manager": 1, "Researcher": 1, "Critic": 1}
        line = {"role": "button", "name": self.LINE}
        record = self.toggled(hidden, shown, line, True, collab=1)
        self.assertFalse(record.passed)
        self.assertTrue(record.steps[-1]["detail"]["collaboration"])
        self.assertFalse(self.toggled(hidden, shown, line, True, name="Hand-off completeShow map").passed)

    def test_return_that_moves_focus_off_the_line_fails_and_a_click_need_not_keep_it(self):
        hidden = {"Manager": 0, "Researcher": 0, "Critic": 0}
        shown = {"Manager": 1, "Researcher": 1, "Critic": 1}
        send = {"role": "button", "name": "Send"}
        record = self.toggled(shown, hidden, send, True)
        self.assertFalse(record.passed)
        self.assertEqual(record.steps[-1]["detail"]["focus"], send)
        self.assertTrue(self.toggled(shown, hidden, send, False).passed)

    def opened(self, shown, focus):
        record = probe.Record("taskmap", 1, [])
        with patch.object(probe, "count", side_effect=lambda app, role, name: int(shown and role == "heading")), \
             patch.object(probe, "focus_in", return_value=focus), \
             patch.object(probe, "wait_quietly", side_effect=lambda check, _: check() or None):
            probe.opens_collab(record, Mock(), "a real click on the line", lambda: None)
        return record

    def test_at_full_width_the_line_counts_only_when_the_pane_opens_with_the_focus_on_its_heading(self):
        heading = {"role": "heading", "name": "Collaboration"}
        self.assertTrue(self.opened(True, heading).passed)
        self.assertFalse(self.opened(False, heading).passed)
        self.assertFalse(self.opened(True, {"role": "button", "name": self.LINE}).passed)

    def test_the_settled_line_is_found_by_its_state_and_focus_on_it_is_read_by_name(self):
        self.assertTrue(probe.on_strip({"role": "button", "name": self.LINE}))
        self.assertFalse(probe.on_strip({"role": "button", "name": "Hand-off completeShow map"}))
        self.assertFalse(probe.on_strip({"role": "heading", "name": self.LINE}))
        self.assertFalse(any(word in self.LINE for word in probe.OLD_COPY))

    def test_scrolling_heads_toward_a_row_until_it_is_inside_the_body(self):
        self.assertEqual(probe.scroll_lines(page_box(0, 700, 10, 30), 56, 560), -2)
        self.assertEqual(probe.scroll_lines(page_box(0, 20, 10, 30), 56, 560), 2)
        self.assertEqual(probe.scroll_lines(page_box(0, 300, 10, 30), 56, 560), 0)

    def test_the_window_is_placed_to_keep_the_tab_row_and_the_log_from_top_to_bottom_clear(self):
        tabs, log = page_box(260, 12, 90, 32), page_box(248, 180, 652, 380)
        self.assertEqual(probe.pane_points(tabs, log), [("the Conversation tab", 305.0, 28.0),
                                                        ("the top of the pane body", 574.0, 52),
                                                        ("the middle of the log", 574.0, 370.0),
                                                        ("the bottom of the log", 574.0, 552)])
        with patch.object(probe, "sized") as sized, patch.object(probe, "pane_body", return_value=(tabs, log)), \
             patch.object(probe, "held_still", side_effect=lambda what, read: read()), \
             patch.object(probe, "placed", return_value=FRAME) as place:
            self.assertEqual(probe.placed_for_pane(Mock(), probe.COMPACT), FRAME)
        self.assertEqual(sized.call_args.args[1], probe.COMPACT)
        self.assertEqual(place.call_args.args[1], probe.pane_points(tabs, log))

    def test_the_settled_summary_and_every_node_shown_are_kept_clear_after_the_hand_off_settles(self):
        boxes = {self.LINE: page_box(260, 400, 600, 40),
                 "Manager": page_box(300, 460, 90, 24), "Researcher": page_box(620, 460, 100, 24)}
        app = Mock(client=Mock(page=Mock(side_effect=lambda window, do, role=None, name=None: (
            {"names": list(boxes), "count": int(name in boxes)} if do == "find" else boxes[name]))))
        self.assertEqual(probe.settled_points(app), [("the hand-off summary", 560.0, 420.0),
                                                     ("Manager's node", 345.0, 472.0),
                                                     ("Researcher's node", 670.0, 472.0)])

    def test_the_lead_hands_off_to_both_colleagues_whose_replies_wait_for_release(self):
        scratch = probe.Scratch()
        self.addCleanup(scratch.close)
        held = probe.Held(scratch)
        lead = [{"role": "system", "content": "You are Manager."}, {"role": "user", "content": "PROBE-MAP: go"}]
        call = held.answer(lead)[0]["choices"][0]["delta"]["tool_calls"][0]["function"]
        self.assertEqual((call["name"], json.loads(call["arguments"])["to"]), ("send_message", ["Researcher", "Critic"]))
        self.assertEqual(held.answer(lead + [{"role": "tool", "content": "sent"}])[0]["choices"][0]["delta"]["content"],
                         "Asked them.")
        reply = []
        colleague = threading.Thread(target=lambda: reply.append(held.answer(
            [{"role": "system", "content": "You are Researcher."}, {"role": "user", "content": "terms"}])))
        colleague.start()
        colleague.join(0.2)
        self.assertEqual(reply, [])
        held.release.set()
        colleague.join(2)
        self.assertEqual(reply[0][0]["choices"][0]["delta"]["content"], probe.Held.DONE)

    def test_tab_stops_once_focus_is_where_it_was_wanted_and_gives_up_after_its_bound(self):
        order = iter([{"name": "Send"}, {"name": "Hand-off"}])
        with patch.object(probe, "focus_in", side_effect=lambda app: next(order)), \
             patch.object(probe, "real_key") as key, patch.object(probe, "wait_quietly"):
            self.assertEqual(probe.tab_to(Mock(), lambda f: f["name"] == "Hand-off"), {"name": "Hand-off"})
        self.assertEqual(key.call_count, 1)
        with patch.object(probe, "focus_in", return_value={"name": "Send"}), \
             patch.object(probe, "real_key") as key, patch.object(probe, "wait_quietly"):
            self.assertIsNone(probe.tab_to(Mock(), lambda f: False, most=5))
        self.assertEqual(key.call_count, 5)

    def test_a_row_below_the_body_is_scrolled_to_and_a_hidden_one_is_not_reachable(self):
        tabs, log = page_box(260, 12, 90, 32), page_box(248, 180, 652, 380)
        rows = [page_box(300, 700, 90, 24)] * 2 + [page_box(300, 400, 90, 24)] * 2
        reads = iter(rows)
        with patch.object(probe, "pane_body", return_value=(tabs, log)), \
             patch.object(probe, "held_still", side_effect=lambda what, read: read()), \
             patch.object(probe, "window_frame", return_value=FRAME), patch.object(probe, "real_scroll") as scroll:
            self.assertEqual(probe.into_view(Mock(), lambda: next(reads), "scrolling to Critic"), rows[-1])
            self.assertEqual([c.args[1:4] for c in scroll.call_args_list], [(674.0, 470.0, -2)])
            scroll.reset_mock()
            self.assertIsNone(probe.into_view(Mock(), lambda: None, "scrolling to Critic"))
            scroll.assert_not_called()


class TrayTests(unittest.TestCase):
    WAITING = {"amber": 47, "sides": 40, "outlined": 38, "eye": 4,
               "help": "Guaca · Researcher is waiting on you · 120 tokens this session", "title": "1"}
    CLEAR = {"amber": 0, "sides": 0, "outlined": 0, "eye": 0, "help": "Guaca · 1 agent working", "title": ""}

    def states(self, **changes):
        return {"idle": self.CLEAR, "waiting": self.WAITING, "held": self.CLEAR, "heldPending": 1,
                "undone": self.WAITING, **changes}

    def test_an_amber_glyph_with_its_eye_but_no_outline_is_a_fault(self):
        eye_only = {**self.WAITING, "outlined": 6}
        self.assertFalse(probe.waiting_glyph(eye_only))
        self.assertEqual(probe.tray_faults(self.states(waiting=eye_only)),
                         ["waiting: a dark outline meets the amber on 6 of 40 sides"])

    def test_an_outlined_glyph_without_its_eye_is_a_fault(self):
        self.assertEqual(probe.tray_faults(self.states(undone={**self.WAITING, "eye": 0})),
                         ["undone: the amber glyph has 0 dark eye pixels"])

    def test_amber_with_nothing_waiting_or_a_wrong_count_is_a_fault(self):
        self.assertEqual(probe.tray_faults(self.states(idle={**self.CLEAR, "amber": 30})),
                         ["with nothing waiting the glyph shows 30 amber pixels"])
        self.assertEqual(probe.tray_faults(self.states(waiting={**self.WAITING, "title": "2"})),
                         ["waiting: the count beside the glyph reads '2'"])

    def test_a_glyph_still_amber_while_the_answer_is_held_is_a_fault(self):
        faults = probe.tray_faults(self.states(held=self.WAITING))
        self.assertEqual(len(faults), 1)
        self.assertTrue(faults[0].startswith("while the answer is held the glyph shows 47 amber pixels"), faults)

    def test_a_held_read_taken_after_the_answer_was_sent_is_a_fault(self):
        self.assertEqual(probe.tray_faults(self.states(heldPending=0)),
                         ["the held answer was read with 0 questions on the host, not one held"])

    def test_undo_that_brings_back_neither_glyph_nor_tooltip_is_a_fault(self):
        self.assertEqual(probe.tray_faults(self.states(undone=self.CLEAR)),
                         ["undone: the glyph shows 0 amber pixels while a question waits",
                          "undone: the tooltip reads 'Guaca · 1 agent working'",
                          "undone: the count beside the glyph reads ''"])

    def test_the_poll_waits_for_the_tooltip_as_well_as_the_glyph(self):
        self.assertFalse(probe.tray_shows({**self.WAITING, "help": "Guaca · 1 agent working"}, True))
        self.assertTrue(probe.tray_shows(self.WAITING, True))
        self.assertFalse(probe.tray_shows({**self.CLEAR, "help": self.WAITING["help"]}, False))
        self.assertTrue(probe.tray_shows(self.CLEAR, False))

    def test_the_whole_round_trip_has_no_fault(self):
        self.assertEqual(probe.tray_faults(self.states()), [])


class ConnectTests(unittest.TestCase):
    def test_connect_waits_for_the_reloaded_page_to_show_the_workspace(self):
        documents = iter([1, 1, 1, 2, 2])
        shown = iter([0, 1])
        calls = []

        def page(window, do, **call):
            calls.append(do)
            if do == "ready":
                return {"loaded": "complete", "since": next(documents)}
            if do == "view":
                return {"agents": list(probe.AGENTS)}
            if do == "find":
                return {"count": next(shown)}
            return None

        app = Mock(client=Mock(page=Mock(side_effect=page)))
        probe.connect(app, Mock(origin="http://127.0.0.1:1", token="t"))
        self.assertEqual(calls, ["ready", "ready", "attach", "ready", "ready", "view", "find", "ready", "view", "find"])


class StandInTests(unittest.TestCase):
    def test_the_stand_in_keeps_the_answer_it_was_given(self):
        scratch = probe.Scratch()
        self.addCleanup(scratch.close)
        stand_in = probe.StandIn(scratch)
        asked = {"role": "user", "content": f"{probe.StandIn.ASK}: ask me something"}
        self.assertEqual(stand_in.answers, [])
        stand_in.answer([asked])
        self.assertEqual(stand_in.answers, [])
        stand_in.answer([asked, {"role": "assistant", "content": ""}, {"role": "tool", "content": "Second"}])
        self.assertEqual(stand_in.answers, ["Second"])
        stand_in.answer([{"role": "user", "content": "carry on"}])
        self.assertEqual(stand_in.answers, ["Second"])


class UnifiedLogTests(unittest.TestCase):
    PRESENTED = 'Presenting <NotificationRecord app:"b" ident:"{}"> as banner'

    def log(self, streamed: list[str], missed: list[str]) -> "probe.UnifiedLog":
        scratch = probe.Scratch()
        self.addCleanup(scratch.close)
        log = object.__new__(probe.UnifiedLog)
        log.path = scratch.root / "unified.log"
        log.path.write_text("".join(json.dumps({"eventMessage": m}) + "\n" for m in streamed))
        log.missed = list(missed)
        log.stored_at = time.monotonic()
        return log

    def test_a_banner_the_stream_drops_is_found_in_the_stored_log_well_before_the_wait_runs_out(self):
        first, question = self.PRESENTED.format("A"), self.PRESENTED.format("B")
        log = self.log([first], [])
        started = time.monotonic()
        with patch.object(probe, "STORED_EVERY", 0.5), \
             patch.object(probe.UnifiedLog, "persisted", return_value=[first, question]):
            self.assertTrue(log.reaches("the question", probe.banner("b"), 2, 5))
        self.assertLess(time.monotonic() - started, 2)

    def test_a_banner_the_stream_missed_but_the_record_kept_counts_toward_the_next_one(self):
        first, question = self.PRESENTED.format("A"), self.PRESENTED.format("B")
        log = self.log([question], [first])
        with patch.object(probe.UnifiedLog, "persisted", side_effect=AssertionError("read the record again")):
            self.assertTrue(log.reaches("the question", probe.banner("b"), 2, 0))

    def test_a_stored_log_that_cannot_be_read_mid_wait_leaves_the_stream_to_answer(self):
        first = self.PRESENTED.format("A")
        log = self.log([first], [])
        log.stored_at = time.monotonic() - probe.STORED_EVERY
        with patch.object(probe.UnifiedLog, "persisted", side_effect=probe.Failed("unknown: the log could not be read back")):
            self.assertEqual(log.seen(probe.banner("b")), [first])

    def test_the_stored_log_is_read_at_most_once_an_interval_counted_from_the_end_of_the_last_read(self):
        log = self.log([], [])
        clock = [100.0]
        reads = []

        def slow() -> list[str]:
            reads.append(clock[0])
            clock[0] += 3
            return []

        log.stored_at = clock[0] - 1
        with patch.object(probe, "STORED_EVERY", 1.0), patch.object(probe.time, "monotonic", lambda: clock[0]), \
             patch.object(probe.UnifiedLog, "persisted", side_effect=slow):
            log.seen(probe.banner("b"))
            log.seen(probe.banner("b"))
            clock[0] += 1.1
            log.seen(probe.banner("b"))
        self.assertEqual(reads, [100.0, 104.1])

    def test_a_banner_the_stream_drops_is_found_while_waiting_for_it_too(self):
        first = self.PRESENTED.format("A")
        log = self.log([], [])
        started = time.monotonic()
        with patch.object(probe, "STORED_EVERY", 0.5), patch.object(probe.UnifiedLog, "persisted", return_value=[first]):
            self.assertEqual(log.wait_for("the delivery", probe.banner("b"), 5), first)
        self.assertLess(time.monotonic() - started, 2)

    def test_a_missed_line_the_stream_later_shows_is_counted_once(self):
        first = self.PRESENTED.format("A")
        self.assertEqual(self.log([first], [first]).matching(probe.banner("b")), [first])


class OrderTests(unittest.TestCase):
    def test_names_come_back_in_the_order_the_text_shows_them_and_missing_ones_are_left_out(self):
        self.assertEqual(probe.in_order("Group Critic, Idle Manager, Working Scribe, Idle", probe.AGENTS),
                         ["Critic", "Manager", "Scribe"])


class CrowdedSettingsTests(unittest.TestCase):
    def laid(self, list_height=640, banner_x=530, width=900, banners=1, nav_bottom=690.5):
        return {"window": {"x": 320, "y": 65, "width": width, "height": 700, "layer": 0},
                "sections": [{"x": 330, "y": 110, "width": 186, "height": list_height}],
                "nav": {"top": 45.5, "bottom": nav_bottom, "viewport": {"width": width, "height": 700}},
                "tabs": {name: [{"x": 338, "y": 120 + 40 * i, "width": 170, "height": 32}]
                         for i, name in enumerate(probe.SETTINGS_SECTIONS)},
                "banner": [{"x": banner_x, "y": 110, "width": 400, "height": 20}] * banners}

    def test_a_banner_over_the_section_list_is_a_fault(self):
        self.assertEqual(probe.crowded_faults("dark", self.laid(banner_x=340)),
                         ["dark: the no-key banner starts at 340, over the section list ending at 516"])

    def test_a_section_cut_off_by_a_shorter_list_is_a_fault(self):
        faults = probe.crowded_faults("light", self.laid(list_height=500))
        self.assertIn("light: About is cut off by the section list", faults)
        self.assertNotIn("light: General is cut off by the section list", faults)

    def test_a_window_that_kept_its_size_or_a_missing_banner_fails_instead_of_passing(self):
        self.assertEqual(probe.crowded_faults("light", self.laid(width=1280)), ["light: the window is 1280 by 700"])
        self.assertEqual(probe.crowded_faults("light", self.laid(banners=0)),
                         ["light: 1 section lists and 0 no-key banners on screen"])

    def test_a_list_that_ends_at_the_window_bottom_is_no_fault_though_its_rounded_frame_ends_past_it(self):
        self.assertEqual(probe.crowded_faults("dark", self.laid(list_height=656, nav_bottom=700)), [])

    def test_a_list_that_runs_past_the_window_bottom_is_a_fault(self):
        self.assertIn("light: the section list ends 2 pt below the window",
                      probe.crowded_faults("light", self.laid(nav_bottom=702)))

    def test_every_section_in_the_list_with_the_banner_beside_it_has_no_fault(self):
        self.assertEqual(probe.crowded_faults("dark", self.laid()), [])


class BannerPressTests(unittest.TestCase):
    SCREEN = {"x": 0, "y": 0, "width": 1920, "height": 1080}

    def press(self, frames, refuse=False, how="press-group", absent=0):
        calls = []
        placed = iter(frames)

        def helper(*args):
            calls.append(args[0])
            if args[0] == "group-frame":
                return {"frame": {**next(placed), "name": "x"}, "screen": self.SCREEN}
            if calls.count(args[0]) <= absent:
                raise probe.Failed("nothing on screen names Guaca Probe")
            if refuse:
                raise probe.Failed("the press was refused (AXError -25204)")
            return {"pressed": "banner"}

        def polls(what, check, *_, **__):
            for _ in frames:
                value = check()
                if value:
                    return value
            raise probe.Failed(what)

        with patch.object(probe, "helper", side_effect=helper), \
             patch.object(probe, "notification_center", return_value=7), \
             patch.object(probe, "wait_until", side_effect=polls):
            try:
                return probe.press_when_shown("clicking the banner", how, "Guaca probe"), calls
            except probe.Failed as why:
                return why, calls

    def test_a_banner_still_sliding_in_is_never_pressed(self):
        sliding = [{"x": 2100 - 60 * n, "y": 142, "width": 344, "height": 74} for n in range(4)]
        result, calls = self.press(sliding)
        self.assertIsInstance(result, probe.Failed)
        self.assertNotIn("press-group", calls)

    def test_a_banner_moving_on_screen_is_never_pressed(self):
        moving = [{"x": 1560 - 60 * n, "y": 142, "width": 344, "height": 74} for n in range(4)]
        result, calls = self.press(moving)
        self.assertIsInstance(result, probe.Failed)
        self.assertNotIn("press-group", calls)

    def test_a_banner_half_off_screen_is_never_pressed_even_when_still(self):
        result, calls = self.press([{"x": 1786, "y": 142, "width": 344, "height": 74}] * 3)
        self.assertIsInstance(result, probe.Failed)
        self.assertNotIn("press-group", calls)

    def test_a_prompt_not_yet_on_screen_is_looked_for_again(self):
        result, calls = self.press([{}] * 4, how="press", absent=2)
        self.assertEqual(result, {"pressed": "banner"})
        self.assertEqual(calls, ["press", "press", "press"])

    def test_a_press_that_fails_is_never_repeated(self):
        still = {"x": 1560, "y": 142, "width": 344, "height": 74}
        result, calls = self.press([still] * 4, refuse=True)
        self.assertIsInstance(result, probe.Failed)
        self.assertEqual(calls.count("press-group"), 1)

    def test_a_settled_banner_is_pressed_once(self):
        moving = {"x": 1700, "y": 142, "width": 344, "height": 74}
        still = {"x": 1560, "y": 142, "width": 344, "height": 74}
        result, calls = self.press([moving, still, still, still])
        self.assertEqual(result, {"pressed": "banner"})
        self.assertEqual(calls.count("press-group"), 1)


if __name__ == "__main__":
    unittest.main()
