"""Refresh the read-only sources, each in its own thread on its own interval, and hold the dashboard state (P1).
A slow source (a tracker paging through a large project) never delays another.

Nothing here is stored: every value comes from its source of truth on each refresh (design D5).
"""
import json
import os
import sys
import threading
import time
from dataclasses import asdict

from . import githost, tracker
from .drivers import claude, codex

# Seconds from the start of one refresh of a source to the start of the next. Sessions and the snapshot file
# are cheap local reads; a Codex probe starts `codex app-server`. Tasks: one tracker `list` per project per
# refresh; the Plane adapter spends 3 requests plus one per 100 work items on it, against Plane's default limit
# of 60 requests a minute per API key (API_KEY_RATE_LIMIT), which the owner's other tools share.
INTERVALS = {"hand_sessions": 10, "claude_usage": 10, "tasks": 60, "prs": 60, "codex_usage": 300}
# Readings a failed refresh must not leave on the page: a failed probe is an unknown reading (design D11).
CLEARED_ON_ERROR = {"claude_usage", "codex_usage"}


def log(message):
    print(time.strftime("%H:%M:%S"), message, file=sys.stderr, flush=True)


def describe(err):
    """A source's failure as one line. Every exception is caught at the source boundary: an uncaught one
    would end the source's thread and leave its panel frozen with no error shown."""
    expected = isinstance(err, (RuntimeError, OSError, ValueError))
    return str(err) if expected else f"{type(err).__name__}: {err}"


def project_of(cwd, projects):
    """The project whose main checkout contains cwd (its worktrees included), longest match first.
    Both sides are resolved paths: config stores realpath(repo)."""
    cwd = os.path.realpath(cwd)
    best = None
    for project in projects:
        if cwd == project.repo or cwd.startswith(project.repo + "/"):
            if best is None or len(project.repo) > len(best.repo):
                best = project
    return best.id if best else None


class Collector:
    def __init__(self, config, sources=None):
        self.config = config
        self.sources = sources if sources is not None else self.default_sources()
        self.values, self.errors, self.refreshed_at = {}, {}, {}
        self.version = 0
        self.cond = threading.Condition()

    def default_sources(self):
        agents, projects, usage = self.config.agents, self.config.projects, self.config.usage
        sources = {"tasks": self.read_tasks, "prs": self.read_prs}
        if "claude" in agents:
            sources["hand_sessions"] = lambda: [dict(asdict(s), project=project_of(s.cwd, projects))
                                                for s in claude.hand_sessions(agents["claude"].command)]
            if usage.claude_snapshot:
                sources["claude_usage"] = lambda: [asdict(r) for r in claude.read_statusline_snapshot(usage.claude_snapshot)]
        if "codex" in agents:
            sources["codex_usage"] = lambda: [asdict(r) for r in codex.probe_usage(agents["codex"].command)]
        return sources

    def read_tasks(self):
        out = {}
        for project in self.config.projects:
            command = self.config.trackers[project.tracker]
            try:
                by_state = tracker.list_tasks(command, project.tracker_project, tracker.STATES)
                out[project.id] = {state: [asdict(t) for t in tasks] for state, tasks in by_state.items()}
            except Exception as err:
                log(f"tasks for {project.id}: {describe(err)}")
                out[project.id] = {"error": describe(err)}
        return out

    def read_prs(self):
        out = {}
        for project in self.config.projects:
            try:
                out[project.id] = [asdict(pr) for pr in githost.open_prs(project.repo)]
            except Exception as err:
                log(f"pull requests for {project.id}: {describe(err)}")
                out[project.id] = {"error": describe(err)}
        return out

    def run_source(self, name):
        try:
            value, error = self.sources[name](), None
        except Exception as err:
            error = describe(err)
            value = None if name in CLEARED_ON_ERROR else self.values.get(name)
            log(f"{name}: {error}")
        with self.cond:
            changed = (json.dumps(value, sort_keys=True) != json.dumps(self.values.get(name), sort_keys=True)
                       or error != self.errors.get(name))
            self.values[name] = value
            if error:
                self.errors[name] = error
            else:
                self.errors.pop(name, None)
                self.refreshed_at[name] = int(time.time())
            if changed:
                self.version += 1
                self.cond.notify_all()

    def loop(self, name):
        while True:
            started = time.monotonic()
            self.run_source(name)
            time.sleep(max(0.0, INTERVALS[name] - (time.monotonic() - started)))

    def start(self):
        for name in self.sources:
            threading.Thread(target=self.loop, args=(name,), name=f"collector-{name}", daemon=True).start()

    def state(self):
        with self.cond:
            return self.version, {
                "server_time": int(time.time()),
                "projects": [{"id": p.id, "repo": p.repo, "default_branch": p.default_branch, "tracker": p.tracker}
                             for p in self.config.projects],
                "hand_sessions": self.values.get("hand_sessions") or [],
                "tasks": self.values.get("tasks") or {},
                "prs": self.values.get("prs") or {},
                "usage": (self.values.get("claude_usage") or []) + (self.values.get("codex_usage") or []),
                "usage_limits": {"ceiling_pct": self.config.usage.ceiling_pct, "max_age_s": self.config.usage.max_age_s},
                "errors": dict(self.errors),
                "refreshed_at": dict(self.refreshed_at),
            }

    def wait(self, version, timeout):
        """Block until the state changes past `version` or `timeout` passes; return the current state."""
        with self.cond:
            self.cond.wait_for(lambda: self.version != version, timeout=timeout)
        return self.state()
