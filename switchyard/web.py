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
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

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
            return self.send_body(200, json.dumps(state).encode(), "application/json")
        if path == "/api/events":
            return self.stream_events()
        return self.send_error(404)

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
