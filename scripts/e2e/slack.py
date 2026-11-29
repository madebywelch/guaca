from __future__ import annotations

import base64
import hashlib
import json
import queue
import struct
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BOT = "xoxb-verify-slack-bot"
APP = "xapp-verify-slack-app"
TEAM = "TGUACA"
USER = "UOPERATOR"
CHANNEL = "DOPERATOR"
SOCKET_MAGIC = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class Slack:

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.acks: list[str] = []
        self.posts: list[dict] = []
        self.events: queue.Queue[dict | None] = queue.Queue()
        self.greeted = threading.Event()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args: object) -> None:
                pass

            def answer(self, value: dict) -> None:
                data = json.dumps(value).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self) -> None:
                method = self.path.rsplit("/", 1)[-1]
                outer.calls.append(method)
                expected = APP if method == "apps.connections.open" else BOT
                if self.headers.get("Authorization") != f"Bearer {expected}":
                    self.answer({"ok": False, "error": "invalid_auth"})
                    return
                request = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))) or b"{}")
                if method == "auth.test":
                    self.answer({"ok": True, "team_id": TEAM, "user_id": "UGUACABOT"})
                elif method == "apps.connections.open":
                    self.answer({"ok": True, "url": f"ws://127.0.0.1:{outer.port}/socket"})
                elif method == "chat.postMessage":
                    outer.posts.append(request)
                    self.answer({"ok": True, "ts": f"1799999999.{len(outer.posts):06}"})
                else:
                    self.answer({"ok": True})

            def do_GET(self) -> None:
                if self.path != "/socket":
                    self.answer({"ok": True, "messages": []})
                    return
                value = (self.headers["Sec-WebSocket-Key"] + SOCKET_MAGIC).encode()
                answer = base64.b64encode(hashlib.sha1(value).digest()).decode()
                self.send_response(101)
                self.send_header("Upgrade", "websocket")
                self.send_header("Connection", "Upgrade")
                self.send_header("Sec-WebSocket-Accept", answer)
                self.end_headers()
                self.message({"type": "hello"})
                outer.greeted.set()
                try:
                    while (event := outer.events.get()) is not None:
                        self.message(event)
                        ack = self.read_message()
                        if ack is None:
                            break
                        outer.acks.append(ack.get("envelope_id", ""))
                except (OSError, ValueError):
                    return

            def message(self, value: dict) -> None:
                body = json.dumps(value).encode()
                header = bytes((0x81, len(body))) if len(body) < 126 else b"\x81\x7e" + struct.pack("!H", len(body))
                self.wfile.write(header + body)

            def read_message(self) -> dict | None:
                header = self.rfile.read(2)
                if len(header) != 2 or header[0] != 0x81 or not header[1] & 0x80:
                    return None
                length = header[1] & 0x7F
                if length == 126:
                    length = struct.unpack("!H", self.rfile.read(2))[0]
                mask = self.rfile.read(4)
                body = self.rfile.read(length)
                return json.loads(bytes(byte ^ mask[index % 4] for index, byte in enumerate(body)))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_port
        self.api = f"http://127.0.0.1:{self.port}/api"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def pair(self, code: str) -> None:
        self.events.put({
            "type": "events_api", "envelope_id": "pair", "payload": {
                "team_id": TEAM, "type": "event_callback", "event": {
                    "type": "message", "channel": CHANNEL, "channel_type": "im",
                    "user": USER, "text": code, "ts": "1799999998.000001",
                },
            },
        })

    def stop(self) -> None:
        self.events.put(None)
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
