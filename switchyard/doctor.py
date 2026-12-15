"""`switchyard doctor`: what Switchyard needs, one line per check (design section 9.6).

Checks are data (CHECKS). Command checks run only the tools' own version and status commands: nothing here
opens a Claude or Codex credential file (C1, C2).
"""
import errno
import json
import socket
import subprocess
import sys
import urllib.request
from dataclasses import dataclass
from typing import Callable

from . import config as config_module
from . import endpoint, tracker

TIMEOUT_S = 30


@dataclass(frozen=True)
class Check:
    name: str                          # printed first on its line
    argv: tuple[str, ...]              # command run, exit 0 passes; "{claude}"/"{codex}" is the configured command
    required: bool                     # False: a failure is a warning
    fix: str                           # one line printed when it fails
    test: Callable | None = None       # checks done in Python: test(config) returns None or the failure
    needs: str | None = None           # agent that must be in the config, else the check is skipped
    needs_config: bool = False         # skipped when the config did not parse


def python_version(_config):
    return None if sys.version_info >= (3, 11) else f"Python {sys.version.split()[0]}"


def trackers_answer(config):
    """One `list` per tracker, for its first project: the adapter runs and reaches its tracker."""
    failures, seen = [], set()
    for project in config.projects:
        if project.tracker in seen:
            continue
        seen.add(project.tracker)
        try:
            tracker.list_tasks(config.trackers[project.tracker], project.tracker_project, ("ready",))
        except (tracker.TrackerError, ValueError) as err:
            failures.append(f"{project.tracker} for {project.id}: {err}")
    return "; ".join(failures) or None


def port_free(config):
    """Free, or held by this Switchyard's own serve (it answers with the endpoint file's token)."""
    port = config.server.port
    with socket.socket() as s:
        # as serve binds: http.server.HTTPServer sets allow_reuse_address, so a port whose old connections are
        # in TIME_WAIT after a restart is free for serve and must count as free here
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
            return None
        except OSError as err:
            if err.errno != errno.EADDRINUSE:
                return f"127.0.0.1:{port}: {err}"
    kept = endpoint.read(config.server.state_dir)
    if kept:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/state", headers={"X-Switchyard-Token": kept["token"]})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT_S) as res:
                json.load(res)
            return None
        except (OSError, ValueError):
            pass
    return f"127.0.0.1:{port} is used by another program"


CHECKS: tuple[Check, ...] = (
    Check("python >= 3.11", (), True, "install Python 3.11 or later (tomllib)", test=python_version),
    Check("config", (), True, "run `switchyard init`, or fix the file"),
    Check("git", ("git", "--version"), True, "install git"),
    Check("gh", ("gh", "--version"), True, "install the GitHub CLI (https://cli.github.com)"),
    Check("gh auth", ("gh", "auth", "status"), True, "run `gh auth login`"),
    Check("claude", ("{claude}", "--version"), True, "install Claude Code, then sign in with `claude`", needs="claude"),
    Check("codex", ("{codex}", "--version"), True, "install Codex, or remove [agents.codex] from the config",
          needs="codex"),
    Check("tracker", (), True, "check the adapter's environment (Plane: PLANE_API_KEY, PLANE_BASE_URL, "
          "PLANE_WORKSPACE_SLUG; for the service, ~/.config/switchyard/env)", test=trackers_answer, needs_config=True),
    Check("port", (), True, "set another [server] port, or stop the program that holds it", test=port_free,
          needs_config=True),
)


def run_command(argv):
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=TIMEOUT_S, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as err:
        return str(err)
    if proc.returncode != 0:
        return f"exit {proc.returncode}: {(proc.stderr or proc.stdout).strip()[-200:]}"
    return None


def run(path, out=sys.stdout):
    try:
        config, config_error = config_module.load(path), None
    except config_module.ConfigError as err:
        config, config_error = None, str(err)
    failed = 0
    for check in CHECKS:
        if check.name == "config":
            problem = config_error
        elif (check.needs_config or check.needs) and config is None:
            out.write(f"skip  {check.name}: no valid config\n")
            continue
        elif check.needs and check.needs not in config.agents:
            if check.needs == "claude":        # the Ask box and every stage need it
                problem = "no [agents.claude] in the config"
            else:
                continue
        elif check.test:
            problem = check.test(config)
        else:
            argv = [config.agents[check.needs].command if a == f"{{{check.needs}}}" else a for a in check.argv]
            problem = run_command(argv)
        if problem is None:
            out.write(f"ok    {check.name}\n")
        else:
            failed += check.required
            out.write(f"{'FAIL' if check.required else 'warn'}  {check.name}: {problem}\n      fix: {check.fix}\n")
    return 1 if failed else 0
