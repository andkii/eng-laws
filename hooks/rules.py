"""Registry of guard rules: the one place a block reason gets its id.

The block log and the report group by `Rule.id`, so ids are stable data, never ad hoc
strings in the guard. Add a rule here first, then raise `Block(RULE)` in guard.py.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Rule:
    id: str
    summary: str


GIT_REVERT = Rule("git-revert", "git revert is banned; use git reset")
NO_VERIFY = Rule("no-verify", "--no-verify / commit -n / am -n skips hooks")
HOOKS_PATH = Rule("hooks-path", "changing core.hooksPath disables hooks")
PUSH_PROTECTED = Rule("push-protected", "push whose destination is a protected branch (main, master, eng-laws.protectedBranch)")
PUSH_ALL = Rule("push-all", "git push --all/--mirror includes protected branches")
PUSH_WILDCARD = Rule("push-wildcard", "wildcard push destination can reach protected branches")
PUSH_UNKNOWN_BRANCH = Rule("push-unknown-branch", "push destination could not be determined (fail closed)")
COMMIT_PROTECTED = Rule("commit-protected", "git commit while on a protected branch (main, master, eng-laws.protectedBranch)")
COMMIT_UNKNOWN_BRANCH = Rule("commit-unknown-branch", "commit branch could not be determined (fail closed)")
CONFIG_PROTECTED = Rule("config-protected", "changing the eng-laws.* git config keys weakens the guard")
GH_PR_MERGE = Rule("gh-pr-merge", "gh pr merge: agents never merge; the owner reviews and merges")
GH_API = Rule("gh-api", "gh api reaches the whole GitHub API, merge included")
GH_INDIRECT = Rule("gh-indirect", "gh alias / extension / auth token reach the API or a merge around the other gh rules")
UNPARSEABLE_GIT = Rule("unparseable-git", "git command could not be parsed (fail closed)")
UNREADABLE_PAYLOAD = Rule("unreadable-payload", "hook payload could not be read (fail closed)")

RULES = (GIT_REVERT, NO_VERIFY, HOOKS_PATH, PUSH_PROTECTED, PUSH_ALL, PUSH_WILDCARD, PUSH_UNKNOWN_BRANCH,
         COMMIT_PROTECTED, COMMIT_UNKNOWN_BRANCH, CONFIG_PROTECTED, GH_PR_MERGE, GH_API, GH_INDIRECT, UNPARSEABLE_GIT,
         UNREADABLE_PAYLOAD)
