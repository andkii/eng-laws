"""Tests for `python3 -m switchyard serve`: exit codes for an invalid config and a port already in use.
Run: python3 -m unittest discover -s tests -v
"""
import os
import socket
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")

CONFIG = """
[server]
port = {port}
state_dir = "{repo}/state"
[usage]
ceiling_pct = {{ five_hour = 80, seven_day = 85 }}
max_age_s = 900
[agents.claude]
command = "claude"
[trackers.t]
command = ["true"]
[[projects]]
id = "ex"
repo = "{repo}"
default_branch = "main"
tracker = "t"
tracker_project = "P"
"""


class Main(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "switchyard.toml")

    def tearDown(self):
        self.tmp.cleanup()

    def serve(self):
        return subprocess.run([sys.executable, "-m", "switchyard", "serve", "--config", self.path], cwd=ROOT,
                              capture_output=True, text=True, timeout=30)

    def test_invalid_config_exits_2(self):
        with open(self.path, "w") as f:
            f.write("[servr]\n")
        proc = self.serve()
        self.assertEqual(proc.returncode, 2)
        self.assertIn("invalid config", proc.stderr)

    def test_port_in_use_exits_1(self):
        with socket.socket() as taken:
            taken.bind(("127.0.0.1", 0))
            taken.listen()
            with open(self.path, "w") as f:
                f.write(CONFIG.format(port=taken.getsockname()[1], repo=self.tmp.name))
            proc = self.serve()
        self.assertEqual(proc.returncode, 1)
        self.assertIn("switchyard:", proc.stderr)


if __name__ == "__main__":
    unittest.main()
