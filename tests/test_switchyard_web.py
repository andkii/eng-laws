"""Tests for switchyard/web.py over a real socket on 127.0.0.1: token, Host check, static map, event stream.
Run: python3 -m unittest discover -s tests -v
"""
import http.client
import json
import os
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from switchyard import collector, config, web  # noqa: E402

TOKEN = "test-token-0123456789"
STATE_KEYS = {"projects", "hand_sessions", "tasks", "prs", "usage"}


class Web(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        cfg = config.parse({
            "usage": {"ceiling_pct": {"five_hour": 80, "seven_day": 85}, "max_age_s": 900},
            "agents": {"claude": {"command": "claude"}},
            "trackers": {"t": {"command": ["true"]}},
            "projects": [{"id": "ex", "repo": self.tmp.name, "default_branch": "main", "tracker": "t",
                          "tracker_project": "P"}],
        })
        self.sessions = []
        self.collector = collector.Collector(cfg, sources={"hand_sessions": lambda: list(self.sessions)})
        self.server = web.Server(0, self.collector, token=TOKEN)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def request(self, path, host=None, token=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {"Host": host or f"127.0.0.1:{self.port}"}
        if token is not None:
            headers[web.TOKEN_HEADER] = token
        conn.request("GET", path, headers=headers)
        res = conn.getresponse()
        body = res.read()
        conn.close()
        return res, body

    def test_binds_loopback_only(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    def test_state_needs_token(self):
        self.assertEqual(self.request("/api/state")[0].status, 401)
        self.assertEqual(self.request("/api/state", token="wrong")[0].status, 401)
        res, body = self.request("/api/state", token=TOKEN)
        self.assertEqual(res.status, 200)
        self.assertTrue(STATE_KEYS <= set(json.loads(body)))

    def test_events_need_token(self):
        self.assertEqual(self.request("/api/events")[0].status, 401)

    def test_host_checked(self):
        for host in ("example.test", f"example.test:{self.port}", "127.0.0.1:1", "127.0.0.1"):
            with self.subTest(host=host):
                self.assertEqual(self.request("/api/state", host=host, token=TOKEN)[0].status, 403)
                self.assertEqual(self.request("/", host=host)[0].status, 403)
        self.assertEqual(self.request("/api/state", host=f"localhost:{self.port}", token=TOKEN)[0].status, 200)

    def test_static_from_fixed_map(self):
        res, body = self.request("/")
        self.assertEqual(res.status, 200)
        self.assertIn(b"/app.js", body)
        self.assertEqual(res.getheader("Content-Security-Policy"), "default-src 'self'")
        self.assertTrue(self.request("/app.js")[0].getheader("Content-Type").startswith("text/javascript"))
        self.assertTrue(self.request("/app.css")[0].getheader("Content-Type").startswith("text/css"))
        for path in ("/index.html", "/../web.py", "/static/app.js", "/api/nothing"):
            with self.subTest(path=path):
                self.assertEqual(self.request(path, token=TOKEN)[0].status, 404)

    def test_event_stream(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", "/api/events", headers={web.TOKEN_HEADER: TOKEN})
        res = conn.getresponse()
        self.assertEqual(res.status, 200)
        self.assertEqual(res.getheader("Content-Type"), "text/event-stream")
        self.assertEqual(res.getheader("X-Content-Type-Options"), "nosniff")

        def next_event():
            lines = []
            while (line := res.fp.readline().decode()) != "\n":
                lines.append(line.rstrip("\n"))
            return lines

        first = next_event()
        self.assertEqual(first[0], "event: state")
        self.assertEqual(json.loads(first[1][len("data: "):])["hand_sessions"], [])
        self.sessions.append({"session_id": "s1", "state": "blocked"})
        self.collector.run_source("hand_sessions")
        second = next_event()
        self.assertEqual(json.loads(second[1][len("data: "):])["hand_sessions"][0]["state"], "blocked")
        conn.close()


if __name__ == "__main__":
    unittest.main()
