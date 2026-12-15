"""HTTP server: static page, JSON state, server-sent events. Design: docs/designs/switchyard.md section 9.

Binds 127.0.0.1 only. Every /api/ request needs the token header; every request needs a Host of
127.0.0.1:<port> or localhost:<port>. P1 has no POST endpoint, so the Origin rule of section 9.2 has no
request to apply to yet. Every response is logged by http.server (send_response calls log_request).
"""
import hmac
import json
import os
import secrets
import time
import urllib.parse
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import tracker
from .drivers import claude

STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
# Fixed map from URL path to file: no filesystem path is built from a request (section 9.2).
STATIC_ROUTES = {"/": ("index.html", "text/html; charset=utf-8"),
                 "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                 "/app.css": ("app.css", "text/css; charset=utf-8")}
TOKEN_HEADER = "X-Switchyard-Token"
KEEPALIVE_S = 15


def load_static():
    out = {}
    for path, (name, content_type) in STATIC_ROUTES.items():
        with open(os.path.join(STATIC_DIR, name), "rb") as f:
            out[path] = (f.read(), content_type)
    return out


class Handler(BaseHTTPRequestHandler):
    server_version = "switchyard"
    sys_version = ""

    def send_fixed_headers(self, content_type):
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'")

    def send_body(self, code, body, content_type):
        self.send_response(code)
        self.send_fixed_headers(content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, code, value):
        self.send_body(code, json.dumps(value).encode(), "application/json")

    def host_ok(self):
        port = self.server.server_address[1]
        return self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")

    def token_ok(self):
        given = self.headers.get(TOKEN_HEADER, "")
        return hmac.compare_digest(given.encode(), self.server.token.encode())

    def do_GET(self):
        if not self.host_ok():
            return self.send_error(403, "Host not allowed")
        path = self.path.split("?", 1)[0]
        if path in self.server.static:
            body, content_type = self.server.static[path]
            return self.send_body(200, body, content_type)
        if not path.startswith("/api/"):
            return self.send_error(404)
        if not self.token_ok():
            return self.send_error(401, "Missing or wrong token")
        if path == "/api/state":
            _, state = self.server.collector.state()
            return self.send_json(200, state)
        if path == "/api/events":
            return self.stream_events()
        parts = [urllib.parse.unquote(p) for p in path.split("/")[3:]]
        if path.startswith("/api/tasks/") and len(parts) == 2:
            return self.task_detail(*parts)
        if path.startswith("/api/sessions/") and len(parts) == 2 and parts[1] == "logs":
            return self.session_logs(parts[0])
        return self.send_error(404)

    def task_detail(self, project_id, ref):
        """GET /api/tasks/<project>/<ref>: the tracker's `fetch` for one task (brief and criteria included)."""
        config = self.server.collector.config
        project = next((p for p in config.projects if p.id == project_id), None)
        if project is None:
            return self.send_json(404, {"error": f"unknown project {project_id!r}"})
        try:
            task = tracker.fetch_task(config.trackers[project.tracker], project.tracker_project, ref)
        except tracker.TrackerError as err:
            self.log_message("task %s/%s: %s", project_id, ref, err)
            return self.send_json(502, {"error": str(err)})
        return self.send_json(200, asdict(task))

    def session_logs(self, session_id):
        """GET /api/sessions/<id>/logs: `claude logs <id>` for a background session in the current list only,
        so no other value reaches the CLI's argv."""
        config = self.server.collector.config
        _, state = self.server.collector.state()
        if "claude" not in config.agents or not any(s.get("id") == session_id for s in state["hand_sessions"]):
            return self.send_json(404, {"error": f"no background session {session_id!r}"})
        try:
            text = claude.session_logs(session_id, config.agents["claude"].command)
        except claude.ClaudeError as err:
            self.log_message("session %s logs: %s", session_id, err)
            return self.send_json(502, {"error": str(err)})
        return self.send_json(200, {"id": session_id, "text": text})

    def stream_events(self):
        """One `state` event now and after every change; a comment line every KEEPALIVE_S seconds otherwise."""
        self.send_response(200)
        self.send_fixed_headers("text/event-stream")
        self.end_headers()
        version, state = self.server.collector.state()
        try:
            self.wfile.write(b"event: state\ndata: " + json.dumps(state).encode() + b"\n\n")
            self.wfile.flush()
            while True:
                new_version, state = self.server.collector.wait(version, KEEPALIVE_S)
                if new_version == version:
                    self.wfile.write(b": keepalive\n\n")
                else:
                    version = new_version
                    self.wfile.write(b"event: state\ndata: " + json.dumps(state).encode() + b"\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            self.log_message("event stream closed by the client")


class Server(ThreadingHTTPServer):
    block_on_close = False         # event streams never end on their own; handler threads are daemon threads

    def __init__(self, port, collector, token=None):
        super().__init__(("127.0.0.1", port), Handler)
        self.collector = collector
        self.token = token or secrets.token_urlsafe(32)
        self.static = load_static()


def serve(config, collector):
    server = Server(config.server.port, collector)
    port = server.server_address[1]
    print(f"switchyard listening on 127.0.0.1:{port}", flush=True)
    print(f"open: http://127.0.0.1:{port}/#{server.token}", flush=True)
    print(f"remote: ssh -L {port}:127.0.0.1:{port} <this host>, then open the URL above", flush=True)
    collector.start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print(time.strftime("%H:%M:%S"), "stopped", flush=True)
    finally:
        server.server_close()
