"""Tests for P1.7 (design section 9.6): endpoint file and stable token, `mcp` finding the server, `init`,
`doctor`, `service install` and the command line. Run: python3 -m unittest discover -s tests -v
"""
import io
import json
import os
import socket
import stat
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from switchyard import __main__ as cli  # noqa: E402
from switchyard import config, doctor, endpoint, init, mcp, service  # noqa: E402
from test_switchyard_web import write_exe  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def config_text(port, repo, state_dir, tracker='["true"]', extra=""):
    return f"""
[server]
port = {port}
state_dir = "{state_dir}"
[usage]
ceiling_pct = {{ five_hour = 80, seven_day = 85 }}
max_age_s = 900
[agents.claude]
command = "claude"
{extra}
[trackers.t]
command = {tracker}
[[projects]]
id = "ex"
repo = "{repo}"
default_branch = "main"
tracker = "t"
tracker_project = "P"
"""


class Temp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.state = os.path.join(self.dir, "state")
        self.config = os.path.join(self.dir, "switchyard.toml")

    def tearDown(self):
        self.tmp.cleanup()

    def write_config(self, **kw):
        with open(self.config, "w") as f:
            f.write(config_text(kw.pop("port", 8790), self.dir, self.state, **kw))


class Endpoint(Temp):
    def test_write_is_private_and_atomic(self):
        endpoint.write(self.state, "http://127.0.0.1:1", "t1")
        self.assertEqual(stat.S_IMODE(os.stat(endpoint.path(self.state)).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.state).st_mode), 0o700)
        endpoint.write(self.state, "http://127.0.0.1:2", "t1")
        self.assertEqual(os.listdir(self.state), ["endpoint"])          # no temporary file left behind
        self.assertEqual(endpoint.read(self.state), {"url": "http://127.0.0.1:2", "token": "t1"})

    def test_serve_reuses_its_token(self):
        # AC4: two starts, one token; the endpoint file names the URL the server listens on
        port = free_port()
        self.write_config(port=port)
        tokens, opened = [], []
        for _ in range(2):
            proc = subprocess.Popen([sys.executable, "-m", "switchyard", "serve", "--config", self.config], cwd=ROOT,
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
            try:
                lines = [proc.stdout.readline() for _ in range(2)]
            finally:
                proc.terminate()
                proc.wait(timeout=10)
                proc.stdout.close()
            opened.append(lines[1].split()[1])
            tokens.append(endpoint.read(self.state)["token"])
        self.assertEqual(tokens[0], tokens[1])
        self.assertGreaterEqual(len(tokens[0]), 32)
        # printed only when new: a service's output goes to the journal (code review P1.7)
        self.assertEqual(opened, [f"http://127.0.0.1:{port}/#{tokens[0]}", f"http://127.0.0.1:{port}/"])
        url = subprocess.run([sys.executable, "-m", "switchyard", "url", "--config", self.config], cwd=ROOT,
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(url.stdout.strip(), f"http://127.0.0.1:{port}/#{tokens[0]}")
        self.assertEqual(endpoint.read(self.state)["url"], f"http://127.0.0.1:{port}")


class McpLocate(Temp):
    def setUp(self):
        super().setUp()
        self.write_config()
        patcher = mock.patch.object(mcp, "config_path", self.config)
        patcher.start()
        self.addCleanup(patcher.stop)

    def locate(self, env):
        with mock.patch.dict(os.environ, env, clear=True):
            return mcp.locate()

    def test_environment_first(self):
        endpoint.write(self.state, "http://file", "file-token")
        self.assertEqual(self.locate({"SWITCHYARD_URL": "http://env", "SWITCHYARD_TOKEN": "e"}), ("http://env", "e"))

    def test_endpoint_file(self):
        endpoint.write(self.state, "http://127.0.0.1:9", "file-token")
        self.assertEqual(self.locate({}), ("http://127.0.0.1:9", "file-token"))

    def test_clear_errors(self):
        with self.assertRaisesRegex(mcp.ApiError, "set both SWITCHYARD_URL and SWITCHYARD_TOKEN"):
            self.locate({"SWITCHYARD_URL": "http://env"})
        with self.assertRaisesRegex(mcp.ApiError, "no endpoint file at .*: start switchyard serve"):
            self.locate({})
        with mock.patch.object(mcp, "config_path", os.path.join(self.dir, "missing.toml")):
            with self.assertRaisesRegex(mcp.ApiError, "invalid config"):
                self.locate({})

    def test_server_not_running(self):
        url = f"http://127.0.0.1:{free_port()}"
        endpoint.write(self.state, url, "file-token")
        with mock.patch.dict(os.environ, {}, clear=True):
            res = mcp.call_tool(mcp.TOOLS[0], {})
        self.assertTrue(res["isError"])
        self.assertEqual(res["content"][0]["text"], f"switchyard serve is not running at {url}")


class Init(Temp):
    def answers(self, *values):
        it = iter(values)
        return lambda prompt: next(it)

    def test_writes_a_config_load_accepts(self):
        repo2 = os.path.join(self.dir, "two")
        os.mkdir(repo2)
        ask = self.answers("x", "8791",                         # a bad port, then a good one
                           "", "ex", "/no/such/dir", self.dir, "", "P1",   # no project yet is refused
                           "ex", "two", repo2, "trunk", "P2",          # a duplicate id is refused
                           "")
        with mock.patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(init.run(self.config, ask=ask), 0)
        cfg = config.load(self.config)
        self.assertEqual(cfg.server.port, 8791)
        self.assertEqual([(p.id, p.repo, p.default_branch, p.tracker_project) for p in cfg.projects],
                         [("ex", os.path.normpath(self.dir), "main", "P1"), ("two", repo2, "trunk", "P2")])
        self.assertEqual(cfg.trackers["plane"], (sys.executable, "-m", "switchyard.adapters.plane"))
        self.assertEqual(cfg.usage.ceiling_pct, {"five_hour": 80.0, "seven_day": 85.0})
        for refused in ("a port number", "at least one project", "an existing directory", "already used"):
            self.assertIn(refused, out.getvalue())

    def test_branch_offered_from_origin_head(self):
        subprocess.run(["git", "init", "-q", self.dir], check=True)
        subprocess.run(["git", "-C", self.dir, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk"],
                       check=True)
        self.assertEqual(init.detected_branch(self.dir), "trunk")

    def test_branch_without_origin_head(self):
        # a repository made with `git remote add` has no origin/HEAD (seen on the owner's host)
        subprocess.run(["git", "init", "-q", self.dir], check=True)
        self.assertIsNone(init.detected_branch(self.dir))
        git = ["git", "-C", self.dir, "-c", "user.name=t", "-c", "user.email=t@example.test"]
        subprocess.run(git + ["commit", "-q", "--allow-empty", "-m", "x"], check=True)
        subprocess.run(git + ["update-ref", "refs/remotes/origin/master", "HEAD"], check=True)
        self.assertEqual(init.detected_branch(self.dir), "master")
        subprocess.run(git + ["update-ref", "refs/remotes/origin/main", "HEAD"], check=True)
        self.assertIsNone(init.detected_branch(self.dir))           # both: no basis to choose

    def test_never_overwrites(self):
        with open(self.config, "w") as f:
            f.write("keep")
        with mock.patch("sys.stderr", io.StringIO()) as err:
            self.assertEqual(init.run(self.config, ask=self.answers()), 1)
        self.assertIn("not overwritten", err.getvalue())
        with open(self.config) as f:
            self.assertEqual(f.read(), "keep")


FAKE_TOOL = """
import json, os, sys
with open(os.environ["DOCTOR_RECORD"], "a") as f:
    f.write(json.dumps([os.path.basename(sys.argv[0])] + sys.argv[1:]) + "\\n")
sys.exit(1 if os.path.basename(sys.argv[0]) in os.environ.get("DOCTOR_FAIL", "").split(",") else 0)
"""

FAKE_TRACKER = """
import json, os, sys
request = json.load(sys.stdin)
if os.environ.get("DOCTOR_TRACKER_FAIL"):
    sys.stderr.write("PLANE_API_KEY is not set"); sys.exit(1)
print(json.dumps({"tasks": {s: [] for s in request["states"]}}))
"""


class Doctor(Temp):
    def setUp(self):
        super().setUp()
        self.bin = os.path.join(self.dir, "bin")
        os.mkdir(self.bin)
        for name in ("git", "gh", "claude", "codex"):
            write_exe(self.bin, name, FAKE_TOOL)
        tracker = write_exe(self.dir, "tracker", FAKE_TRACKER)
        self.record = os.path.join(self.dir, "record")
        self.tracker = json.dumps([tracker])

    def run_doctor(self, fail="", tracker_fail="", **kw):
        self.write_config(port=free_port(), tracker=self.tracker, **kw)
        env = {"PATH": self.bin, "DOCTOR_RECORD": self.record, "DOCTOR_FAIL": fail, "DOCTOR_TRACKER_FAIL": tracker_fail}
        out = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True):
            code = doctor.run(self.config, out=out)
        with open(self.record) as f:
            ran = [json.loads(line) for line in f]
        os.unlink(self.record)
        return code, out.getvalue().splitlines(), ran

    def test_all_pass_and_commands_run(self):
        code, lines, ran = self.run_doctor()
        self.assertEqual(code, 0, lines)
        self.assertEqual([line.split()[0] for line in lines], ["ok"] * 8)    # codex is not configured: no line
        self.assertEqual(ran, [["git", "--version"], ["gh", "--version"], ["gh", "auth", "status"],
                               ["claude", "--version"]])                     # AC3: nothing else, no credential file

    def test_codex_checked_when_configured(self):
        code, lines, ran = self.run_doctor(extra='[agents.codex]\ncommand = "codex"')
        self.assertEqual(code, 0, lines)
        self.assertIn(["codex", "--version"], ran)
        self.assertIn("ok    codex", lines)

    def test_failures(self):
        code, lines, _ = self.run_doctor(fail="gh", tracker_fail="1")
        self.assertEqual(code, 1)
        text = "\n".join(lines)
        self.assertIn("FAIL  gh: exit 1", text)
        self.assertIn("FAIL  gh auth: exit 1", text)
        self.assertIn("fix: run `gh auth login`", text)
        self.assertIn("FAIL  tracker: t for ex: list: exit 1: PLANE_API_KEY is not set", text)

    def test_port(self):
        with socket.socket() as taken:
            taken.bind(("127.0.0.1", 0))
            taken.listen()
            port = taken.getsockname()[1]
            self.write_config(port=port)
            cfg = config.load(self.config)
            self.assertEqual(doctor.port_free(cfg), f"127.0.0.1:{port} is used by another program")

    def test_port_after_restart(self):
        # cold verifier P1.7: a just-stopped serve leaves TIME_WAIT connections; serve can bind again, so must doctor
        listener = socket.socket()
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        client = socket.create_connection(("127.0.0.1", port))
        accepted, _ = listener.accept()
        accepted.close()                       # the server side closes first: its end goes to TIME_WAIT
        client.close()
        listener.close()
        self.write_config(port=port)
        self.assertIsNone(doctor.port_free(config.load(self.config)))

    def test_invalid_config(self):
        with open(self.config, "w") as f:
            f.write("[servr]\n")
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"PATH": self.bin, "DOCTOR_RECORD": self.record}, clear=True):
            self.assertEqual(doctor.run(self.config, out=out), 1)
        text = out.getvalue()
        self.assertRegex(text, r"FAIL  config: .*unknown key\(s\) servr")
        for skipped in ("claude", "codex", "tracker", "port"):
            self.assertIn(f"skip  {skipped}: no valid config", text)


class Service(Temp):
    def setUp(self):
        super().setUp()
        self.comm = os.path.join(self.dir, "comm")
        patcher = mock.patch.dict(os.environ, {"HOME": self.dir, "PATH": "/usr/bin:/mnt/c/Program Files/A"})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.unit = os.path.join(self.dir, ".config", "systemd", "user", "switchyard.service")

    def install(self, init_name):
        with open(self.comm, "w") as f:
            f.write(init_name + "\n")
        with mock.patch("sys.stdout", io.StringIO()) as out, mock.patch("sys.stderr", io.StringIO()) as err:
            code = service.install("~/switchyard.toml", comm_path=self.comm)
        return code, out.getvalue() + err.getvalue()

    def test_no_systemd_writes_nothing(self):
        code, text = self.install("init")
        self.assertEqual(code, 1)
        self.assertIn("systemd is not PID 1", text)
        self.assertIn("Nothing written", text)
        self.assertFalse(os.path.exists(os.path.dirname(self.unit)))

    def test_writes_unit_and_prints_commands(self):
        code, text = self.install("systemd")
        self.assertEqual(code, 0)
        with open(self.unit) as f:
            unit = f.read()
        self.assertIn(f'"serve" "--config" "{self.dir}/switchyard.toml"', unit)
        self.assertIn('Environment="PATH=/usr/bin:/mnt/c/Program Files/A"', unit)
        self.assertIn(f"EnvironmentFile=-{self.dir}/.config/switchyard/env", unit)
        self.assertIn("systemctl --user enable --now switchyard", text)
        code, text = self.install("systemd")
        self.assertEqual(code, 1)
        self.assertIn("not overwritten", text)

    def test_checkout_unit_sets_pythonpath(self):
        # code review P1.7: from a checkout, `python -m switchyard` in a unit started in / found no package
        with mock.patch.object(service.shutil, "which", return_value=None):
            unit = service.unit_text("/c.toml", "/usr/bin")
        self.assertIn(f'Environment="PYTHONPATH={service.PACKAGE_PARENT}"', unit)
        self.assertIn(f'ExecStart="{sys.executable}" "-m" "switchyard" "serve"', unit)
        with mock.patch.object(service.shutil, "which", return_value="/bin/switchyard"):
            self.assertNotIn("PYTHONPATH", service.unit_text("/c.toml", "/usr/bin"))

    def test_quoting(self):
        self.assertEqual(service.quoted('a b%c"d\\e'), '"a b%%c\\"d\\\\e"')


class Cli(unittest.TestCase):
    def test_help_lists_commands(self):
        proc = subprocess.run([sys.executable, "-m", "switchyard", "--help"], cwd=ROOT, capture_output=True, text=True,
                              timeout=30)
        self.assertEqual(proc.returncode, 0)
        for name in ("serve", "mcp", "init", "doctor", "url", "service"):
            self.assertIn(name, proc.stdout)

    def test_mcp_takes_config(self):
        with mock.patch.object(mcp, "main") as main, mock.patch.object(mcp, "config_path", "unset"):
            self.assertEqual(cli.main(["mcp", "--config", "/x/sy.toml"]), 0)
            self.assertEqual(mcp.config_path, "/x/sy.toml")
        main.assert_called_once()

    def test_package_data_declared(self):
        with open(os.path.join(ROOT, "pyproject.toml"), "rb") as f:
            project = tomllib.load(f)
        self.assertEqual(project["project"]["dependencies"], [])
        self.assertEqual(project["project"]["scripts"], {"switchyard": "switchyard.__main__:main"})
        for pattern in project["tool"]["setuptools"]["package-data"]["switchyard"]:
            self.assertTrue(os.listdir(os.path.join(ROOT, "switchyard", os.path.dirname(pattern))))


if __name__ == "__main__":
    unittest.main()
