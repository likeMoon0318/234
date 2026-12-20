#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Local receiver for the browser recorder: POST /traj.json overwrites OUT.

Usage: python ruyijs_solver/capture_server.py <out.json> [idle_shutdown_seconds]
Listens on 127.0.0.1:18080 (the URL hard-coded in recorder.js).
Every POST overwrites OUT; the server shuts down after `idle_shutdown_seconds`
(default 6s) of no new POST (once at least one POST was received).
"""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "samples/traj_raw_manual.json")
IDLE = float(sys.argv[2]) if len(sys.argv) > 2 else 6.0
state = {"count": 0, "timer": None}


class Handler(BaseHTTPRequestHandler):
    def _cors(self):
        self.send_header("access-control-allow-origin", "*")
        self.send_header("access-control-allow-methods", "POST, OPTIONS")
        self.send_header("access-control-allow-headers", "*")

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_POST(self):
        length = int(self.headers.get("content-length") or 0)
        body = self.rfile.read(length)
        try:
            parsed = json.loads(body)
            n = len(parsed.get("events", []))
        except Exception:
            n = -1
        OUT.write_bytes(body)
        state["count"] += 1
        print(f"[saved #{state['count']}] {OUT} {len(body)} bytes events={n}", flush=True)
        self.send_response(200)
        self._cors()
        self.send_header("content-type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"ok":true}')
        if state["timer"] is not None:
            state["timer"].cancel()
        t = threading.Timer(IDLE, server.shutdown)
        t.daemon = True
        state["timer"] = t
        t.start()

    def log_message(self, fmt, *args):
        pass


server = ThreadingHTTPServer(("127.0.0.1", 18080), Handler)
print("[listening] 127.0.0.1:18080 ->", OUT, flush=True)
try:
    server.serve_forever()
finally:
    print(f"[stopped] posts={state['count']}", flush=True)
