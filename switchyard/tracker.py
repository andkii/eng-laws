"""Run a tracker command and validate its JSON (design section 6.3)."""
import json
import subprocess

from .model import Task

STATES = ("ready", "in_progress", "in_review")


class TrackerError(RuntimeError):
    pass


def call(command, request, timeout=60):
    try:
        proc = subprocess.run(list(command), input=json.dumps(request), capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as err:
        raise TrackerError(f"{request.get('op')}: {err}") from None
    if proc.returncode != 0:
        raise TrackerError(f"{request.get('op')}: exit {proc.returncode}: {proc.stderr.strip()[-300:]}")
    try:
        out = json.loads(proc.stdout)
    except ValueError as err:
        raise TrackerError(f"{request.get('op')}: output is not JSON: {err}") from None
    if not isinstance(out, dict):
        raise TrackerError(f"{request.get('op')}: output is not a JSON object")
    return out


def to_task(d):
    """A task from a `list` or `fetch` response; `list` may leave out brief and criteria (design section 6.3)."""
    try:
        criteria = d.get("criteria", [])
        if not isinstance(criteria, list) or not all(isinstance(c, str) for c in criteria):
            raise TypeError("criteria must be a list of strings")
        kind = d.get("kind")
        if kind is not None and not isinstance(kind, str):
            raise TypeError("kind must be a string or null")
        fields = {k: d[k] for k in ("ref", "key", "title", "url", "state")} | {"brief": d.get("brief", "")}
        if not all(isinstance(v, str) for v in fields.values()):
            raise TypeError("ref, key, title, url, state and brief must be strings")
        if not isinstance(d["plan_approved"], bool):
            raise TypeError("plan_approved must be a boolean")
        return Task(**fields, kind=kind, criteria=tuple(criteria), plan_approved=d["plan_approved"])
    except (KeyError, TypeError, AttributeError) as err:
        raise TrackerError(f"invalid task {d.get('key', d.get('ref')) if isinstance(d, dict) else d!r}: {err}") from None


def list_tasks(command, project, state):
    if state not in STATES:
        raise ValueError(f"unknown state {state!r}")
    out = call(command, {"op": "list", "project": project, "state": state})
    tasks = out.get("tasks")
    if not isinstance(tasks, list):
        raise TrackerError("list: response has no tasks list")
    return [to_task(t) for t in tasks]
