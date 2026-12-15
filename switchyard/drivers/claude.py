"""Claude Code driver. P1: hand-started sessions and the status-line usage snapshot.

Shapes read from Claude Code 2.1.347 (docs/research/agent-orchestrators.md section 1.3 and section 7).
"""
import json
import re
import subprocess

from ..model import HandSession, UsageReading

WINDOWS = ("five_hour", "seven_day")
# ECMA-48 escape sequences, in this order: OSC (ESC ] ... BEL or ESC \), CSI (ESC [ parameters, intermediates,
# final byte), nF (ESC, intermediates 0x20-0x2F, final 0x30-0x7E; e.g. charset designation ESC ( B), and the
# two-byte Fp, Fe and Fs escapes (ESC, final 0x30-0x7E).
TERMINAL_ESCAPES = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-?]*[ -/]*[@-~]|\x1b[ -/]+[0-~]|\x1b[0-~]")
CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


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


def strip_terminal(text):
    """Plain text from raw terminal output: escapes removed, and within a line only the text after its last
    carriage return kept, as a terminal would show it."""
    lines = []
    for line in TERMINAL_ESCAPES.sub("", text).split("\n"):
        line = line.rstrip("\r").rsplit("\r", 1)[-1]
        lines.append(CONTROL_CHARS.sub("", line))
    return "\n".join(lines)


def session_logs(session_id, command="claude", timeout=30):
    """Recent terminal output of a background session (`claude logs <id>`), as plain text. The CLI reads it
    from the background-session daemon, so it fails for a session whose process is gone."""
    try:
        # Bytes, not text=True: text mode turns every carriage return into a newline (subprocess
        # _translate_newlines), and strip_terminal needs them to drop overwritten progress lines.
        proc = subprocess.run([command, "logs", session_id], capture_output=True, timeout=timeout,
                              stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as err:
        raise ClaudeError(f"claude logs: {err}") from None
    stdout = proc.stdout.decode("utf-8", "replace")
    if proc.returncode != 0:
        message = (proc.stderr.decode("utf-8", "replace").strip() or stdout.strip())[-300:]
        raise ClaudeError(f"claude logs: exit {proc.returncode}: {strip_terminal(message)}")
    return strip_terminal(stdout)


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
