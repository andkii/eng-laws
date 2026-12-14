"""The git host: GitHub through the `gh` CLI, as plain functions (design D8)."""
import json
import subprocess

from .model import PullRequest

PR_FIELDS = "number,title,url,headRefName,isDraft,reviewDecision,statusCheckRollup,updatedAt"
# GitHub GraphQL enums: CheckConclusionState and StatusState (docs.github.com/en/graphql/reference/checks, /commits).
CHECK_OK = {"SUCCESS", "NEUTRAL", "SKIPPED"}
STATUS_PENDING = {"PENDING", "EXPECTED"}


class GitHostError(RuntimeError):
    pass


def checks_summary(rollup):
    """passing, failing, pending or none, from a PR's statusCheckRollup."""
    if not rollup:
        return "none"
    failing = pending = False
    for entry in rollup:
        if entry.get("__typename") == "StatusContext":
            state = entry.get("state")
            pending |= state in STATUS_PENDING
            failing |= state not in STATUS_PENDING and state != "SUCCESS"
        elif entry.get("status") != "COMPLETED":
            pending = True
        else:
            failing |= entry.get("conclusion") not in CHECK_OK
    return "failing" if failing else "pending" if pending else "passing"


def parse_prs(data):
    return [PullRequest(number=pr["number"], title=pr["title"], url=pr["url"], branch=pr["headRefName"],
                        draft=bool(pr["isDraft"]), review=pr.get("reviewDecision") or "",
                        checks=checks_summary(pr.get("statusCheckRollup")), updated_at=pr["updatedAt"])
            for pr in data]


def open_prs(repo, command="gh", timeout=60):
    """Open pull requests of the repository checked out at `repo`."""
    try:
        proc = subprocess.run([command, "pr", "list", "--state", "open", "--limit", "100", "--json", PR_FIELDS],
                              cwd=repo, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as err:
        raise GitHostError(f"gh pr list: {err}") from None
    if proc.returncode != 0:
        raise GitHostError(f"gh pr list: exit {proc.returncode}: {proc.stderr.strip()[-300:]}")
    try:
        return parse_prs(json.loads(proc.stdout))
    except (ValueError, KeyError, TypeError, AttributeError) as err:
        raise GitHostError(f"gh pr list: unexpected output: {err!r}") from None
