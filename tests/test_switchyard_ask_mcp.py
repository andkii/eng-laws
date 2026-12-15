"""Tests for the MCP server (switchyard/mcp.py) and the Ask box (switchyard/ask.py, POST /api/ask), design section 9.5.
A real web.Server on 127.0.0.1 with a fake tracker and a fake claude; the MCP server is also run as a process.
Run: python3 -m unittest discover -s tests -v
"""
import http.client
import io
import json
import socket
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from switchyard import ask, collector, config, mcp, web  # noqa: E402
from test_switchyard_web import TASK, TOKEN, write_exe  # noqa: E402

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
P16_TOOLS = {"get_overview", "list_sessions", "get_session_logs", "list_tasks", "get_task", "list_prs", "get_usage"}

FAKE_CLAUDE = """
    import json, os, sys, time
    record = os.environ["FAKE_RECORD"]
    if sys.argv[1:2] == ["logs"]:
        if sys.argv[2] == "live1":
            print("building 100%")
            sys.exit(0)
        print("Couldn't read logs for " + sys.argv[2]); sys.exit(1)
    prompt = sys.stdin.read()
    with open(record, "w") as f:
        json.dump({"argv": sys.argv[1:], "cwd": os.getcwd(), "stdin": prompt,
                   "url": os.environ.get("SWITCHYARD_URL"), "token": os.environ.get("SWITCHYARD_TOKEN")}, f)
    mode = os.environ.get("FAKE_MODE", "ok")
    if mode == "sleep":
        time.sleep(30)
    if mode == "crash":
        sys.stderr.write("noise\\n" * 5000 + "boom: not logged in\\n"); sys.exit(3)
    out = lambda e: print(json.dumps(e), flush=True)
    out({"type": "system", "subtype": "init", "tools": ["mcp__switchyard__get_overview"]})
    out({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "mcp__switchyard__get_overview"}]}})
    for piece in ("EX-1 is ", "in review."):
        out({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": piece}}})
    denials = [{"tool_name": "mcp__switchyard__get_task"}] if mode == "denied" else []
    out({"type": "result", "subtype": "success", "is_error": False, "result": "EX-1 is in review.",
         "session_id": "0f8fad5b-d9cb-469f-a165-70867728950e", "permission_denials": denials})
"""


class Fixture(unittest.TestCase):
    """A server with project `ex`, a fake tracker, a fake claude, and settable sessions and usage."""
    ask_seconds = 15

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.tmp.name
        tracker = write_exe(d, "tracker", f"""
            import json, sys
            req = json.load(sys.stdin)
            if req["op"] == "fetch" and req["ref"] != "r1":
                sys.stderr.write("no such task"); sys.exit(1)
            print(json.dumps({TASK!r}))
            """)
        self.claude = write_exe(d, "claude", FAKE_CLAUDE)
        self.record = os.path.join(d, "record.json")
        cfg = config.parse({
            "server": {"state_dir": os.path.join(d, "state")},
            "usage": {"ceiling_pct": {"five_hour": 80, "seven_day": 85}, "max_age_s": 900},
            "agents": {"claude": {"command": self.claude}},
            "trackers": {"t": {"command": [tracker]}},
            "projects": [{"id": "ex", "repo": d, "default_branch": "main", "tracker": "t", "tracker_project": "P"}],
            "ask": {"model": "haiku", "max_turns": 7, "seconds": self.ask_seconds},
        })
        self.sessions = [{"id": "live1", "status": "busy", "state": "working", "project": "ex"},
                         {"id": "w1", "status": "waiting", "state": "blocked", "project": "ex"},
                         {"id": "gone1", "state": "blocked", "project": None}]
        self.usage = []
        task = {k: TASK[k] for k in ("ref", "key", "title", "url", "state", "kind", "plan_approved")}
        self.c = collector.Collector(cfg, sources={
            "hand_sessions": lambda: list(self.sessions),
            "claude_usage": lambda: list(self.usage),
            "tasks": lambda: {"ex": {"ready": [], "in_progress": [], "in_review": [dict(task, brief="", criteria=[])]}},
            "prs": lambda: {"ex": [{"number": 7, "title": "t", "checks": "failing"}, {"number": 8, "title": "u", "checks": "passing"}]},
        })
        for name in self.c.sources:
            self.c.run_source(name)
        self.env = mock.patch.dict(os.environ, {"FAKE_RECORD": self.record})
        self.env.start()
        self.server = web.Server(0, self.c, token=TOKEN)
        self.port = self.server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def post(self, body, token=TOKEN, origin=None, path="/api/ask"):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        headers = {"Content-Type": "application/json"}
        if token:
            headers[web.TOKEN_HEADER] = token
        if origin:
            headers["Origin"] = origin
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        conn.request("POST", path, body=raw, headers=headers)
        res = conn.getresponse()
        data = res.read()
        conn.close()
        if res.getheader("Content-Type") == "application/x-ndjson":
            return res.status, [json.loads(line) for line in data.splitlines()]
        return res.status, json.loads(data) if data.startswith(b"{") else data

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.env.stop()
        self.tmp.cleanup()


class McpProtocol(unittest.TestCase):
    def test_initialize_echoes_the_client_version(self):
        out = mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}})
        self.assertEqual(out["result"]["protocolVersion"], "2025-11-25")
        self.assertIn("tools", out["result"]["capabilities"])

    def test_unknown_method_and_notifications(self):
        # Claude Code 2.1.347 sends server/discover first and falls back on -32601 (R§7.4)
        self.assertEqual(mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "server/discover"})["error"]["code"], -32601)
        self.assertIsNone(mcp.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        self.assertEqual(mcp.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "nope"}})["error"]["code"], -32602)
        self.assertEqual(mcp.handle(["x"])["error"]["code"], -32600)

    def test_tools_list_is_the_registry(self):
        # AC3: TOOLS is the only declaration; tools/list is the registry filtered to shipped phases
        listed = mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
        self.assertEqual([t["name"] for t in listed], [t.name for t in mcp.TOOLS if t.phase in mcp.SHIPPED_PHASES])
        self.assertEqual({t["name"] for t in listed}, P16_TOOLS)
        self.assertTrue(all(t["annotations"]["readOnlyHint"] for t in listed))

    def test_malformed_params_do_not_end_the_server(self):
        # code review P1.6: a list as arguments raised AttributeError and ended the stdio loop
        bad = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "list_prs", "arguments": ["x"]}}
        self.assertEqual(mcp.handle(bad)["error"]["code"], -32602)
        self.assertEqual(mcp.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": "x"})["error"]["code"], -32602)
        out = io.StringIO()
        real = mcp.handle
        with mock.patch.object(mcp, "handle", side_effect=[RuntimeError("boom"), real({"jsonrpc": "2.0", "id": 4, "method": "ping"})]):
            mcp.main(io.StringIO('{"jsonrpc": "2.0", "id": 3, "method": "ping"}\n{"jsonrpc": "2.0", "id": 4, "method": "ping"}\n'), out)
        replies = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual([(r["id"], "error" in r) for r in replies], [(3, True), (4, False)])
        self.assertEqual(replies[0]["error"]["code"], -32603)

    def test_missing_environment_is_a_tool_error(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            res = mcp.call_tool(mcp.TOOLS[0], {})
        self.assertTrue(res["isError"])
        self.assertIn("SWITCHYARD_URL", res["content"][0]["text"])


class McpTools(Fixture):
    def call(self, name, **args):
        with mock.patch.dict(os.environ, {"SWITCHYARD_URL": self.url, "SWITCHYARD_TOKEN": TOKEN}):
            out = mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}})
        res = out["result"]
        text = res["content"][0]["text"]
        return res["isError"], (text if res["isError"] else json.loads(text))

    def test_each_tool(self):
        err, ov = self.call("get_overview")
        self.assertFalse(err)
        self.assertEqual(ov["projects"]["ex"], {"tasks": {"ready": 0, "in_progress": 0, "in_review": 1}, "open_prs": 2, "failing_prs": [7]})
        self.assertEqual([s["id"] for s in ov["needs_you"]], ["w1"])
        self.assertEqual((ov["busy_sessions"], ov["not_running_sessions"]), (1, 1))
        self.assertEqual([s["id"] for s in self.call("list_sessions", project="other")[1]], ["gone1"])
        self.assertEqual(self.call("list_tasks", state="in_review")[1], {"ex": {"in_review": [{"ref": "r1", "key": "EX-1", "title": "One", "url": "https://example.test/EX-1", "kind": None}]}})
        self.assertEqual(self.call("get_task", project="ex", ref="r1")[1]["criteria"], ["AC1 one"])
        self.assertEqual(self.call("get_session_logs", id="live1")[1]["text"], "building 100%\n")
        self.assertEqual([pr["number"] for pr in self.call("list_prs", project="ex")[1]["ex"]], [7, 8])
        self.assertEqual(set(self.call("get_usage")[1]), {"usage", "usage_limits"})

    def test_api_failures_are_tool_errors(self):
        self.assertEqual(self.call("get_task", project="nope", ref="r1"), (True, "HTTP 404: unknown project 'nope'"))
        err, text = self.call("get_task", project="ex", ref="r2")
        self.assertTrue(err)
        self.assertIn("no such task", text)
        self.assertEqual(self.call("get_task", project="ex"), (True, "missing argument(s) ['ref']"))
        self.assertTrue(self.call("list_tasks", state="done")[0])
        self.assertTrue(self.call("list_prs", colour="red")[0])

    def test_as_a_process(self):
        msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_usage", "arguments": {}}}]
        env = dict(os.environ, SWITCHYARD_URL=self.url, SWITCHYARD_TOKEN=TOKEN, PYTHONPATH=ROOT)
        proc = subprocess.run([sys.executable, "-m", "switchyard", "mcp"], input="".join(json.dumps(m) + "\n" for m in msgs) + "not json\n",
                              capture_output=True, text=True, env=env, timeout=30, cwd=self.tmp.name)
        lines = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual([m.get("id") for m in lines], [1, 2, None])
        self.assertFalse(lines[1]["result"]["isError"])
        self.assertEqual(lines[2]["error"]["code"], -32700)


class AskArgv(unittest.TestCase):
    def test_argv(self):
        # AC5: no built-in tools, only Switchyard's MCP server, its tools allowed, never --bare
        cfg = config.AskConfig(model="haiku", max_turns=7, seconds=10)
        argv = ask.build_argv("claude", cfg, "SYSTEM", None)
        self.assertEqual(argv[argv.index("--tools") + 1], "")
        self.assertIn("--strict-mcp-config", argv)
        self.assertEqual(argv[argv.index("--allowedTools") + 1], "mcp__switchyard__*")
        self.assertNotIn("--bare", argv)
        self.assertEqual(json.loads(argv[argv.index("--mcp-config") + 1])["mcpServers"]["switchyard"]["args"], ["-m", "switchyard", "mcp"])
        self.assertIn("--session-id", argv)
        resumed = ask.build_argv("claude", cfg, "SYSTEM", "0f8fad5b-d9cb-469f-a165-70867728950e")
        self.assertEqual(resumed[resumed.index("--resume") + 1], "0f8fad5b-d9cb-469f-a165-70867728950e")
        self.assertNotIn("--session-id", resumed)


class AskEndpoint(Fixture):
    def test_answer_streams(self):
        status, events = self.post({"text": "--help what is in review?", "conversation": None}, origin=self.url)
        self.assertEqual(status, 200)
        self.assertEqual(events, [{"type": "tool", "name": "get_overview"}, {"type": "text", "text": "EX-1 is "},
                                  {"type": "text", "text": "in review."},
                                  {"type": "done", "conversation": "0f8fad5b-d9cb-469f-a165-70867728950e", "error": None}])
        with open(self.record) as f:
            rec = json.load(f)
        self.assertEqual(rec["stdin"], "--help what is in review?")      # the question never reaches argv
        self.assertNotIn("--help what is in review?", rec["argv"])
        self.assertEqual((rec["url"], rec["token"]), (self.url, TOKEN))
        self.assertEqual(os.path.realpath(rec["cwd"]), os.path.realpath(os.path.join(self.tmp.name, "state", "ask")))
        self.assertEqual(rec["argv"][rec["argv"].index("--model") + 1], "haiku")

    def test_follow_up_resumes(self):
        self.post({"text": "and then?", "conversation": "0f8fad5b-d9cb-469f-a165-70867728950e"})
        with open(self.record) as f:
            argv = json.load(f)["argv"]
        self.assertEqual(argv[argv.index("--resume") + 1], "0f8fad5b-d9cb-469f-a165-70867728950e")

    def test_denied_tool_call_is_an_error(self):
        with mock.patch.dict(os.environ, {"FAKE_MODE": "denied"}):
            events = self.post({"text": "q"})[1]
        self.assertEqual(events[-1]["error"], "tool calls denied: mcp__switchyard__get_task")

    def test_refusals(self):
        # AC4
        self.assertEqual(self.post({"text": "q"}, token=None)[0], 401)
        self.assertEqual(self.post({"text": "q"}, origin="http://evil.test")[0], 403)
        self.assertEqual(self.post({"text": "q"}, path="/api/other")[0], 404)
        for bad in ({"text": ""}, {"text": "x" * 4001}, {"text": "q", "conversation": "--resume"}, ["q"], b"nope"):
            self.assertEqual(self.post(bad)[0], 400, bad)
        self.server.asker.lock.acquire()
        try:
            self.assertEqual(self.post({"text": "q"}), (409, {"error": "another question is being answered"}))
        finally:
            self.server.asker.lock.release()
        self.usage[:] = [{"agent": "claude", "window": "five_hour", "used_pct": 80.0, "resets_at": 0, "source": "statusline",
                          "observed_at": int(time.time())}]
        self.c.run_source("claude_usage")
        status, body = self.post({"text": "q"})
        self.assertEqual(status, 429)
        self.assertIn("five_hour usage 80% is at or over the ceiling 80%", body["error"])
        self.usage[0]["observed_at"] = int(time.time()) - 1000          # stale: counts as unknown (D11)
        self.c.run_source("claude_usage")
        self.assertEqual(self.post({"text": "q"})[0], 200)


class AskDisconnect(Fixture):
    def test_closed_page_frees_the_slot_at_once(self):
        # code review P1.6: claude kept the slot until its next write, so the page's next question got 409
        with mock.patch.dict(os.environ, {"FAKE_MODE": "sleep"}):
            raw = json.dumps({"text": "q"}).encode()
            sock = socket.create_connection(("127.0.0.1", self.port))
            sock.sendall(b"POST /api/ask HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n%s: %s\r\nContent-Type: application/json\r\n"
                         b"Content-Length: %d\r\n\r\n" % (self.port, web.TOKEN_HEADER.encode(), TOKEN.encode(), len(raw)) + raw)
            self.assertIn(b"200", sock.recv(64))
            sock.close()
            deadline = time.monotonic() + 3
            status = None
            while time.monotonic() < deadline:
                status = self.post({"text": "q2"})[0] if not self.server.asker.lock.locked() else None
                if status:
                    break
                time.sleep(0.1)
        self.assertEqual(status, 200)


class AskStateDir(Fixture):
    def test_unwritable_state_dir_is_reported(self):
        # code review P1.6: makedirs failed after the 200 headers and the page got an empty stream
        with open(os.path.join(self.tmp.name, "state"), "w"):
            pass                                  # a file where the directory should be
        status, events = self.post({"text": "q"})
        self.assertEqual(status, 200)
        self.assertEqual(len(events), 1)
        self.assertTrue(events[0]["error"].startswith("cannot start claude: "), events)


class AskCrash(Fixture):
    def test_exit_without_result_is_reported(self):
        with mock.patch.dict(os.environ, {"FAKE_MODE": "crash"}):
            status, events = self.post({"text": "q"})
        self.assertEqual(status, 200)
        self.assertEqual(events, [{"type": "done", "conversation": None, "error": "claude exited 3: noise noise boom: not logged in"}])


class AskTimeout(Fixture):
    ask_seconds = 1

    def test_killed_after_seconds(self):
        start = time.monotonic()
        with mock.patch.dict(os.environ, {"FAKE_MODE": "sleep"}):
            status, events = self.post({"text": "q"})
        self.assertLess(time.monotonic() - start, 10)
        self.assertEqual(events, [{"type": "done", "conversation": None, "error": "no answer within 1 s"}])


if __name__ == "__main__":
    unittest.main()
