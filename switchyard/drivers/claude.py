"""Claude Code driver. P1: hand-started sessions and the status-line usage snapshot.

Shapes read from Claude Code 2.1.347 (docs/research/agent-orchestrators.md section 1.3 and section 7).
"""
import json
import subprocess

from ..model import HandSession, UsageReading

WINDOWS = ("five_hour", "seven_day")


class ClaudeError(RuntimeError):
    pass


def parse_hand_sessions(data):
    """Entries of `claude agents --json --all`: background sessions carry id and state, interactive ones status."""
    if not isinstance(data, list):
        raise ClaudeError("claude agents: output is not a list")
    sessions = []
    for entry in data:
        try:
            sessions.append(HandSession(agent="claude", session_id=entry["sessionId"], id=entry.get("id"),
                                        kind=entry["kind"], cwd=entry["cwd"], name=entry.get("name"),
                                        state=entry.get("state"), status=entry.get("status"),
                                        waiting_for=entry.get("waitingFor"),
                                        started_at=int(entry["startedAt"])))
        except (KeyError, TypeError, ValueError) as err:
            raise ClaudeError(f"claude agents: unexpected entry: {err!r}") from None
    return sessions


def hand_sessions(command="claude", timeout=30):
    try:
        proc = subprocess.run([command, "agents", "--json", "--all"], capture_output=True, text=True,
                              timeout=timeout, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as err:
        raise ClaudeError(f"claude agents: {err}") from None
    if proc.returncode != 0:
        raise ClaudeError(f"claude agents: exit {proc.returncode}: {proc.stderr.strip()[-300:]}")
    try:
        return parse_hand_sessions(json.loads(proc.stdout))
    except ValueError as err:
        raise ClaudeError(f"claude agents: output is not JSON: {err}") from None


def read_statusline_snapshot(path):
    """Usage from a file the owner's status line writes: {"updated_at": <ms>, "rate_limits": {<window>:
    {"used_percentage": <0-100>, "resets_at": <unix s>}}}, the status line's rate_limits field as given."""
    try:
        with open(path) as f:
            snap = json.load(f)
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as err:
        raise ClaudeError(f"status-line snapshot {path}: {err}") from None
    limits = snap.get("rate_limits") if isinstance(snap, dict) else None
    if not isinstance(snap, dict) or not isinstance(limits, (dict, type(None))):
        raise ClaudeError(f"status-line snapshot {path}: unexpected shape")
    limits = limits or {}
    try:
        observed_at = int(snap["updated_at"] / 1000)
        return [UsageReading(agent="claude", window=w, used_pct=float(limits[w]["used_percentage"]),
                             resets_at=int(limits[w]["resets_at"]), source="claude_statusline", observed_at=observed_at)
                for w in WINDOWS if limits.get(w)]
    except (KeyError, TypeError, ValueError) as err:
        raise ClaudeError(f"status-line snapshot {path}: unexpected shape: {err!r}") from None
