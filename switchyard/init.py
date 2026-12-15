"""`switchyard init`: write a new config from a few questions (design section 9.6). Never overwrites a file."""
import json
import os
import shutil
import subprocess
import sys
import tomllib

from . import config as config_module

USAGE_SECTION = """[usage]                     # initial values of design section 14.2, not measurements
ceiling_pct = { five_hour = 80, seven_day = 85 }   # no new stage at or above
max_age_s = 900                   # older readings count as unknown
"""


def q(value):
    """A TOML basic string (JSON's escapes are valid TOML for the strings written here)."""
    return json.dumps(value)


def git(repo, *args):
    try:
        out = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def detected_branch(repo):
    """origin/HEAD, e.g. 'main'; a repository made with `git remote add` instead of `git clone` has none, so then
    whichever one of origin/main and origin/master exists; else None."""
    head = git(repo, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    if head and "/" in head:
        return head.split("/", 1)[1]
    found = [b for b in ("main", "master") if git(repo, "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{b}")]
    return found[0] if len(found) == 1 else None


def ask_until(ask, prompt, check, default=None):
    """Ask until check(answer) returns None; it returns the reason an answer is refused."""
    while True:
        answer = ask(f"{prompt}{f' [{default}]' if default else ''}: ").strip() or (default or "")
        reason = check(answer)
        if reason is None:
            return answer
        print(f"  {reason}")


def port_error(answer):
    return None if answer.isdigit() and 1 <= int(answer) <= 65535 else "a port number, 1 to 65535"


def repo_error(answer):
    path = os.path.abspath(os.path.expanduser(answer))
    return None if answer and os.path.isdir(path) else "an existing directory"


def render(port, projects, claude, codex):
    lines = ["# Written by `switchyard init`. Format: docs/designs/switchyard.md section 6.1.",
             "[server]", f"port = {port}                       # binds 127.0.0.1 only", "", USAGE_SECTION,
             "[agents.claude]", f"command = {q(claude)}"]
    if codex:
        lines += ["", "[agents.codex]", f"command = {q(codex)}            # usage panel only until P4"]
    lines += ["", "[trackers.plane]",
              f"command = [{q(sys.executable)}, \"-m\", \"switchyard.adapters.plane\"]",
              "# The adapter reads PLANE_API_KEY, PLANE_BASE_URL and PLANE_WORKSPACE_SLUG from its environment:",
              "# the shell that runs `switchyard serve`, or ~/.config/switchyard/env for the service."]
    for p in projects:
        lines += ["", "[[projects]]", f"id = {q(p['id'])}", f"repo = {q(p['repo'])}",
                  f"default_branch = {q(p['default_branch'])}", 'tracker = "plane"',
                  f"tracker_project = {q(p['tracker_project'])}   # the Plane project's id (uuid)"]
    return "\n".join(lines) + "\n"


def run(path, ask=input):
    path = os.path.abspath(os.path.expanduser(path))
    if os.path.exists(path):
        print(f"switchyard init: {path} exists; not overwritten", file=sys.stderr)
        return 1
    print(f"Writing {path}. Tracker: Plane (the adapter shipped with Switchyard).")
    port = ask_until(ask, "Port", port_error, "8790")
    projects = []
    while True:
        taken = {p["id"] for p in projects}
        project_id = ask_until(ask, "Project id (empty when done)" if projects else "Project id",
                               lambda a: None if (a or projects) and a not in taken else
                               ("already used" if a else "at least one project"))
        if not project_id:
            break
        repo = os.path.abspath(os.path.expanduser(ask_until(ask, "  Repository path (main checkout)", repo_error)))
        branch = ask_until(ask, "  Default branch", lambda a: None if a else "a branch name",
                           detected_branch(repo) or "main")
        tracker_project = ask_until(ask, "  Plane project id", lambda a: None if a else "the project's id")
        projects.append({"id": project_id, "repo": repo, "default_branch": branch, "tracker_project": tracker_project})
    text = render(int(port), projects, shutil.which("claude") or "claude", shutil.which("codex"))
    try:
        config_module.parse(tomllib.loads(text))
    except (config_module.ConfigError, tomllib.TOMLDecodeError) as err:
        print(f"switchyard init: the answers do not make a valid config: {err}", file=sys.stderr)
        return 2
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        with open(path, "x", encoding="utf-8") as f:
            f.write(text)
    except FileExistsError:
        print(f"switchyard init: {path} appeared meanwhile; not overwritten", file=sys.stderr)
        return 1
    print(f"Wrote {path}. Next: switchyard doctor")
    return 0
