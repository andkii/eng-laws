"""Parse switchyard.toml into config dataclasses and reject invalid config at start.

Design: docs/designs/switchyard.md section 6.1. Keys the design defines for later phases are accepted
but their values are not yet validated; any other key is an error, so a typo does not pass silently.
"""
import os
import tomllib
from dataclasses import dataclass

from .model import AGENT_NAMES, AgentConfig, Project

SECTIONS = {
    "server": {"port", "state_dir"},
    "usage": {"ceiling_pct", "max_age_s", "claude_snapshot"},
    "limits": {"max_parallel", "max_parallel_per_agent", "max_diff_bytes"},              # P2/P3
    "agents": None,          # one table per agent, AGENT_KEYS
    "trackers": None,        # one table per tracker, TRACKER_KEYS
    "projects": None,        # array of tables, PROJECT_KEYS
    "pipelines": None,       # P2
    "laws": {"repo", "file"},                                                            # P4
    "ask": {"model", "max_turns", "seconds"},
}
DEFAULT_PATH = os.path.expanduser("~/.config/switchyard/switchyard.toml")
ASK_DEFAULTS = {"model": "sonnet", "max_turns": 15, "seconds": 180}    # section 6.1
AGENT_KEYS = {"command", "roles", "guard_plugin", "plugins"}
TRACKER_KEYS = {"command"}
PROJECT_KEYS = {"id", "repo", "default_branch", "tracker", "tracker_project", "author", "worktree_setup",
                "auto_dispatch", "default_kind", "worktree_dir", "branch", "extra_allow"}
WINDOWS = ("five_hour", "seven_day")


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class ServerConfig:
    port: int
    state_dir: str                 # absolute; the Ask box runs in <state_dir>/ask


@dataclass(frozen=True)
class AskConfig:                   # the Ask box, section 9.5
    model: str
    max_turns: int
    seconds: int


@dataclass(frozen=True)
class UsageConfig:
    ceiling_pct: dict[str, float]
    max_age_s: int
    claude_snapshot: str | None    # path of a status-line usage snapshot, if the owner's status line writes one


@dataclass(frozen=True)
class Config:
    server: ServerConfig
    usage: UsageConfig
    agents: dict[str, AgentConfig]
    trackers: dict[str, tuple[str, ...]]
    projects: tuple[Project, ...]
    ask: AskConfig


def check_keys(where, table, allowed):
    if not isinstance(table, dict):
        raise ConfigError(f"{where} must be a table")
    unknown = sorted(set(table) - allowed)
    if unknown:
        raise ConfigError(f"{where}: unknown key(s) {', '.join(unknown)}")


def need(where, table, key, kind):
    if key not in table:
        raise ConfigError(f"{where}: missing {key}")
    value = table[key]
    if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
        raise ConfigError(f"{where}.{key} must be {kind.__name__}")
    return value


def parse_server(raw):
    check_keys("[server]", raw, SECTIONS["server"])
    port = raw.get("port", 8790)
    if not isinstance(port, int) or isinstance(port, bool) or not 0 <= port <= 65535:
        raise ConfigError("[server].port must be an integer from 0 to 65535")
    state_dir = raw.get("state_dir", "~/.local/state/switchyard")
    if not isinstance(state_dir, str) or not state_dir:
        raise ConfigError("[server].state_dir must be a non-empty string")
    return ServerConfig(port=port, state_dir=os.path.abspath(os.path.expanduser(state_dir)))


def parse_ask(raw):
    check_keys("[ask]", raw, SECTIONS["ask"])
    values = dict(ASK_DEFAULTS, **raw)
    if not isinstance(values["model"], str) or not values["model"]:
        raise ConfigError("[ask].model must be a non-empty string")
    for key in ("max_turns", "seconds"):
        if not isinstance(values[key], int) or isinstance(values[key], bool) or values[key] <= 0:
            raise ConfigError(f"[ask].{key} must be a positive integer")
    return AskConfig(**values)


def parse_usage(raw):
    check_keys("[usage]", raw, SECTIONS["usage"])
    ceiling = need("[usage]", raw, "ceiling_pct", dict)
    check_keys("[usage].ceiling_pct", ceiling, set(WINDOWS))
    for window in WINDOWS:
        value = ceiling.get(window)
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not 0 < value <= 100:
            raise ConfigError(f"[usage].ceiling_pct.{window} must be a number above 0 and at most 100")
    max_age = need("[usage]", raw, "max_age_s", int)
    if max_age <= 0:
        raise ConfigError("[usage].max_age_s must be positive")
    snapshot = raw.get("claude_snapshot")
    if snapshot is not None and not isinstance(snapshot, str):
        raise ConfigError("[usage].claude_snapshot must be str")
    return UsageConfig(ceiling_pct={w: float(ceiling[w]) for w in WINDOWS}, max_age_s=max_age,
                       claude_snapshot=os.path.expanduser(snapshot) if snapshot else None)


def parse_agents(raw):
    if not isinstance(raw, dict) or not raw:
        raise ConfigError("[agents] must define at least one agent")
    agents = {}
    for name, table in raw.items():
        if name not in AGENT_NAMES:
            raise ConfigError(f"[agents.{name}]: unknown agent; known: {', '.join(AGENT_NAMES)}")
        check_keys(f"[agents.{name}]", table, AGENT_KEYS)
        agents[name] = AgentConfig(name=name, command=need(f"[agents.{name}]", table, "command", str))
    return agents


def parse_trackers(raw):
    if not isinstance(raw, dict):
        raise ConfigError("[trackers] must be a table")
    trackers = {}
    for name, table in raw.items():
        check_keys(f"[trackers.{name}]", table, TRACKER_KEYS)
        command = need(f"[trackers.{name}]", table, "command", list)
        if not command or not all(isinstance(part, str) and part for part in command):
            raise ConfigError(f"[trackers.{name}].command must be a non-empty list of strings")
        trackers[name] = tuple(command)
    return trackers


def parse_projects(raw, agents, trackers):
    if not isinstance(raw, list) or not raw:
        raise ConfigError("[[projects]] must list at least one project")
    projects, seen = [], set()
    for i, table in enumerate(raw):
        where = f"[[projects]] #{i + 1}"
        if not isinstance(table, dict):
            raise ConfigError(f"{where} must be a table")
        pid = need(where, table, "id", str)
        where = f"[[projects]] {pid!r}"
        check_keys(where, table, PROJECT_KEYS)
        if pid in seen:
            raise ConfigError(f"{where}: duplicate id")
        seen.add(pid)
        repo = need(where, table, "repo", str)
        if not os.path.isabs(repo) or not os.path.isdir(repo):
            raise ConfigError(f"{where}.repo must be an absolute path to an existing directory")
        tracker = need(where, table, "tracker", str)
        if tracker not in trackers:
            raise ConfigError(f"{where}.tracker {tracker!r} is not defined in [trackers]")
        author = table.get("author", "claude")
        if author not in agents:
            raise ConfigError(f"{where}.author {author!r} is not defined in [agents]")
        projects.append(Project(id=pid, repo=os.path.realpath(repo), default_branch=need(where, table, "default_branch", str),
                                tracker=tracker, tracker_project=need(where, table, "tracker_project", str), author=author))
    return tuple(projects)


def parse(raw):
    check_keys("config", raw, set(SECTIONS))
    for name in ("limits", "laws"):
        check_keys(f"[{name}]", raw.get(name, {}), SECTIONS[name])
    agents = parse_agents(raw.get("agents"))
    trackers = parse_trackers(raw.get("trackers", {}))
    return Config(server=parse_server(raw.get("server", {})), usage=parse_usage(raw.get("usage", {})),
                  agents=agents, trackers=trackers, projects=parse_projects(raw.get("projects"), agents, trackers),
                  ask=parse_ask(raw.get("ask", {})))


def load(path):
    try:
        with open(path, "rb") as f:
            raw = tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError) as err:
        raise ConfigError(f"{path}: {err}") from None
    return parse(raw)
