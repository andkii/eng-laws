# Fixtures

Output shapes of the CLIs Switchyard reads, one directory per CLI and version (design section 11). The key
sets are copied from real output of that version; every value is synthetic, so no path, name, account or
session of a real machine is stored here. A CLI upgrade adds a new directory; old ones stay.

- `claude/2.1.347/agents.json`: `claude agents --json --all`. Background sessions carry `id` and `state`;
  interactive sessions carry `pid` and `status` and no `id`.
- `gh/2.45.0/pr-list.json`: `gh pr list --json number,title,url,headRefName,isDraft,reviewDecision,statusCheckRollup,updatedAt`.
- `codex/0.169.0/rate-limits.json`: the `account/rateLimits/read` response of `codex app-server`, trimmed to
  the `rateLimits` object and its siblings' names.
