"""Tests for switchyard/config.py. The example config in the design (section 6.1) must parse.
Run: python3 -m unittest discover -s tests -v
"""
import copy
import os
import re
import sys
import tempfile
import tomllib
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, ROOT)

from switchyard import config  # noqa: E402

DESIGN = os.path.join(ROOT, "docs", "designs", "switchyard.md")


class Config(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = self.tmp.name
        self.raw = {
            "usage": {"ceiling_pct": {"five_hour": 80, "seven_day": 85}, "max_age_s": 900},
            "agents": {"claude": {"command": "claude"}},
            "trackers": {"plane": {"command": ["python3", "adapter.py"]}},
            "projects": [{"id": "ex", "repo": self.repo, "default_branch": "main", "tracker": "plane",
                          "tracker_project": "P"}],
        }

    def tearDown(self):
        self.tmp.cleanup()

    def changed(self, edit):
        raw = copy.deepcopy(self.raw)
        edit(raw)
        return raw

    def test_minimal(self):
        cfg = config.parse(self.raw)
        self.assertEqual(cfg.server.port, 8790)
        self.assertEqual(cfg.usage.ceiling_pct, {"five_hour": 80.0, "seven_day": 85.0})
        self.assertIsNone(cfg.usage.claude_snapshot)
        self.assertEqual(cfg.trackers["plane"], ("python3", "adapter.py"))
        self.assertEqual((cfg.projects[0].id, cfg.projects[0].author), ("ex", "claude"))
        self.assertEqual(cfg.server.state_dir, os.path.expanduser("~/.local/state/switchyard"))
        self.assertEqual(cfg.ask, config.AskConfig(model="sonnet", max_turns=15, seconds=180))

    def test_ask_and_state_dir(self):
        raw = self.changed(lambda r: r.update(ask={"model": "haiku", "seconds": 60}, server={"state_dir": "~/sy"}))
        cfg = config.parse(raw)
        self.assertEqual(cfg.ask, config.AskConfig(model="haiku", max_turns=15, seconds=60))
        self.assertEqual(cfg.server.state_dir, os.path.expanduser("~/sy"))

    def test_design_example_parses(self):
        with open(DESIGN) as f:
            block = re.search(r"```toml\n(.*?)```", f.read(), re.S).group(1)
        raw = tomllib.loads(block.replace('"/abs/path/to/checkout"', f'"{self.repo}"'))
        cfg = config.parse(raw)
        self.assertEqual(set(cfg.agents), {"claude", "codex"})
        self.assertEqual(cfg.projects[0].repo, os.path.normpath(self.repo))

    def test_snapshot_path_expanded(self):
        raw = self.changed(lambda r: r["usage"].update(claude_snapshot="~/snap.json"))
        self.assertEqual(config.parse(raw).usage.claude_snapshot, os.path.expanduser("~/snap.json"))

    def test_rejected(self):
        cases = {
            r"unknown key\(s\) servr": lambda r: r.update(servr={}),
            r"\[usage\]: unknown key": lambda r: r["usage"].update(ceiling=1),
            r"\[limits\]: unknown key": lambda r: r.update(limits={"max_paralel": 2}),
            r"\[laws\]: unknown key": lambda r: r.update(laws={"path": "x"}),
            "missing ceiling_pct": lambda r: r["usage"].pop("ceiling_pct"),
            "ceiling_pct.five_hour": lambda r: r["usage"]["ceiling_pct"].update(five_hour=0),
            "ceiling_pct.seven_day": lambda r: r["usage"]["ceiling_pct"].update(seven_day=101),
            "max_age_s must be positive": lambda r: r["usage"].update(max_age_s=0),
            r"\[server\].port": lambda r: r.update(server={"port": True}),
            r"\[server\].state_dir": lambda r: r.update(server={"state_dir": ""}),
            r"\[ask\]: unknown key": lambda r: r.update(ask={"turns": 3}),
            r"\[ask\].max_turns must be a positive integer": lambda r: r.update(ask={"max_turns": 0}),
            r"\[ask\].seconds must be a positive integer": lambda r: r.update(ask={"seconds": True}),
            r"\[ask\].model": lambda r: r.update(ask={"model": ""}),
            "unknown agent": lambda r: r["agents"].update(gemini={"command": "g"}),
            r"\[agents.claude\]: missing command": lambda r: r["agents"]["claude"].pop("command"),
            "at least one agent": lambda r: r.update(agents={}),
            "non-empty list of strings": lambda r: r["trackers"]["plane"].update(command=[]),
            "at least one project": lambda r: r.update(projects=[]),
            "repo must be an absolute path": lambda r: r["projects"][0].update(repo="relative/dir"),
            "existing directory": lambda r: r["projects"][0].update(repo=os.path.join(self.repo, "missing")),
            "not defined in \\[trackers\\]": lambda r: r["projects"][0].update(tracker="jira"),
            "author 'codex' is not defined": lambda r: r["projects"][0].update(author="codex"),
            "duplicate id": lambda r: r["projects"].append(dict(r["projects"][0])),
            r"\[\[projects\]\] 'ex': unknown key": lambda r: r["projects"][0].update(tracker_projekt="P"),
        }
        for message, edit in cases.items():
            with self.subTest(message=message):
                with self.assertRaisesRegex(config.ConfigError, message):
                    config.parse(self.changed(edit))

    def test_load_errors(self):
        bad = os.path.join(self.repo, "bad.toml")
        with open(bad, "w") as f:
            f.write("port = = 1")
        with self.assertRaises(config.ConfigError):
            config.load(bad)
        with self.assertRaises(config.ConfigError):
            config.load(os.path.join(self.repo, "missing.toml"))


if __name__ == "__main__":
    unittest.main()
