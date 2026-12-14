"""Data types shared by the Switchyard modules. Design: docs/designs/switchyard.md section 6.2.

Only the types the current phase uses are defined here; later phases add theirs.
"""
from dataclasses import dataclass
from typing import Literal

AgentName = Literal["claude", "codex"]
AGENT_NAMES = ("claude", "codex")
UsageWindowName = Literal["five_hour", "seven_day"]
UsageSource = Literal["claude_rate_limit_event", "claude_statusline", "codex_app_server"]
Checks = Literal["passing", "failing", "pending", "none"]


@dataclass(frozen=True)
class Project:
    id: str
    repo: str                      # absolute path of the main checkout
    default_branch: str
    tracker: str                   # key of [trackers.<name>]
    tracker_project: str           # passed through to the tracker command
    author: AgentName = "claude"


@dataclass(frozen=True)
class AgentConfig:                 # P1 reads only the command; roles, guard_plugin and plugins come with P2
    name: AgentName
    command: str


@dataclass(frozen=True)
class Task:                        # from the tracker command, section 6.3
    ref: str
    key: str
    title: str
    url: str
    state: str
    kind: str | None
    brief: str
    criteria: tuple[str, ...]
    plan_approved: bool


@dataclass(frozen=True)
class UsageReading:
    agent: AgentName
    window: UsageWindowName
    used_pct: float
    resets_at: int                 # unix seconds
    source: UsageSource
    observed_at: int               # unix seconds


@dataclass(frozen=True)
class HandSession:                 # one entry of `claude agents --json --all` (research R§1.3, R§7.3)
    agent: AgentName
    session_id: str
    id: str | None                 # background sessions only; the id for `claude attach` / `claude stop`
    kind: str                      # "background" or "interactive"
    cwd: str
    name: str | None
    state: str | None              # background sessions: working, blocked, done, failed, stopped
    status: str | None             # while the process lives: busy, waiting, idle
    waiting_for: str | None        # while the process lives, e.g. "permission prompt"
    started_at: int                # unix milliseconds


@dataclass(frozen=True)
class PullRequest:                 # one entry of `gh pr list`
    number: int
    title: str
    url: str
    branch: str
    draft: bool
    review: str                    # gh reviewDecision, "" when none
    checks: Checks
    updated_at: str
