"""Tests for switchyard/collector.py: project matching, refresh bookkeeping, change notification.
Run: python3 -m unittest discover -s tests -v
"""
import json
import os
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from switchyard import collector, config  # noqa: E402
from switchyard.model import Project  # noqa: E402

STATE_KEYS = {"projects", "hand_sessions", "tasks", "prs", "usage"}


def project(pid, repo):
    return Project(id=pid, repo=repo, default_branch="main", tracker="t", tracker_project="P")


class ProjectOf(unittest.TestCase):
    def test_symlinked_repo(self):
        # code review P1: a repo configured through a symlink must still match the canonical session cwd
        with tempfile.TemporaryDirectory() as tmp:
            real = os.path.join(tmp, "real")
            os.makedirs(os.path.join(real, "app", "sub"))
            os.symlink(real, os.path.join(tmp, "link"))
            cfg = make_config(os.path.join(tmp, "link", "app"), ["true"])
            self.assertEqual(collector.project_of(os.path.join(real, "app", "sub"), cfg.projects), "ex")
            self.assertEqual(collector.project_of(os.path.join(tmp, "link", "app", "sub"), cfg.projects), "ex")

    def test_match(self):
        projects = [project("a", "/w/a"), project("ab", "/w/ab"), project("sub", "/w/a/sub")]
        cases = {"/w/a": "a", "/w/a/.claude/worktrees/x": "a", "/w/ab/src": "ab", "/w/a/sub/x": "sub",
                 "/w/abc": None, "/w": None, "/other": None}
        for cwd, expected in cases.items():
            with self.subTest(cwd=cwd):
                self.assertEqual(collector.project_of(cwd, projects), expected)


def make_config(repo, tracker_command, **usage):
    return config.parse({
        "usage": {"ceiling_pct": {"five_hour": 80, "seven_day": 85}, "max_age_s": 900, **usage},
        "agents": {"claude": {"command": "claude"}},
        "trackers": {"t": {"command": tracker_command}},
        "projects": [{"id": "ex", "repo": repo, "default_branch": "main", "tracker": "t", "tracker_project": "P"}],
    })


class Bookkeeping(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = make_config(self.tmp.name, ["true"])
        self.value = [1]
        self.fail = None

        def source():
            if self.fail:
                raise RuntimeError(self.fail)
            return list(self.value)

        self.c = collector.Collector(self.cfg, sources={"hand_sessions": source})

    def tearDown(self):
        self.tmp.cleanup()

    def test_state_keys(self):
        _, state = self.c.state()
        self.assertTrue(STATE_KEYS <= set(state))

    def test_version_moves_only_on_change(self):
        self.c.run_source("hand_sessions")
        v1, state = self.c.state()
        self.assertEqual(state["hand_sessions"], [1])
        self.c.run_source("hand_sessions")
        self.assertEqual(self.c.state()[0], v1)
        self.value = [2]
        self.c.run_source("hand_sessions")
        self.assertEqual(self.c.state()[0], v1 + 1)

    def test_error_keeps_last_value_then_clears(self):
        self.c.run_source("hand_sessions")
        self.fail = "claude agents: exit 1"
        self.c.run_source("hand_sessions")
        v, state = self.c.state()
        self.assertEqual(state["hand_sessions"], [1])
        self.assertEqual(state["errors"], {"hand_sessions": "claude agents: exit 1"})
        self.c.run_source("hand_sessions")
        self.assertEqual(self.c.state()[0], v)
        self.fail = None
        self.c.run_source("hand_sessions")
        self.assertEqual(self.c.state()[1]["errors"], {})

    def test_unexpected_exception_is_recorded_not_raised(self):
        # code review P1: an AttributeError from a parser ended the source's thread for good
        def broken():
            return [].get("x")
        c = collector.Collector(self.cfg, sources={"hand_sessions": broken})
        c.run_source("hand_sessions")
        self.assertIn("AttributeError", c.state()[1]["errors"]["hand_sessions"])

    def test_failed_usage_refresh_drops_the_reading(self):
        # design D11: a failed probe counts as an unknown reading; the last value must not stay on the page
        reading = {"agent": "codex", "window": "five_hour", "used_pct": 40.0}
        fail = []

        def probe():
            if fail:
                raise RuntimeError("app-server: no answer")
            return [reading]
        c = collector.Collector(self.cfg, sources={"codex_usage": probe, "hand_sessions": lambda: [1]})
        c.run_source("codex_usage")
        c.run_source("hand_sessions")
        self.assertEqual(c.state()[1]["usage"], [reading])
        fail.append(True)
        c.run_source("codex_usage")
        self.assertEqual(c.state()[1]["usage"], [])
        self.assertIn("codex_usage", c.state()[1]["errors"])

    def test_wait_wakes_on_change(self):
        version, _ = self.c.state()
        self.value = [3]
        threading.Timer(0.2, self.c.run_source, ["hand_sessions"]).start()
        start = time.monotonic()
        new_version, state = self.c.wait(version, 5)
        self.assertLess(time.monotonic() - start, 2)
        self.assertNotEqual(new_version, version)
        self.assertEqual(state["hand_sessions"], [3])

    def test_wait_times_out(self):
        version, _ = self.c.state()
        start = time.monotonic()
        self.assertEqual(self.c.wait(version, 0.3)[0], version)
        self.assertGreaterEqual(time.monotonic() - start, 0.25)


class Threads(unittest.TestCase):
    def test_start_runs_every_source_in_its_own_thread(self):
        with tempfile.TemporaryDirectory() as tmp:
            slow_started, fast_done = threading.Event(), threading.Event()

            def slow():
                slow_started.set()
                time.sleep(3)
                return []

            def fast():
                fast_done.set()
                return [1]

            c = collector.Collector(make_config(tmp, ["true"]), sources={"tasks": slow, "hand_sessions": fast})
            c.start()
            self.assertTrue(slow_started.wait(2))
            self.assertTrue(fast_done.wait(2))         # not held up by the slow source
            names = {t.name for t in threading.enumerate()}
            self.assertTrue({"collector-tasks", "collector-hand_sessions"} <= names)


class DefaultSources(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_snapshot_source_only_when_configured(self):
        without = collector.Collector(make_config(self.tmp.name, ["true"]))
        self.assertNotIn("claude_usage", without.sources)
        self.assertNotIn("codex_usage", without.sources)
        snap = os.path.join(self.tmp.name, "snap.json")
        with_snapshot = collector.Collector(make_config(self.tmp.name, ["true"], claude_snapshot=snap))
        self.assertIn("claude_usage", with_snapshot.sources)

    def test_tracker_failure_is_per_project(self):
        script = os.path.join(self.tmp.name, "tracker.py")
        with open(script, "w") as f:
            f.write("import sys\nsys.stderr.write('token rejected')\nsys.exit(1)\n")
        c = collector.Collector(make_config(self.tmp.name, [sys.executable, script]))
        c.run_source("tasks")
        _, state = c.state()
        self.assertIn("token rejected", state["tasks"]["ex"]["error"])
        self.assertEqual(state["errors"], {})

    def test_tasks_by_state(self):
        script = os.path.join(self.tmp.name, "tracker.py")
        task = {"ref": "r", "key": "EX-1", "title": "t", "url": "u", "state": "s", "kind": None, "brief": "b",
                "criteria": ["c"], "plan_approved": False}
        with open(script, "w") as f:
            f.write("import json, sys\nreq = json.load(sys.stdin)\n"
                    f"print(json.dumps({{'tasks': {{s: [dict({task!r}, state=s)] for s in req['states']}}}}))\n")
        c = collector.Collector(make_config(self.tmp.name, [sys.executable, script]))
        c.run_source("tasks")
        tasks = c.state()[1]["tasks"]["ex"]
        self.assertEqual({s: [t["state"] for t in tasks[s]] for s in tasks},
                         {"ready": ["ready"], "in_progress": ["in_progress"], "in_review": ["in_review"]})
        json.dumps(c.state()[1])     # the state is JSON-serialisable


if __name__ == "__main__":
    unittest.main()
