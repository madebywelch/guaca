#!/usr/bin/env python3
from __future__ import annotations

import base64
import fcntl
import json
import os
import re
import select
import signal
import subprocess
import sys
import tempfile
import termios
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, call, patch
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import prove

REPO = HERE.parent.parent
SCRIPT = HERE / "space.sh"
FLY_TOKEN = "fly-test-token-" + "9" * 24
GOOD = "ghcr.io/madebywelch/guaca/guacad@sha256:" + "a" * 64
NEWER = "ghcr.io/madebywelch/guaca/guacad@sha256:" + "b" * 64
BROKEN = "ghcr.io/madebywelch/guaca/guacad@sha256:" + "d" * 64
BROWSER = "registry.fly.io/test-space-browser@sha256:" + "e" * 64
BROWSER_NEWER = "registry.fly.io/test-space-browser@sha256:" + "f" * 64
BUILDS = {GOOD: ("0.5.1", "1111111"), NEWER: ("0.5.2", "2222222"), BROKEN: ("0.5.2", "3333333")}
HEX64 = re.compile(r"(?<!sha256:)\b[0-9a-f]{64}\b")


class Fly:

    def __init__(self) -> None:
        self.orgs = ["personal"]
        self.apps: dict[str, dict] = {}
        self.foreign: set[str] = set()
        self.calls: list[dict] = []
        self.refuse: dict[tuple[str, str], tuple[int, str]] = {}
        self.snapshot_pending = False
        self.wake_during_snapshot = False
        self.snapshot_requests: list[tuple[int, str]] = []
        self.ids = 0
        fly = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_: object) -> None:
                pass

            def _answer(self, method: str) -> None:
                length = int(self.headers.get("content-length") or 0)
                raw = self.rfile.read(length) if length else b""
                body = json.loads(raw) if raw else None
                url = urlparse(self.path)
                fly.calls.append({"method": method, "path": url.path, "query": parse_qs(url.query), "body": body,
                                  "auth": self.headers.get("authorization", "")})
                status, answer = fly.route(method, url.path, parse_qs(url.query), body,
                                           self.headers.get("authorization", ""),
                                           self.headers.get("fly-machine-lease-nonce", ""))
                data = json.dumps(answer).encode() if answer is not None else b""
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:
                self._answer("GET")

            def do_POST(self) -> None:
                self._answer("POST")

            def do_DELETE(self) -> None:
                self._answer("DELETE")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.server.handle_error = lambda *_: None
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def next_id(self, prefix: str) -> str:
        self.ids += 1
        return f"{prefix}{self.ids:04d}"

    def route(self, method: str, path: str, query: dict, body: dict | None, auth: str,
              nonce: str) -> tuple[int, object]:
        if path.startswith("/space/"):
            return self.health(path.split("/")[2], path)
        if auth != f"Bearer {FLY_TOKEN}":
            return 401, {"error": "token invalid"}
        if (method, path) in self.refuse:
            status, said = self.refuse[(method, path)]
            return status, {"error": said}
        parts = path.strip("/").split("/")
        if path == "/v1/tokens/current":
            return 200, {"tokens": [{"org_slug": org, "token_id": f"t{n}"} for n, org in enumerate(self.orgs)]}
        if path == "/graphql":
            return 200, {"data": {"organizations": {"nodes": [{"slug": org} for org in self.orgs]}}}
        if path == "/v1/apps" and method == "GET":
            org = query.get("org_slug", [""])[0]
            return 200, {"apps": [{"name": n, "network": a["network"]} for n, a in self.apps.items() if a["org"] == org]}
        if len(parts) > 2 and parts[1] == "apps" and parts[2] in self.foreign:
            return 403, {"error": "unauthorized"}
        if path == "/v1/apps" and method == "POST":
            if body["name"] in self.apps or body["name"] in self.foreign:
                return 422, {"error": "Name has already been taken"}
            self.apps[body["name"]] = {"org": body["org_slug"], "network": body.get("network", ""), "ips": [],
                                       "secrets": {}, "secret_writes": 0, "volumes": {}, "machines": {}}
            return 201, {"id": "app1", "created_at": 0}
        app = self.apps.get(parts[2]) if len(parts) > 2 else None
        if app is None:
            return 404, {"error": "app not found"}
        name = parts[2]
        rest = parts[3:]
        if not rest:
            if method == "DELETE":
                del self.apps[name]
                return 202, None
            return 200, {"name": name, "organization": {"slug": app["org"]}, "status": "deployed"}
        if rest == ["ip_assignments"]:
            if method == "POST" and body["type"] == "private_v6":
                ip = {"ip": "fdaa:0:1:0:1::2", "shared": False, "egress": False,
                      "network": {"name": body.get("network", ""), "org_slug": app["org"]}}
                app["ips"].append(ip)
                return 200, ip
            if method == "POST":
                ip = {"ip": "66.241.125.1" if body["type"] == "shared_v4" else "2a09:8280:1::1",
                      "shared": body["type"] == "shared_v4", "egress": False}
                app["ips"].append(ip)
                return 200, ip
            return 200, {"ips": app["ips"]}
        if rest == ["secrets"]:
            if method == "POST":
                app["secrets"].update(body["values"])
                app["secret_writes"] += 1
                return 200, {"version": app["secret_writes"], "secrets": [{"name": k} for k in body["values"]]}
            return 200, {"secrets": [{"name": k, "digest": "x"} for k in app["secrets"]]}
        if rest[0] == "volumes":
            if len(rest) == 1 and method == "POST":
                vid = self.next_id("vol_")
                app["volumes"][vid] = {"id": vid, "name": body["name"], "region": body["region"],
                                       "size_gb": body["size_gb"], "state": "created", "type": "local",
                                       "from": body.get("snapshot_id"), "snapshots": [],
                                       "blocks": 2560000, "blocks_free": 2500000, "block_size": 4096}
                return 200, self.volume(app, vid)
            if len(rest) == 1:
                return 200, [self.volume(app, v) for v in app["volumes"]]
            volume = app["volumes"].get(rest[1])
            if volume is None:
                return 404, {"error": "volume not found"}
            if rest[2:] == ["snapshots"]:
                if method == "POST":
                    state = "in_progress" if self.snapshot_pending else "created"
                    volume["snapshots"].append({"id": self.next_id("vs_"), "status": state,
                                                "created_at": f"2026-11-27T00:00:{self.ids:02d}Z", "size": 1})
                    http, _ = self.health(name, f"/space/{name}/health")
                    attached = self.volume(app, rest[1])["attached_machine_id"]
                    if attached:
                        machine = app["machines"][attached]
                        self.snapshot_requests.append((http, machine["state"]))
                        if self.wake_during_snapshot:
                            machine["state"] = "started"
                    return 200, None
                return 200, volume["snapshots"]
            return 200, self.volume(app, rest[1])
        if rest[0] == "machines":
            if len(rest) == 1 and method == "POST":
                mid = self.next_id("m")
                app["machines"][mid] = {"id": mid, "name": body.get("name"), "region": body.get("region"),
                                        "config": body["config"], "state": "started", "version": "v1",
                                        "cordoned": body.get("skip_service_registration", False), "lease": "",
                                        "min_secrets_version": body.get("min_secrets_version")}
                return 200, self.machine(app, mid)
            if len(rest) == 1:
                return 200, [self.machine(app, m) for m in app["machines"]]
            machine = app["machines"].get(rest[1])
            if machine is None:
                return 404, {"error": "machine not found"}
            action = rest[2] if len(rest) > 2 else ""
            if action == "lease" and method == "POST":
                if machine["lease"]:
                    return 409, {"error": "machine already leased"}
                machine["lease"] = self.next_id("lease")
                return 201, {"data": {"nonce": machine["lease"]}}
            if method in ("POST", "DELETE") and machine["lease"] and nonce != machine["lease"]:
                return 409, {"error": "machine already leased"}
            if action == "lease" and method == "DELETE":
                machine["lease"] = ""
                return 200, {"ok": True}
            if action in ("cordon", "uncordon"):
                machine["cordoned"] = action == "cordon"
                return 200, {"ok": True}
            if method == "DELETE":
                del app["machines"][rest[1]]
                return 200, {"ok": True}
            if action == "stop":
                machine["state"] = "stopped"
                return 200, {"ok": True}
            if action == "start":
                if machine["state"] == "replacing":
                    return 412, {"error": "machine is replacing"}
                machine["state"] = "started"
                return 200, {"ok": True}
            if action == "wait":
                want = query.get("state", ["started"])[0]
                return (200, {"ok": True}) if machine["state"] == want else (408, {"error": "timeout"})
            if action == "exec":
                script = body["command"][-1]
                if "curl" in script:
                    return 200, {"stdout": "200", "exit_code": 0}
                return 200, {"stdout": app["secrets"].get("GUACA_TOKEN", "") + "\n", "exit_code": 0}
            if method == "POST" and not action:
                if body.get("current_version") not in (None, machine["version"]):
                    return 412, {"error": "machine version changed"}
                machine["config"] = body["config"]
                machine["cordoned"] = body.get("skip_service_registration", False)
                if machine["state"] == "stopped":
                    machine["state"] = "replacing" if body.get("skip_launch") else "started"
                machine["version"] = "v" + str(int(machine["version"][1:]) + 1)
                return 200, self.machine(app, rest[1])
            answer = self.machine(app, rest[1])
            if machine["state"] == "replacing":
                machine["state"] = "stopped"
            return 200, answer
        return 404, {"error": f"no route {method} {path}"}

    def volume(self, app: dict, vid: str) -> dict:
        volume = {k: v for k, v in app["volumes"][vid].items() if k not in ("snapshots", "from")}
        volume["attached_machine_id"] = next((m["id"] for m in app["machines"].values()
                                              if (m["config"].get("mounts") or [{}])[0].get("volume") == vid), None)
        return volume

    def machine(self, app: dict, mid: str) -> dict:
        machine = app["machines"][mid]
        return {"id": mid, "state": machine["state"], "region": machine["region"], "config": machine["config"],
                "cordoned": machine["cordoned"],
                "version": machine["version"], "image_ref": {"digest": machine["config"]["image"].split("@")[1]},
                "checks": [{"name": "servicecheck-00-http-8787", "status": "passing"}]}

    def health(self, name: str, path: str) -> tuple[int, object]:
        app = self.apps.get(name)
        routed = [m for m in (app or {}).get("machines", {}).values() if not m["cordoned"]]
        for machine in routed:
            if machine["state"] == "stopped" and any(s["autostart"] for s in machine["config"]["services"]):
                machine["state"] = "started"
        running = [m for m in routed if m["state"] == "started"]
        if not running or running[0]["config"]["image"] == BROKEN:
            return 503, {"error": "no machine answers"}
        if path.endswith("/v1/call"):
            return 401, {"err": {"kind": "unauthorized"}}
        version, build = BUILDS[running[0]["config"]["image"]]
        return 200, {"status": "ok", "service": "guacad", "version": version, "build": build}

    def app_calls(self, method: str, suffix: str) -> list[dict]:
        return [c for c in self.calls if c["method"] == method and c["path"].endswith(suffix)]


def signed_feed(scratch: Path, image: str, version: str, commit: str, sign: bool = True) -> tuple[Path, Path]:
    key = scratch / "main.key"
    if not key.exists():
        subprocess.run(["openssl", "genpkey", "-algorithm", "ed25519", "-out", str(key)], check=True)
        der = subprocess.run(["openssl", "pkey", "-in", str(key), "-pubout", "-outform", "DER"],
                             check=True, capture_output=True).stdout
        (scratch / "main-keys.pub").write_text(base64.b64encode(der[-32:]).decode() + "\n")
    manifest = json.dumps({"schema": 1, "channel": "main", "version": version, "commit": commit + "0" * 33,
                           "image": image, "apiGeneration": 1}).encode()
    (scratch / "manifest.json").write_bytes(manifest)
    signature = subprocess.run(["openssl", "pkeyutl", "-sign", "-inkey", str(key), "-rawin", "-in",
                                str(scratch / "manifest.json")], check=True, capture_output=True).stdout
    if not sign:
        signature = bytes(64)
    feed = scratch / f"feed-{commit}.json"
    feed.write_text(json.dumps({"manifest": base64.b64encode(manifest).decode(),
                                "signature": base64.b64encode(signature).decode()}))
    return feed, scratch / "main-keys.pub"


class Run:

    def __init__(self, fly: Fly, scratch: Path) -> None:
        self.fly = fly
        self.scratch = scratch
        self.feed, self.keys = signed_feed(scratch, GOOD, "0.5.1", "1111111")

    def env(self, name: str, **over: str) -> dict:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("FLY_", "GUACA_"))}
        env.update({
            "FLY_API_TOKEN": FLY_TOKEN,
            "FLY_API_HOSTNAME": self.fly.base,
            "FLY_GRAPHQL_URL": self.fly.base + "/graphql",
            "GUACA_SPACE_ORIGIN": f"{self.fly.base}/space/{name}",
            "GUACA_MAIN_FEED": self.feed.as_uri(),
            "GUACA_MAIN_KEYS": str(self.keys),
            "GUACA_SPACE_WAIT": "4",
            "GUACA_SPACE_BROWSER": BROWSER,
        })
        env.update(over)
        return {k: v for k, v in env.items() if v != ""}

    def __call__(self, *args: str, name: str = "test-space", **over: str) -> subprocess.CompletedProcess:
        return subprocess.run(["bash", str(SCRIPT), *args], env=self.env(name, **over), capture_output=True,
                              text=True, timeout=120, stdin=subprocess.DEVNULL, start_new_session=True)

    def on_terminal(self, *args: str, name: str = "test-space", **over: str) -> tuple[int, str, str]:
        leader, follower = os.openpty()

        def own_terminal() -> None:
            os.setsid()
            fcntl.ioctl(follower, termios.TIOCSCTTY, 0)

        proc = subprocess.Popen(["bash", str(SCRIPT), *args], env=self.env(name, **over), stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                preexec_fn=own_terminal, pass_fds=(follower,))
        os.close(follower)
        seen = b""
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            ready, _, _ = select.select([leader], [], [], 0.2)
            if ready:
                try:
                    chunk = os.read(leader, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                seen += chunk
            elif proc.poll() is not None:
                break
        out, err = proc.communicate(timeout=30)
        os.close(leader)
        return proc.returncode, out + err, seen.decode(errors="replace")


FAILED: list[str] = []


def check(what: str, holds: bool, detail: object = "") -> None:
    print(f"{'PASS' if holds else 'FAIL'}  {what}" + (f"  ({detail})" if detail and not holds else ""), flush=True)
    if not holds:
        FAILED.append(what)


def dry_body(text: str, call: str) -> dict:
    lines = text.splitlines()
    start = lines.index(call) + 2
    end = next((n for n in range(start, len(lines)) if not lines[n].startswith("  ")), len(lines))
    return json.loads("\n".join(line[2:] for line in lines[start:end]))


def dry_runs(run: Run) -> None:
    closed = "http://127.0.0.1:9"
    for command in (["create", "dry-space"], ["status", "dry-space"], ["update", "dry-space"],
                    ["invite", "dry-space"], ["destroy", "dry-space", "--confirm", "dry-space"]):
        done = run(*command, "--dry-run", name="dry-space", FLY_API_TOKEN="", FLY_API_HOSTNAME=closed)
        text = done.stdout + done.stderr
        check(f"{command[0]} --dry-run needs no credential and reaches no Fly", done.returncode == 0,
              text[-400:])
        check(f"{command[0]} --dry-run names its Fly calls", f"{closed}/v1/apps/dry-space" in text, text[:300])
        check(f"{command[0]} --dry-run shows no token or secret", not HEX64.search(text) and "****" in text,
              HEX64.findall(text))
    create = run("create", "dry-space", "--dry-run", name="dry-space", FLY_API_TOKEN="", FLY_API_HOSTNAME=closed)
    text = create.stdout
    body = dry_body(text, f"POST {closed}/v1/apps/dry-space/machines")
    config = body["config"]
    check("create pins the image by digest, from the signed feed", config["image"] == GOOD, config["image"])
    check("create asks for its own private network",
          '"network": "dry-space-net"' in text, text[:600])
    check("create makes one 10 GB volume", '"size_gb": 10' in text)
    service = config["services"][0]
    check("the machine is always on, behind HTTPS, with a health check on /health",
          service["autostop"] == "off" and service["min_machines_running"] == 1
          and {"port": 443, "handlers": ["tls", "http"]} in service["ports"]
          and service["checks"][0]["path"] == "/health" and service["internal_port"] == 8787, service)
    check("the machine has the measured size and keeps the zone and the space marker",
          config["guest"]["memory_mb"] == 1024 and config["env"]["TZ"] == "America/New_York"
          and config["env"]["GUACA_SPACE"] == "1" and "GUACA_TOKEN" not in config["env"], config["env"])
    check("the host is told where its browser is", config["env"].get("GUACA_BROWSER") == "dry-space-browser.flycast:9223",
          config["env"])
    browser_app = dry_body(text, f"POST {closed}/v1/apps")
    apps = [dry_body("\n".join(text.splitlines()[n:]), f"POST {closed}/v1/apps")
            for n, line in enumerate(text.splitlines()) if line == f"POST {closed}/v1/apps"]
    check("the browser is an app of its own on the space's private network",
          {"name": "dry-space-browser", "org_slug": "<the one organization the token reaches>",
           "network": "dry-space-net"} in apps and browser_app["name"] == "dry-space", apps)
    address = dry_body(text, f"POST {closed}/v1/apps/dry-space-browser/ip_assignments")
    check("the browser gets a private address on the space's network and asks for no public one",
          address == {"type": "private_v6", "network": "dry-space-net"}
          and text.count(f"POST {closed}/v1/apps/dry-space-browser/ip_assignments") == 1, address)
    machine = dry_body(text, f"POST {closed}/v1/apps/dry-space-browser/machines")["config"]
    service = machine["services"][0]
    check("the browser machine has no volume, the measured size, and the browser image pinned by digest",
          "mounts" not in machine and machine["guest"] == {"cpu_kind": "shared", "cpus": 1, "memory_mb": 512}
          and machine["init"] == {"swap_size_mb": 512}
          and machine["image"] == BROWSER, machine)
    check("Fly stops the browser when idle and starts it on a private request, with no TLS or HTTP in front",
          service["autostop"] == "stop" and service["autostart"] is True and service["min_machines_running"] == 0
          and service["ports"] == [{"port": 9223}] and service["internal_port"] == 9223 and "checks" not in service,
          service)
    check("the browser resolves names through public resolvers, not the private network's",
          machine["dns"]["nameservers"] == ["1.1.1.1", "8.8.8.8"], machine.get("dns"))
    alone = run("create", "dry-space", "--dry-run", "--no-browser", name="dry-space", FLY_API_TOKEN="",
                FLY_API_HOSTNAME=closed)
    alone_config = dry_body(alone.stdout, f"POST {closed}/v1/apps/dry-space/machines")["config"]
    check("--no-browser makes no browser and tells the host of none", alone.returncode == 0
          and "dry-space-browser" not in alone.stdout and "GUACA_BROWSER" not in alone_config["env"],
          alone.stdout[-300:] + alone.stderr)
    misplaced = run("update", "dry-space", "--dry-run", "--no-browser", name="dry-space", FLY_API_TOKEN="")
    check("--no-browser is for create only", misplaced.returncode != 0 and "--no-browser is for create" in misplaced.stderr,
          misplaced.stderr)
    long_name = "a" * 56
    too_long = run("create", long_name, "--dry-run", name=long_name, FLY_API_TOKEN="", FLY_API_HOSTNAME=closed)
    check("a name too long for its browser app is refused before anything, and --no-browser is offered",
          too_long.returncode != 0 and "--no-browser" in too_long.stderr, too_long.stderr)
    tag = run("create", "dry-space", "--dry-run", name="dry-space", FLY_API_TOKEN="",
              GUACA_SPACE_BROWSER="ghcr.io/madebywelch/guaca/browser:latest")
    check("a browser image named by tag is refused", tag.returncode != 0 and "GUACA_SPACE_BROWSER" in tag.stderr,
          tag.stderr)
    zoned = run("create", "dry-space", "--dry-run", "--tz", "Europe/Paris", "--region", "cdg", name="dry-space",
                FLY_API_TOKEN="", FLY_API_HOSTNAME=closed)
    check("--tz and --region reach the machine", '"TZ": "Europe/Paris"' in zoned.stdout
          and '"region": "cdg"' in zoned.stdout, zoned.stdout[-300:])
    unsigned, _ = signed_feed(run.scratch, GOOD, "0.5.1", "4444444", sign=False)
    refused = run("create", "dry-space", "--dry-run", name="dry-space", FLY_API_TOKEN="",
                  GUACA_MAIN_FEED=unsigned.as_uri())
    check("a build that is not signed with Guaca's key is refused",
          refused.returncode != 0 and "not signed" in refused.stderr, refused.stderr)
    first = run("--dry-run", "--region", "cdg", "create", "dry-space", name="dry-space", FLY_API_TOKEN="",
                FLY_API_HOSTNAME=closed)
    check("options may come before the command", first.returncode == 0 and '"region": "cdg"' in first.stdout,
          first.stdout[-300:] + first.stderr)
    tagged = run("update", "dry-space", "ghcr.io/madebywelch/guaca/guacad:latest", "--dry-run", name="dry-space",
                 FLY_API_TOKEN="")
    check("an image named by tag is refused", tagged.returncode != 0 and "digest" in tagged.stderr, tagged.stderr)
    update = run("update", "dry-space", NEWER, "--dry-run", name="dry-space", FLY_API_TOKEN="",
                 FLY_API_HOSTNAME=closed)
    machine = f"{closed}/v1/apps/dry-space/machines/<the machine's id>"
    plan = update.stdout.splitlines()
    steps = [f"POST {machine}/{action}" for action in ("lease", "cordon", "stop", "start", "uncordon")]
    check("update --dry-run shows the lease and wake-up calls in order",
          all(step in plan for step in steps) and sorted(steps, key=plan.index) == steps
          and f"DELETE {machine}/lease" in plan, update.stdout)


def against_fly(run: Run) -> None:
    fly = run.fly

    def routing_restored(mid: str) -> bool:
        base = f"/v1/apps/test-space/machines/{mid}/"
        return [c["path"] for c in fly.calls if c["method"] == "POST"
                and c["path"] in (base + "cordon", base + "uncordon")] == [base + "cordon", base + "uncordon"]

    missing = run("create", "test-space", FLY_API_TOKEN="")
    check("without FLY_API_TOKEN, create says how to get one",
          missing.returncode != 0 and "fly tokens create org" in missing.stderr, missing.stderr)

    fly.orgs = ["personal", "work"]
    several = run("create", "test-space")
    check("a token that reaches several organizations is refused, naming them",
          several.returncode != 0 and "personal, work" in several.stderr and "FLY_ORG" in several.stderr,
          several.stderr)
    check("and nothing was made", not fly.apps)
    chosen = run("create", "test-space", FLY_ORG="work", GUACA_SPACE_WAIT="1")
    check("FLY_ORG picks one of them", chosen.returncode == 0 and fly.apps["test-space"]["org"] == "work",
          chosen.stdout + chosen.stderr)
    del fly.apps["test-space"], fly.apps["test-space-browser"]
    fly.orgs = ["personal"]

    fly.calls.clear()
    first = run("create", "test-space")
    out = first.stdout + first.stderr
    app = fly.apps.get("test-space", {})
    token = app.get("secrets", {}).get("GUACA_TOKEN", "")
    check("create makes the app, a volume and one machine, and the space answers", first.returncode == 0
          and len(app.get("volumes", {})) == 1 and len(app.get("machines", {})) == 1, out)
    check("the app is on a network of its own", app.get("network") == "test-space-net", app.get("network"))
    check("the app gets a shared IPv4 and an IPv6 address", len(app.get("ips", [])) == 2, app.get("ips"))
    browser = fly.apps.get("test-space-browser", {})
    check("create makes the browser app on the space's network, with one machine and no volume",
          browser.get("network") == "test-space-net" and len(browser.get("machines", {})) == 1
          and not browser.get("volumes"), browser.get("network"))
    check("the browser app has one private address on the space's network and no public one",
          [(ip["ip"][:4], ip["network"]["name"]) for ip in browser.get("ips", [])] == [("fdaa", "test-space-net")],
          browser.get("ips"))
    browser_machine = next(iter(browser["machines"].values()))
    check("the browser machine runs the browser image and mounts nothing",
          browser_machine["config"]["image"] == BROWSER and "mounts" not in browser_machine["config"])
    host_machine = next(iter(app["machines"].values()))
    check("the host is told where its browser is",
          host_machine["config"]["env"].get("GUACA_BROWSER") == "test-space-browser.flycast:9223")
    check("the browser holds no token and no secret", not browser.get("secrets")
          and "GUACA_TOKEN" not in json.dumps(browser_machine["config"]))
    check("the token is strong and is a Fly secret, not machine config",
          re.fullmatch(r"[0-9a-f]{64}", token) is not None
          and token not in json.dumps([m["config"] for m in app["machines"].values()]), len(token))
    machine = next(iter(app["machines"].values()))
    services = machine["config"]["services"]
    check("the machine waits for the secret it was given", machine["min_secrets_version"] == 1, machine)
    check("the token is not printed where no terminal is, and create says how to see it",
          token not in out and "space.sh invite test-space" in out, out[-300:])
    check("every Fly call carried the token, and only as a header",
          all(c["auth"] == f"Bearer {FLY_TOKEN}" for c in fly.calls if not c["path"].startswith("/space/")))

    again = run("create", "test-space")
    out = again.stdout + again.stderr
    check("create again succeeds", again.returncode == 0, out)
    check("create again makes no second machine or volume",
          len(app["volumes"]) == 1 and len(app["machines"]) == 1, (app["volumes"].keys(), app["machines"].keys()))
    check("create again keeps the token", app["secrets"]["GUACA_TOKEN"] == token and app["secret_writes"] == 1)
    check("create again makes no second address", len(app["ips"]) == 2, app["ips"])
    check("create again makes no second browser machine or address",
          len(browser["machines"]) == 1 and len(browser["ips"]) == 1, (browser["machines"].keys(), browser["ips"]))
    check("create again prints no token", token not in out)

    code, said, screen = run.on_terminal("invite", "test-space")
    check("invite shows the invitation on the terminal", code == 0
          and f"/space/test-space/#token={token}" in screen, (code, said[-200:]))
    check("and nowhere else", token not in said)

    status = run("status", "test-space")
    out = status.stdout
    check("status names the machine state, image digest, health and volume fill", status.returncode == 0
          and "started" in out and "a" * 64 in out and "ok, Guaca 0.5.1 at 1111111" in out
          and "10 GB" in out and "% full" in out and "a wrong token is refused" in out
          and "own token admits a call" in out, out)
    check("status shows the browser machine, its size, that it is private, and that the host knows of it",
          f"Browser  {browser_machine['id']}" in out and "512 MB" in out
          and "private only, at test-space-browser.flycast:9223, on test-space-net" in out
          and "knows where its browser is" in out, out)
    check("status prints no token", token not in out + status.stderr)

    login = run.scratch / "flyctl-login"
    login.mkdir()
    (login / "fly").write_text(f"#!/bin/sh\n[ \"$*\" = 'auth token' ] && echo {FLY_TOKEN}\n")
    (login / "fly").chmod(0o755)
    path = f"{login}:{os.environ['PATH']}"
    code, said, screen = run.on_terminal("invite", "test-space", FLY_API_TOKEN="", PATH=path)
    check("without FLY_API_TOKEN, invite uses the flyctl login on this machine", code == 0
          and f"/space/test-space/#token={token}" in screen and token not in said, (code, said[-200:]))
    (login / "fly").write_text("#!/bin/sh\necho 'Error: no access token available' >&2; exit 1\n")
    out = run("invite", "test-space", FLY_API_TOKEN="", PATH=path)
    check("a flyctl that is not logged in is said plainly", out.returncode != 0
          and "fly auth login" in out.stderr, out.stderr)

    fly.refuse[("POST", "/v1/apps/other-space/volumes")] = (422, "insufficient capacity in iad")
    refused = run("create", "other-space")
    check("a Fly error is said in plain words, with Fly's reason",
          refused.returncode != 0 and "insufficient capacity in iad" in refused.stderr
          and "Fly refused to make the space's volume" in refused.stderr, refused.stderr)
    fly.refuse.clear()

    fly.foreign.add("their-space")
    fly.calls.clear()
    theirs = run("create", "their-space")
    check("a name another organization owns, which Fly answers 403, is said to be taken, not a token fault",
          theirs.returncode != 0 and "taken on Fly by another organization" in theirs.stderr
          and not fly.app_calls("POST", "/v1/apps"), theirs.stderr)
    status = run("status", "their-space")
    check("status of a name Fly refuses to show says Fly refused, and goes no further",
          status.returncode != 0 and "HTTP 403" in status.stderr and not fly.app_calls("GET", "/their-space/machines"),
          status.stdout + status.stderr)

    taken = run("create", "test-space", FLY_ORG="work")
    check("an app of the same name in another organization is refused",
          taken.returncode != 0 and "already exists in personal" in taken.stderr, taken.stderr)

    run.feed, _ = signed_feed(run.scratch, NEWER, "0.5.2", "2222222")
    updated = run("update", "test-space", GUACA_SPACE_BROWSER=BROWSER_NEWER)
    out = updated.stdout + updated.stderr
    machine = next(iter(app["machines"].values()))
    snapshots = next(iter(app["volumes"].values()))["snapshots"]
    stop = fly.app_calls("POST", f"/machines/{machine['id']}/stop")
    check("update stops the machine, snapshots the volume and replaces the image",
          updated.returncode == 0 and machine["config"]["image"] == NEWER and len(snapshots) == 1 and stop, out)
    check("update keeps the machine, its volume and the rest of its config",
          len(app["machines"]) == 1 and len(app["volumes"]) == 1 and machine["config"]["env"]["GUACA_SPACE"] == "1"
          and machine["config"]["env"]["GUACA_BROWSER"] == "test-space-browser.flycast:9223")
    check("update replaces the browser's image on the same browser machine, after the host answers",
          len(browser["machines"]) == 1 and browser_machine["config"]["image"] == BROWSER_NEWER
          and "now runs " + BROWSER_NEWER in out, out)
    order = [c["path"].rsplit("/", 1)[-1] for c in fly.calls if c["method"] == "POST" and "/test-space/" in c["path"]]
    check("the snapshot is taken after the stop and before the new image",
          order.index("stop") < order.index("snapshots") < order.index(machine["id"]), order)
    check("a visitor cannot wake the old image during the snapshot",
          fly.snapshot_requests == [(503, "stopped")], fly.snapshot_requests)
    check("the new image is launched before requests are routed, and keeps the service settings from create",
          "uncordon" in order and order.index("start") < order.index("uncordon")
          and machine["config"]["services"] == services and not machine["cordoned"] and not machine["lease"], order)
    fly.calls.clear()
    browser_path = f"/v1/apps/test-space-browser/machines/{browser_machine['id']}"
    host_path = f"/v1/apps/test-space/machines/{machine['id']}"
    fly.refuse[("POST", browser_path)] = (422, "browser image not found")
    failed_browser = run("update", "test-space", NEWER, "--force", GUACA_SPACE_EXPECT_BUILD="2222222")
    fly.refuse.clear()
    order = [(c["method"], c["path"]) for c in fly.calls]
    check("a failed browser replacement leaves the updated host serving the expected build with no lease",
          failed_browser.returncode != 0 and "browser image not found" in failed_browser.stderr
          and machine["config"]["image"] == NEWER and machine["state"] == "started"
          and machine["config"]["env"]["GUACA_BROWSER"] == "test-space-browser.flycast:9223"
          and not machine["cordoned"] and not machine["lease"], failed_browser.stdout + failed_browser.stderr)
    routing, health, release, refresh = (("POST", host_path + "/uncordon"), ("GET", "/space/test-space/health"),
                                         ("DELETE", host_path + "/lease"), ("GET", "/v1/apps/test-space-browser"))
    check("the host is routed, healthy and released before the browser update starts",
          all(request in order for request in (routing, release, refresh))
          and health in order[order.index(routing) + 1:order.index(release)]
          and order.index(release) < order.index(refresh), order)
    wrong_browser_build = run("update", "test-space", NEWER, GUACA_SPACE_EXPECT_BUILD="22222220")
    check("a browser-only refresh still requires the expected host build when specified",
          wrong_browser_build.returncode != 0 and "expected build" in wrong_browser_build.stderr
          and browser_machine["config"]["image"] == BROWSER_NEWER, wrong_browser_build.stdout + wrong_browser_build.stderr)
    browser_machine["config"]["init"] = {"swap_size_mb": 0}
    resized = run("update", "test-space", GUACA_SPACE_BROWSER=BROWSER_NEWER)
    check("update puts the browser's measured size back when only its config differs",
          resized.returncode == 0 and browser_machine["config"]["init"] == {"swap_size_mb": 512}
          and "now runs" in resized.stdout, resized.stdout + resized.stderr)
    same = run("update", "test-space")
    check("updating to what runs already changes nothing", same.returncode == 0 and "Nothing to do" in same.stdout,
          same.stdout + same.stderr)

    release_root = run.scratch / "releases"
    assets = release_root / "download/v0.5.2"
    assets.mkdir(parents=True)
    signed = json.loads(run.feed.read_text())
    (assets / "guaca-release.json").write_bytes(base64.b64decode(signed["manifest"]))
    (assets / "guaca-release.json.sig").write_text(signed["signature"])
    released = run("update", "test-space", "--release", "0.5.2", GUACA_RELEASES=release_root.as_uri(),
                   GUACA_RELEASE_KEYS=str(run.keys))
    check("update still accepts a signed release", released.returncode == 0 and "already runs Guaca 0.5.2" in released.stdout,
          released.stdout + released.stderr)

    before = len(snapshots)
    forced = run("update", "test-space", "--force")
    check("update --force snapshots and swaps the image it already runs", forced.returncode == 0
          and len(snapshots) == before + 1 and machine["config"]["image"] == NEWER
          and "now runs" in forced.stdout, forced.stdout + forced.stderr)

    run.feed, _ = signed_feed(run.scratch, GOOD, "0.5.1", "1111111")
    older = run("update", "test-space")
    check("update refuses an older Guaca than the one running, and says why", older.returncode != 0
          and "older" in older.stderr and machine["config"]["image"] == NEWER, older.stderr)

    fly.calls.clear()
    old_volume = next(iter(app["volumes"]))
    broken = run("update", "test-space", BROKEN)
    out = broken.stdout + broken.stderr
    restored = [v for v in app["volumes"].values() if v["from"]]
    now = next(iter(app["machines"].values()))
    check("a build that does not answer is undone, and update says so", broken.returncode != 0
          and "previous version is back" in out, out)
    check("the old image runs again only on a copy of the snapshot taken before the update",
          now["config"]["image"] == NEWER and len(restored) == 1
          and now["config"]["mounts"][0]["volume"] == restored[0]["id"]
          and restored[0]["from"] == app["volumes"][old_volume]["snapshots"][-1]["id"], (now, restored))
    check("the workspace the failed build left is kept", old_volume in app["volumes"] and old_volume in out)
    check("health failure restores the service settings from create",
          routing_restored(machine["id"]) and now["config"]["services"] == services and not now["cordoned"]
          and not now["lease"])
    status = run("status", "test-space")
    check("status names the kept volume as left by a failed update", "left by a failed update" in status.stdout,
          status.stdout)

    wrong_build = run("update", "test-space", GOOD, GUACA_SPACE_EXPECT_BUILD="11111110")
    out = wrong_build.stdout + wrong_build.stderr
    now = next(iter(app["machines"].values()))
    check("a healthy digest with the wrong build is undone", wrong_build.returncode != 0
          and "previous version is back" in out and now["config"]["image"] == NEWER, out)

    machine_path = f"/v1/apps/test-space/machines/{now['id']}"
    snapshot_path = f"/v1/apps/test-space/volumes/{now['config']['mounts'][0]['volume']}/snapshots"

    def old_image_available() -> bool:
        return (now["config"]["image"] == NEWER and now["config"]["services"] == services and now["state"] == "started"
                and routing_restored(now["id"]) and not now["cordoned"] and not now["lease"])

    now["cordoned"] = True
    off = run("status", "test-space")
    check("status warns about wake-ups left off and gives the command to turn them back on",
          "Wake-ups off" in off.stdout and f"fly machine uncordon {now['id']} --app test-space" in off.stdout,
          off.stdout)
    blocked = run("update", "test-space", GOOD)
    check("update leaves a machine it found cordoned alone",
          blocked.returncode != 0 and "already off" in blocked.stderr and now["cordoned"] and not now["lease"],
          blocked.stderr)
    now["cordoned"] = False

    fly.calls.clear()
    fly.wake_during_snapshot = True
    woke = run("update", "test-space", GOOD)
    fly.wake_during_snapshot = False
    check("an old image that starts mid-snapshot is left running and the stale snapshot is not used",
          woke.returncode != 0 and "old image is still running" in woke.stderr and not fly.app_calls("POST", machine_path)
          and old_image_available(), woke.stderr)

    fly.calls.clear()
    fly.refuse[("POST", machine_path)] = (422, "image not found")
    refused = run("update", "test-space", GOOD)
    fly.refuse.clear()
    check("image refusal starts the old image and turns wake-ups back on",
          refused.returncode != 0 and "Fly refused to replace the image" in refused.stderr and old_image_available(),
          refused.stderr)

    fly.calls.clear()
    fly.refuse[("POST", snapshot_path)] = (422, "snapshot unavailable")
    refused = run("update", "test-space", GOOD)
    fly.refuse.clear()
    check("snapshot refusal starts the old image and turns wake-ups back on",
          refused.returncode != 0 and "snapshot unavailable" in refused.stderr and old_image_available(), refused.stderr)

    fly.calls.clear()
    fly.snapshot_pending = True
    timed_out = run("update", "test-space", GOOD, GUACA_SPACE_SNAPSHOT_WAIT="1")
    check("snapshot timeout starts the old image and turns wake-ups back on",
          timed_out.returncode != 0 and "did not finish" in timed_out.stderr and old_image_available(), timed_out.stderr)

    fly.calls.clear()
    proc = subprocess.Popen(["bash", str(SCRIPT), "update", "test-space", GOOD], env=run.env("test-space"),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            stdin=subprocess.DEVNULL, start_new_session=True)
    try:
        deadline = time.monotonic() + 10
        while not fly.app_calls("POST", snapshot_path) and proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        check("update keeps wake-ups off while waiting for a snapshot", now["cordoned"] and now["state"] == "stopped")
        concurrent = run("update", "test-space", GOOD)
        check("another update cannot interfere with a snapshot in progress",
              concurrent.returncode != 0 and "already leased" in concurrent.stderr and now["cordoned"], concurrent.stderr)
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGTERM)
        out, err = proc.communicate(timeout=15)
        fly.snapshot_pending = False
    check("SIGTERM during the snapshot starts the old image and turns wake-ups back on",
          proc.returncode == 143 and old_image_available(), out + err)

    no = run("destroy", "test-space")
    check("destroy without --confirm deletes nothing and says how", no.returncode != 0
          and "--confirm test-space" in no.stderr and "test-space" in fly.apps, no.stderr)
    wrong = run("destroy", "test-space", "--confirm", "other")
    check("destroy with the wrong name deletes nothing", wrong.returncode != 0 and "test-space" in fly.apps)
    gone = run("destroy", "test-space", "--confirm", "test-space")
    check("destroy deletes the app and says what went with it", gone.returncode == 0
          and "test-space" not in fly.apps and "the machine" in gone.stdout and "the volume" in gone.stdout
          and old_volume in gone.stdout, gone.stdout + gone.stderr)
    check("destroy deletes the browser app with its machine", "test-space-browser" not in fly.apps
          and browser_machine["id"] in gone.stdout, gone.stdout)

    fly.calls.clear()
    bare = run("create", "bare-space", "--no-browser", name="bare-space")
    bare_app = fly.apps.get("bare-space", {})
    bare_host = next(iter(bare_app.get("machines", {}).values()), {})
    check("create --no-browser makes no browser app", bare.returncode == 0 and "bare-space-browser" not in fly.apps
          and "GUACA_BROWSER" not in bare_host.get("config", {}).get("env", {}), bare.stdout + bare.stderr)
    status = run("status", "bare-space", name="bare-space")
    check("status of a space with no browser says so and how to add one",
          "Browser  none" in status.stdout and "create bare-space" in status.stdout, status.stdout)
    fly.calls.clear()
    bare_update = run("update", "bare-space", GOOD, "--force", name="bare-space", GUACA_SPACE_EXPECT_BUILD="1111111")
    check("update on a space without a browser preserves main's host-only update",
          bare_update.returncode == 0 and "now runs" in bare_update.stdout and not bare_host["cordoned"]
          and not bare_host["lease"] and "GUACA_BROWSER" not in bare_host["config"]["env"]
          and not fly.app_calls("GET", "/bare-space-browser"), bare_update.stdout + bare_update.stderr)
    volume_id = bare_host["config"]["mounts"][0]["volume"]
    bare_snapshots = len(bare_app["volumes"][volume_id]["snapshots"])
    added = run("create", "bare-space", name="bare-space")
    out = added.stdout + added.stderr
    now = next(iter(bare_app["machines"].values()))
    posts = [c["path"] for c in fly.calls if c["method"] == "POST" and "/bare-space/" in c["path"]]
    check("create on a space without a browser adds one, snapshots the volume first, and keeps the host and volume",
          added.returncode == 0 and len(fly.apps.get("bare-space-browser", {}).get("machines", {})) == 1
          and len(bare_app["machines"]) == 1 and now["id"] == bare_host["id"]
          and now["config"]["mounts"][0]["volume"] == volume_id and len(bare_app["volumes"]) == 1
          and len(bare_app["volumes"][volume_id]["snapshots"]) == bare_snapshots + 1
          and now["config"]["env"].get("GUACA_BROWSER") == "bare-space-browser.flycast:9223", out)
    check("the snapshot is taken before the host is told of its browser",
          posts.index(f"/v1/apps/bare-space/volumes/{volume_id}/snapshots") < posts.index(f"/v1/apps/bare-space/machines/{now['id']}"),
          posts)
    check("adding the browser says the host restarts once", "restarts it once" in out, out)
    again = run("create", "bare-space", name="bare-space")
    check("create again on it changes nothing more", again.returncode == 0
          and len(bare_app["volumes"][volume_id]["snapshots"]) == bare_snapshots + 1, again.stdout + again.stderr)
    run("destroy", "bare-space", "--confirm", "bare-space", name="bare-space")
    check("and destroy takes both apps", "bare-space" not in fly.apps and "bare-space-browser" not in fly.apps)

    fly.apps["left-space-browser"] = {"org": "personal", "network": "left-space-net", "ips": [], "secrets": {},
                                      "secret_writes": 0, "volumes": {}, "machines": {}}
    left = run("destroy", "left-space", "--confirm", "left-space", name="left-space")
    check("destroy removes a browser app its space left behind", left.returncode == 0
          and "left-space-browser" not in fly.apps and "left behind" in left.stdout, left.stdout + left.stderr)

    fly.foreign.add("their-browser-space-browser")
    theirs = run("create", "their-browser-space")
    check("a browser app name another organization owns is said to be taken, with --no-browser offered",
          theirs.returncode != 0 and "taken on Fly by another organization" in theirs.stderr
          and "--no-browser" in theirs.stderr, theirs.stderr)


def help_lists_every_setting() -> None:
    text = SCRIPT.read_text()
    body = re.sub(r"cat <<'EOF'.*?\nEOF\n", "", text, flags=re.S)
    read = sorted(set(re.findall(r"\$\{?((?:FLY|GUACA)_[A-Z_]+)", body)) - {"GUACA_TOKEN"})
    shown = subprocess.run(["bash", str(SCRIPT), "--help"], capture_output=True, text=True).stdout
    missing = [name for name in read if not re.search(rf"^  {name}( |$)", shown, re.M)]
    check("--help lists every setting the script reads", not missing, missing)


def the_proof_uses_the_fly_health_grace_period() -> None:
    config = prove.machine_config()
    check("the dry-run config gives /health ten seconds of grace", prove.health_grace_seconds(config) == 10.0)
    host = prove.SpaceHost("guacad:test", config, HERE)
    host.healthy_after = 12.5
    world = Mock(host=host)
    prove.check_startup(world)
    config["services"][0]["checks"][0]["grace_period"] = "12.5s"
    prove.check_startup(world)
    prove.check_startup(world, replaced=True)
    check("the configured grace period determines both startup checks",
          world.check.call_args_list == [
              call("the space answered /health within 10s of starting", False, observed=12.5, stop=False),
              call("the space answered /health within 12.5s of starting", True, observed=12.5, stop=False),
              call("the replaced container answered /health within 12.5s", True, observed=12.5, stop=False),
          ], world.check.call_args_list)
    del config["services"][0]["checks"][0]["grace_period"]
    try:
        prove.health_grace_seconds(config)
        refused = ""
    except prove.Failed as error:
        refused = str(error)
    check("a missing health grace period is reported by name", "grace_period" in refused, refused)


def startup_excludes_container_creation_and_network_attachment() -> None:
    config = prove.machine_config()
    host = prove.SpaceHost("guacad:test", config, HERE)
    host.browser_network = "browser-net"
    now = 0.0

    def docker(*args: str, **_: object) -> str:
        nonlocal now
        now += {"create": 20, "network": 15, "start": 0.5, "port": 0.25}[args[0]]
        return "127.0.0.1:49999" if args[0] == "port" else ""

    def health() -> bytes:
        nonlocal now
        now += 0.25
        return b'{"status": "ok"}'

    with (patch.object(prove, "docker", side_effect=docker) as commands,
          patch.object(prove.time, "monotonic", lambda: now),
          patch.object(prove, "network_settled") as settled,
          patch.object(prove.http.client, "HTTPConnection") as connect):
        connection = connect.return_value
        answer = connection.getresponse.return_value.__enter__.return_value
        answer.status = 200
        answer.read.side_effect = health
        host.start()

    create, network, start, port = [entry.args for entry in commands.call_args_list]
    check("the container is created and connected to the browser network before Docker starts it and publishes its port",
          create[:3] == ("create", "--name", host.container) and "-d" not in create
          and (network, start, port) == (("network", "connect", host.browser_network, host.container),
                                       ("start", host.container), ("port", host.container, "8787/tcp")),
          [create, network, start, port])
    check("docker create receives the space's token through its environment",
          "GUACA_TOKEN" in create and commands.call_args_list[0].kwargs["env"]["GUACA_TOKEN"] == host.token)
    check("startup timing includes start, port lookup, and health but excludes create and network connect",
          host.healthy_after == 1.0 and now == 36.0, host.healthy_after)
    check("a healthy response needs only a direct HTTP request, without Docker inspect",
          connect.call_args_list == [call("127.0.0.1", 49999, timeout=1)]
          and connection.request.call_args_list == [call("GET", "/health")])
    settled.assert_called_once_with()


def a_failed_health_probe_reports_a_container_exit_without_its_token() -> None:
    host = prove.SpaceHost("guacad:test", prove.machine_config(without_browser=True), HERE)
    for exits_before_port in (False, True):
        def docker(cmd: str, *_: str, **__: object) -> str:
            if cmd == "port" and exits_before_port:
                raise prove.Failed("no public port published")
            return {"port": "127.0.0.1:49999", "inspect": "false"}.get(cmd, "")

        with (patch.object(prove, "docker", side_effect=docker) as commands,
              patch.object(prove.http.client, "HTTPConnection") as connect,
              patch.object(host, "logs", return_value=f"could not start with {host.token}") as logs):
            request = connect.return_value.request
            request.side_effect = ConnectionRefusedError
            try:
                host.start()
                refused = ""
            except prove.Failed as error:
                refused = str(error)

        failure = "Docker cannot find the port" if exits_before_port else "/health cannot be reached"
        check(f"when {failure}, Docker inspect detects an exited container",
              request.call_args_list == ([] if exits_before_port else [call("GET", "/health")])
              and commands.call_args == call("inspect", "-f", "{{.State.Running}}", host.container))
        logs.assert_called_once_with()
        check("an exited container's failure includes its logs with the token redacted",
              refused == "the container exited: could not start with <redacted>")


LINK_LOCAL = "fe80000000000000a8bfe1fffea81730 {index:02x} 40 20 {flags:02x} {name:>8}"


def the_proof_opens_no_page_while_the_network_changes() -> None:
    settled = LINK_LOCAL.format(index=7, flags=0x80, name="veth1")
    tentative = LINK_LOCAL.format(index=7, flags=0xc0, name="veth1")
    failed = LINK_LOCAL.format(index=8, flags=0xc8, name="veth2")
    check("a link whose address is still tentative is not settled",
          prove.unsettled_links(f"{settled}\n{tentative}") == ["veth1"])
    check("a host where no address is tentative is settled, whatever links hold no link-local address",
          prove.unsettled_links(settled) == [] and prove.unsettled_links("") == [])
    check("an address that failed duplicate detection never changes again, so it is not waited on",
          prove.unsettled_links(failed) == [])
    check("a tentative global address on a link is waited on like a link-local one",
          prove.unsettled_links("20010db8000000000000000000000001 09 40 00 c0  br-test") == ["br-test"])

    readings = iter([tentative, tentative, settled])
    rest = settled
    seen: list[str] = []

    def inet6(path: Path) -> str:
        if path != Path("/proc/net/if_inet6"):
            return original(path)
        seen.append(next(readings, rest))
        return seen[-1]

    def docker(*args: str, **_: object) -> str:
        return "127.0.0.1:49999" if args[0] == "port" else ""

    config = prove.machine_config(without_browser=True)
    original = prove.read_or_empty
    with (patch.object(prove, "read_or_empty", inet6), patch.object(prove, "docker", docker),
          patch.object(prove.SpaceHost, "health_answers", return_value=True)):
        with tempfile.TemporaryDirectory() as scratch:
            prove.SpaceHost("guacad:test", config, Path(scratch)).start()
        check("a started space is handed to a page only after its new link-local addresses settle",
              seen[-1:] == [settled] and tentative in seen, seen)
        readings = iter([])
        rest = tentative
        with tempfile.TemporaryDirectory() as scratch, patch.object(prove, "SETTLED_WITHIN", 0.3):
            try:
                prove.SpaceHost("guacad:test", config, Path(scratch)).start()
                refused = ""
            except prove.Failed as error:
                refused = str(error)
        check("a network that never settles fails the proof by name instead of opening a page",
              refused.startswith("the host's network interfaces finish configuring") and refused.endswith("veth1"),
              refused)


def main() -> int:
    for tool in ("curl", "jq", "openssl"):
        if subprocess.run(["sh", "-c", f"command -v {tool}"], capture_output=True).returncode:
            print(f"{tool} is not installed; this test needs it", file=sys.stderr)
            return 2
    help_lists_every_setting()
    a_failed_health_probe_reports_a_container_exit_without_its_token()
    startup_excludes_container_creation_and_network_attachment()
    the_proof_uses_the_fly_health_grace_period()
    the_proof_opens_no_page_while_the_network_changes()
    with tempfile.TemporaryDirectory() as scratch:
        run = Run(Fly(), Path(scratch))
        dry_runs(run)
        against_fly(run)
    print(f"\n{'all passed' if not FAILED else f'{len(FAILED)} failed'}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
