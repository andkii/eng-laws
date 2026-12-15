# Switchyard

Switchyard is a local dashboard and, step by step, an orchestrator for coding agents: Claude Code now, Codex later. It shows on one page every agent session on your machine, the tasks in your tracker, the open pull requests and how much of your plan's usage is left. It answers questions about all of that in plain language. From phase P2, it will also hand a ready task to an agent that works in its own git worktree and ends with a pull request for you to review.

It runs on your machine, on your own Claude and Codex subscriptions: no API keys, and Switchyard never reads, stores or relays a Claude or Codex login. It is Python's standard library only, with no third-party dependencies, and it works with any tracker through a small adapter (Plane ships with it).

This repository also holds the **engineering laws**, the rules every agent Switchyard runs must follow, and a Claude Code plugin that enforces some of them. See [The laws](#the-laws) below.

## Status

| Phase | What it gives you | State |
|---|---|---|
| P0 | Spike results; Plane tracker adapter | shipped |
| P1, P1.5 | The dashboard: sessions, tasks, PRs and usage on one screen; task drawer; session log tails | shipped |
| P1.6 | Ask box on the page, and an MCP server with the same read tools for any MCP client | shipped |
| P1.7 | Install as a command: `init`, `doctor`, `url`, `service install`; a stable token | this release |
| P2 | One run from the page: a Claude author and cold Claude reviewers, ending at a PR; Ask can propose actions you confirm | planned |
| P3 | Parallel, unattended runs behind the usage gate | planned |
| P4 | Codex runs and cross-vendor review; laws editor on the page | planned |

The full design, with its data model and decisions, is `docs/designs/switchyard.md`. The evidence behind it is `docs/research/agent-orchestrators.md`.

## Install

You need Linux or WSL, Python 3.11 or later, `git`, the GitHub CLI `gh` (signed in), and Claude Code `claude` (signed in). Codex is optional.

```bash
pipx install "git+https://github.com/andkii/eng-laws@main"   # or: uv tool install ...
switchyard init       # asks for the port and each project; writes ~/.config/switchyard/switchyard.toml
switchyard doctor     # checks everything above, one line each, with the fix for each failure
switchyard serve      # starts the dashboard and prints the URL to open
```

Open the printed URL (`http://127.0.0.1:8790/#<token>`) once. The page remembers the token, so from then on `http://127.0.0.1:8790/` is enough, including after a restart. In a new browser, `switchyard url` prints the URL with the token again.

**Tracker.** `init` sets up the Plane adapter. It reads `PLANE_API_KEY`, `PLANE_BASE_URL` and `PLANE_WORKSPACE_SLUG` from the environment `serve` runs in. Another tracker needs an adapter: a command that answers JSON requests on stdin (design section 6.3).

**Run it as a service** (systemd must be PID 1; on WSL, put `[boot]` and `systemd=true` in `/etc/wsl.conf` and restart WSL):

```bash
switchyard service install   # writes ~/.config/systemd/user/switchyard.service and prints the commands to run
```

Put the tracker variables in `~/.config/switchyard/env`, one `KEY=value` per line, with `chmod 600`. The unit runs with the `PATH` of the shell that installed it, so `claude` and `gh` are found.

**From another machine:** `ssh -L 8790:127.0.0.1:8790 <host>`, then open the URL locally.

**Without installing,** from a checkout: `python3 -m switchyard <command>`.

## Use

- **The page** has one screen and no scrolling:
  - a summary strip: what needs you, busy sessions, open PRs and failing checks, tasks per state, and usage against your ceilings;
  - panels for *Needs you*, *Sessions*, *Pull requests* and *Tasks*, which a project filter narrows to one project.
  - Click a task to read its brief and criteria. Click a live session to see the tail of its log.
- **Ask** (the field in the header) answers questions such as "which tasks are in review and which of their PRs fail checks?". It runs `claude -p` with Switchyard's own tools and nothing else: no shell, no file access, and a usage gate before every question. Follow-up questions continue the same conversation.
- **In your own Claude Code:** `claude mcp add switchyard -- switchyard mcp` gives any session the same read tools (`get_overview`, `list_sessions`, `get_session_logs`, `list_tasks`, `get_task`, `list_prs`, `get_usage`).

## Security

- `serve` listens on `127.0.0.1` only. Every request must carry the right `Host` header, and every request that changes something must carry the page's own `Origin`, so other websites in your browser cannot reach it.
- **The token.** Every API call needs a random token, so other local programs cannot reach the API either. On WSL that includes Windows programs, which reach WSL's loopback through `localhostForwarding`. The token matters most from P2 on, when the API starts agents that write to your repositories.
  - It is kept in `~/.local/state/switchyard/endpoint` (mode 0600) and stays the same across restarts.
  - `serve` prints it only when it makes a new one.
  - To rotate it, stop `serve`, delete that file and start `serve` again.
- Switchyard runs only the `claude`, `codex` and `gh` commands you are already signed in to, and never opens their credential files.

## Configuration

`~/.config/switchyard/switchyard.toml`, written by `switchyard init`:
- `[server]`: port and state directory.
- `[usage]`: the usage ceilings, beyond which nothing new starts.
- `[agents.*]`: the agent commands.
- `[trackers.*]`: the adapter commands.
- `[ask]`: the Ask box's model, turn limit and time limit.
- `[[projects]]`: one entry per repository, with its tracker project.

The full format, with keys for later phases, is in design section 6.1.

## Development

```bash
python3 -m unittest discover -s tests     # Switchyard, the Plane adapter and the plugin's hooks
```

| Path | Job |
|---|---|
| `switchyard/web.py`, `static/` | HTTP API, event stream and the page (one HTML, one JS and one CSS file) |
| `switchyard/collector.py` | Refreshes each source on its own interval and holds the page's state |
| `switchyard/drivers/` | Claude Code (sessions, usage) and Codex (usage) |
| `switchyard/tracker.py`, `switchyard/adapters/` | Tracker protocol; the Plane adapter, run as its own process |
| `switchyard/githost.py` | Pull requests and checks through `gh` |
| `switchyard/ask.py`, `mcp.py`, `prompts/` | The Ask box and the MCP server |
| `switchyard/config.py`, `init.py`, `doctor.py`, `service.py`, `endpoint.py` | Configuration, setup, checks, the service unit, the endpoint file |

Changes are recorded in `CHANGELOG.md`.

## The laws

`ENGINEERING_LAWS.md` holds the engineering laws: project-agnostic rules for agentic engineering work. They cover:
- record keeping;
- cold review;
- worktrees;
- ticket workflow;
- testing and regression proof;
- smallest sufficient change;
- delegation;
- production diligence.

Projects import them into their `CLAUDE.md`. Every agent Switchyard runs works under them.

The repository is also a Claude Code plugin (`eng-laws`) that enforces part of the laws: a Bash guard hook, a read-only verifier agent, a block log, and Codex delegation routing. How to adopt the laws and install the plugin is in `docs/laws.md`.
