# Research: running Claude Code and Codex agents in parallel, and what to reuse

Date: 2026-12-14. Input to `docs/designs/switchyard.md`.

Method. Five open-source projects were shallow-cloned and read at the commits below. Each was read by a separate read-only agent, and the load-bearing claims were then re-read by the author at the cited lines; the ones re-read are marked **(re-read)**. Vendor behaviour comes from the official docs (URLs given) and from local runs of the installed CLIs (Claude Code 2.1.347, Codex CLI 0.169.0), marked **(observed)**. Anything not checked is marked **[U]**.

| Repo | Commit | Licence | Shape |
|---|---|---|---|
| smtg-ai/claude-squad | 070eb93 | AGPL-3.0 | Go TUI, tmux + worktrees, ~4.6k lines core |
| johannesjo/parallel-code | b4c0009 | MIT | Electron + SolidJS desktop app, phone remote |
| stablyai/orca | 21896d3d | MIT | Electron app + headless server + bots, ~47k files |
| omnigent-ai/omnigent | 2eb39e5 | Apache-2.0 | Python server + React UI, "meta-harness", alpha |
| paperclipai/paperclip | 7a5afe42 | MIT | Node server + React UI + Postgres, "agent company" |

## 1. Vendor constraints

### 1.1 Subscription use (Claude)

Claude Code legal and compliance page (https://code.claude.com/docs/en/legal-and-compliance), read 2026-12-14:

- "Anthropic does not permit third-party developers to offer Claude.ai login into their own applications, or to route requests through Free, Pro, Max, or Ultra plan credentials on behalf of their users. Moreover, developers may not collect, store, or intermediate Claude.ai credentials or session tokens."
- It does not prevent "an end user from signing in to the unmodified Claude Code binary with their own Claude subscription".
- Running Claude Code inside another product: "The Claude Code binary must not be modified" and each end user authenticates with their own credentials.
- Agent SDK overview: "Unless previously approved, Anthropic does not allow third party developers to offer claude.ai login or rate limits for their products, including agents built on the Claude Agent SDK."

Consequence: drive the unmodified `claude` binary, let the user sign in through Claude Code's own flow, never read `~/.claude/.credentials.json` or the keychain, never call Anthropic endpoints with the user's token, and do not build on the Agent SDK with a subscription login.

Two of the five projects break this:
- Paperclip reads the OAuth access token from the credentials file or keychain (`packages/adapters/claude-local/src/server/quota.ts:120-122,193`) and calls `https://api.anthropic.com/api/oauth/usage` with it (`:275`) **(re-read)**.
- Orca does the same (`src/main/rate-limits/providers/claude/claude-oauth-usage-request.ts:24`) and sends the OAuth bearer token (`:90`) with `User-Agent` defaulting to `claude-code/2.1.0` (`:92`) **(re-read)**.

### 1.2 Codex

`codex app-server` is a JSON-RPC server (stdio by default; `--listen` also takes `unix://` or `ws://`). Its `chatgpt` auth mode reuses the Codex login, "tokens persisted and refreshed by Codex" (codex-rs/app-server-protocol `AuthMode`, via Context7 `/openai/codex`). Methods used here: `initialize`, `thread/start`, `thread/resume`, `turn/start`, `account/rateLimits/read`; notifications `turn/started`, `turn/completed`, `account/rateLimits/updated`; approval requests `item/commandExecution/requestApproval`, `item/fileChange/requestApproval`. The official Python SDK (`openai_codex`) wraps it and reuses an existing login.

`codex --help` (0.169.0, observed) lists `app-server` as "[experimental]", and `resume` as "Resume a previous interactive session". `codex exec` has subcommands `resume` and `review` (`codex exec --help`, observed). Parallel Code (`electron/ipc/codex-usage.ts:15,81`) and Orca's fallback read `~/.codex/auth.json` and call `https://chatgpt.com/backend-api/wham/usage` with the token **(re-read, Parallel Code)**; `account/rateLimits/read` gives the same windows without touching the token.

**Observed today:** five parallel read-only `codex exec` runs, one per cloned repository above, each asked to read the source and write a report, hit "You've hit your usage limit" within about six minutes, from a five-hour window that had read 0% just before. Afterwards `account/rateLimits/read` showed the five-hour window at 100% and the weekly window at 16%. The five runs' logs, which include the file contents Codex read, totalled about 5.4 MB. Parallel runs need a usage gate before dispatch and a bound on how much each run may read, not only a report afterwards.

### 1.3 Claude Code primitives that already exist

Agent view (https://code.claude.com/docs/en/agent-view) and the CLI reference:

- `claude --bg "<prompt>"` starts a background session under a supervisor daemon. `claude agents --json [--all]` is "the supported way to read session state from outside Claude Code". Each entry has `id`, `sessionId`, `cwd`, `name`, `state` (`working`, `blocked`, `done`, `failed`, `stopped`), and while the process lives `status` (`busy`, `waiting`, `idle`) and `waitingFor` (`permission prompt`, `input needed`, ...). `claude attach|logs|stop|respawn|rm <id>` manage sessions; `claude rm` also removes the session's worktree when that is safe.
- `--worktree <name>` creates `.claude/worktrees/<name>` on branch `worktree-<name>`.
- Workspace trust: `--bg` and interactive runs need the folder trusted; trust is keyed on the repository root and a worktree uses its main checkout's root (permissions docs). `-p` skips the trust check (worktrees docs).

**Observed (spike, one run each):**
- `claude --bg` in a never-trusted folder exits with `Workspace not trusted. Run claude in <path> once and accept the trust prompt, then retry.`
- In a trusted repository, `claude --bg --worktree spike1 --name spike1 --settings <file> "<prompt>"` started; `claude agents --json --all` then showed `state: done, status: idle`.
- Hooks passed with `--settings` ran inside the background session: `SessionStart` and `Stop` arrived with `session_id`, `cwd` and `last_assistant_message`. The settings reference confirms "Hooks merge across files rather than replacing each other", so per-launch hooks do not touch the user's settings. `statusLine` is a single value and is replaced instead.
- `claude --bg --resume <sessionId> "<follow-up>"` delivered the follow-up, but because the first process was still alive (idle) it started a copy with a new session id, as `--help` says. A session must be stopped before it is resumed under the same id.
- `claude logs <id>` returns raw terminal output (ANSI), not structured events.
- `claude rm <id>` removed the worktree and its `worktree-*` branch.
- `claude -p ... --output-format stream-json --verbose` emitted a `rate_limit_event` line with `rate_limit_info.unifiedWindows.five_hour.utilization`, `seven_day.utilization`, `resetsAt` and `status` (2.1.347). This is CLI output, not a token read. It is not described in the pages read, so a parser must tolerate its absence.
- `--bare` never reads OAuth or the keychain (`claude --help`), so it cannot run on a subscription, and it skips hooks and CLAUDE.md, so the laws would not load.

Status line: the `rate_limits` field (`five_hour`, `seven_day`, `used_percentage`, `resets_at`) is present for Pro/Max/Ultra logins after the first response (statusline docs). An existing personal script reads it from a status-line snapshot; it is only as fresh as the last render.

## 2. How each project does the parts we need

### 2.1 Starting and talking to agents

| Project | Claude Code | Codex |
|---|---|---|
| Claude Squad | interactive TUI in tmux: `tmux new-session -d -s <name> -c <dir> <program>` (`session/tmux/tmux.go:43`); prompts typed with send-keys | same |
| Parallel Code | interactive TUI in node-pty (`electron/ipc/pty.ts:963`); headless helpers `claude -p ... --output-format stream-json` (`electron/documents/agents.ts:80-112`); chat view on the Agent SDK | TUI in PTY; chat via `codex app-server` (`thread/start`, `turn/start`, `turn/completed` in `electron/ipc/codex-chat.ts`) |
| Orca | TUI in PTY plus hooks | TUI with hooks, or `codex app-server` for structured sessions (`src/main/codex/structured/...`) |
| Omnigent | TUI in a private tmux server, output read from the transcript JSONL and hook records | `codex app-server --listen`, TUI attached with `--remote` |
| Paperclip | `claude --print --output-format stream-json --verbose [--resume id] [--max-turns n] [--append-system-prompt-file f] [--mcp-config f --strict-mcp-config]`, prompt on stdin (`packages/adapters/claude-local/src/server/execute.ts:883-910`, stdin at `:1009`) **(re-read)** | `codex exec --json ... -` and `codex exec resume <id> -` (`packages/adapters/codex-local/src/server/codex-args.ts:47,73`) |

None of the five starts Claude background sessions or reads `claude agents --json` (searched all five; Orca only lists `--bg` among known flags in `src/shared/agent-status/title/claude-cli-option-grammar.ts:94` and `src/shared/agent-launch/permissions/agent-permission-args.ts:37`).

### 2.2 Knowing whether an agent is working, waiting or done

- Claude Squad hashes `tmux capture-pane` every 500 ms; a changed hash means running, an unchanged one means ready (`tmux.go:214-266`). It detects a permission prompt by hard-coded UI text such as `"No, and tell Claude what to do differently"` (`:255`) **(re-read)**, which breaks when the CLI changes its wording. Its daemon presses Enter on any detected prompt.
- Parallel Code installs hooks per launch with `--settings` for Claude and `-c hooks.<Event>=...` for Codex, never editing user config (`electron/agent-hooks/claude-settings.ts:3-7`, `codex-hooks.ts:126-139`) **(re-read, Claude part)**. A small POSIX hook script prints `{}` first (fail-open), then posts the payload to a loopback server with a per-launch random token (`hook-script.ts:308-333`, `server.ts:170-220`). States are only `working | waiting | done`. Codex has no failure hook, so failed Codex turns are detected by screen-scraping (`codex-turn-watch.ts:430-436`).
- Orca uses hooks plus OSC 7501, a status protocol that Claude Code (since 2.1.295 per Orca's own matrix) and Codex write into the terminal stream (`src/main/agent-hooks/README.md`) **(re-read)**. The hook code is about 26k lines plus 24k for normalising about 25 agents.
- Omnigent tails the Claude transcript JSONL and hook records; for Codex it uses app-server notifications.
- Paperclip uses process exit and the stream-json result.

### 2.3 Worktrees and pull requests

- Paths: Claude Squad `<configDir>/worktrees/<branch>_<hex>`; Parallel Code `<repo>/.worktrees/<branch>`; Claude Code `--worktree` uses `.claude/worktrees/<name>`.
- Parallel Code links git-ignored directories into a worktree: `node_modules` gets one symlink per package entry rather than one for the whole directory, because Vite writes caches through it (`electron/ipc/worktree-node-modules.ts:5-11`).
- PRs: in Parallel Code, Orca and Paperclip the agent runs `gh pr create` itself and the app detects the PR afterwards (by `gh` or by parsing command output). Orca's UI path runs `gh pr create --repo --base --title --body-file` (`src/main/github/client/create/create-github-pull-request.ts:95-110`).
- Claude Squad commits with `--no-verify` (`session/git/worktree_git.go:90,139`) **(re-read)** and opens a branch URL instead of a PR.

### 2.4 Trackers

- Orca has no common provider interface: `TaskProvider = 'github' | 'gitlab' | 'linear' | 'jira'` plus separate item types per provider (`src/shared/work-items/task-providers.ts:1-3`). The GitHub integration alone is about 32k lines.
- Paperclip keeps its own `issues` table (statuses backlog, todo, in_progress, in_review, done, blocked, cancelled), duplicating the user's tracker. Its claim is one conditional `UPDATE ... WHERE status IN (...) AND (assignee IS NULL OR ...)` that returns the row or nothing (`server/src/services/issues.ts`, `checkout`, around line 13630).
- Omnigent has `projects` and `project_tickets` tables of its own.

### 2.5 Usage and caps

- Parallel Code reads Claude usage from the status line's `rate_limits`, wrapping the user's own status line command so it still runs (`electron/ipc/claude-usage.ts:1-13`, `electron/agent-hooks/claude-settings.ts:59-71`) **(re-read)**.
- Omnigent: `max_tool_calls_per_session` (`policies/builtins/safety.py:124`) and `cost_budget(max_cost_usd, ...)` (`policies/builtins/cost.py:417-470`) are evaluated by a server-side policy engine with ALLOW/ASK/DENY; scheduled tasks carry `max_cost_usd` and `overlap_mode` (allow/skip/queue).
- Paperclip: `budget_policies` with `warnPercent` and `hardStopEnabled`, enforced in `server/src/services/budgets.ts`.
- On a subscription, dollar caps do not apply; the bounds available are turns (`--max-turns`, print mode), wall-clock time and the plan's own windows.

### 2.6 Review

- Parallel Code: diff viewer with line comments compiled into one prompt sent back to the agent; a read-only "consult" second opinion run as `claude -p ... --tools "Read,Grep,Glob" --strict-mcp-config --no-session-persistence` or `codex exec --json --ephemeral --sandbox read-only -c mcp_servers={}` (`electron/ipc/ask-code.ts:185-215,380-395`).
- Omnigent's cross-vendor review rule ("review is ALWAYS done by a DIFFERENT vendor than the implementer") is in the coordinator's prompt only (`examples/polly/config.yaml:182-199`) **(re-read)**; no code checks it.

### 2.7 Web UI and remote access

- Parallel Code's phone remote: Node `http` + `ws`, random 24-byte token compared with `timingSafeEqual`, browser Origin allow-list and DNS-rebinding defence, default bind `0.0.0.0` (`electron/remote/server.ts`, 3,154 lines, coupled to the desktop renderer).
- Orca `orca serve`: a headless server with a browser bundle of the full renderer, paired with end-to-end encryption.
- Omnigent: FastAPI, SSE per session, a WebSocket for the session list, xterm.js over tmux control mode.
- Paperclip: `ws` live events, SSE only for chat.

## 3. Size

| Project | Relevant size |
|---|---|
| Claude Squad | ~4.6k lines Go in total |
| Parallel Code | agent hooks ~1.75k lines (non-test); remote server 3.2k; PTY 1.9k |
| Orca | `src/main/runtime` 447k lines; hooks 26k + 24k; GitHub 32k; rate limits 25k |
| Omnigent | `omnigent/` 800k lines; native Claude + Codex harnesses 63k |
| Paperclip | `packages/adapters` 42k; `services/issues.ts` 16k; `heartbeat_runs` table ~100 columns; 539 migrations |

Most of that size handles many agents, terminals, mobile clients, multi-tenant accounts and remote hosts. A single-owner orchestrator over two CLIs needs a small part of it.

## 4. Worth reusing (ideas; code only where the licence allows and it is small)

1. Claude: `claude -p --output-format stream-json --verbose` with `--max-turns`, `--session-id`/`--resume`, prompt on stdin (Paperclip). Exit code, `result` line and `rate_limit_event` give outcome, turns and usage from the CLI itself.
2. Claude: `claude agents --json --all` for sessions the user started by hand (none of the five uses it).
3. Codex: `codex exec --json` / `codex exec resume` for bounded stages; `codex app-server` `account/rateLimits/read` for usage without reading `auth.json`.
4. Per-launch hooks via `--settings` (Claude) and `-c hooks.*` (Codex), fail-open script, loopback receiver with a random token (Parallel Code), if push events are ever needed.
5. Read-only reviewer command lines (Parallel Code consult).
6. Claim by conditional update (Paperclip), here on our own run table.
7. Adapter result shape: exit code, usage, session id, error kind (Paperclip `AdapterExecutionResult`), trimmed.
8. Task field set: `{id, identifier, title, state, url, labels, assignee, branchName}` (Orca `LinearIssue` / `GitHubWorkItem`).
9. Automation run vocabulary: `pending, dispatching, completed, skipped_*, dispatch_failed` and a derived `waiting {on: permission|question}` (Orca `AutomationRun`), and Omnigent's `overlap_mode`.
10. Web security for a local server: random token, constant-time compare, Host and Origin checks (Parallel Code).

## 5. Pitfalls seen

1. Reading subscription tokens and calling private endpoints (Paperclip, Orca, Parallel Code's Codex usage). Breaks the Claude terms quoted in 1.1.
2. Screen-scraping UI text for status (Claude Squad, Parallel Code's Codex turn watch). Breaks on CLI updates.
3. Auto-pressing Enter on permission prompts (Claude Squad `--autoyes`, daemon).
4. `--no-verify` commits (Claude Squad).
5. Rules that exist only in a prompt (Omnigent cross-vendor review).
6. Per-provider code with no shared interface (Orca trackers).
7. Copying the tracker into a local issues table (Paperclip, Omnigent).
8. Very wide run tables and recovery machinery for multi-tenant, multi-host cases (Paperclip, Orca).
9. One monolithic remote server coupled to a desktop renderer (Parallel Code).
10. Hidden cost of parallelism: usage windows can empty within minutes (1.2).

## 6. Not checked

- Resolved in section 7: `--max-turns` and `--permission-prompts none` on 2.1.347.
- [U] `codex exec --json` event types, including whether it emits rate-limit information, and what `codex exec review` reviews by default. The Codex window was exhausted during this research.
- [U] Whether a Codex `workspace-write` sandbox can commit in a linked worktree without an approval prompt (`.git` of a worktree lives in the main checkout).
- [U] Whether the eng-laws guard can run as a Codex `PreToolUse` hook.
- [U] Whether background sessions render a status line (and so refresh `rate_limits`). Still [U] after P0; no longer blocking (section 7.1).

## 7. P0 spike results (2026-12-14)

Claude Code 2.1.347, `claude -p --output-format stream-json --verbose --model sonnet --effort low --permission-prompts none --strict-mcp-config --settings <file>`, prompt on stdin, in a scratch repository with a local bare remote and a linked worktree. 15 runs in all. The script and raw outputs were kept outside the repository; what follows is what they showed.

### 7.1 Claude print mode

| Item | Result |
|---|---|
| `--max-turns` | Accepted although `claude --help` does not list it. With `--max-turns 1` and a task needing three tool calls, the run ended with exit 1 and a `result` line `subtype: "error_max_turns"`, `is_error: true`, `terminal_reason: "max_turns"`, `stop_reason: "tool_use"`. `num_turns` was 2: the model made the three calls in parallel in one turn, so the cap bounds turns, not tool calls, and the count can pass the cap by one. |
| `--permission-prompts none` | A tool use that needs approval is denied at once ("no approval surface in this session; permission request denied automatically"), reported as a `system` line `subtype: "permission_denied"` and in the `result` line's `permission_denials`; the session goes on and exits 0. |
| `--allowedTools` patterns | One comma-separated argument with spaces inside the parentheses works: `"Bash(ls:*),Bash(git status:*),Bash(git log:*)"` allowed exactly those commands. |
| Guard under `-p` | The eng-laws plugin is enabled per project on this host (in a local settings file), not per user. Passing `--settings <file>` with `{"enabledPlugins":{"eng-laws@eng-laws":true}}` loaded it: `git push origin HEAD:main`, even when allowed by `--allowedTools "Bash(git push:*)"`, was blocked by the PreToolUse hook ("pushing to 'main' is banned"), listed in `permission_denials`, and the bare remote did not move. |
| Guard missing once | In 1 of 15 runs the `init` line's `plugins` list did not contain `eng-laws` (that run also listed one plugin the others did not). Five immediate repeats all loaded it. Cause unknown [U]. |
| Edit of the main checkout's `.git/config` from a linked worktree | Without a deny rule: denied anyway (outside the working directory, flagged as a sensitive file, no approval surface). With `--disallowedTools "Edit(//<abs repo>/.git/**),Write(//<abs repo>/.git/**)"`: denied with "File is in a directory that is denied by your permission settings". The `//` prefix means an absolute path (permissions documentation, "How path patterns match"). The file was unchanged in both runs. |
| `rate_limit_event` | Present in all 15 runs (one or two per run). Fields: `rate_limit_info.status` (`"allowed"`), `resetsAt`, `rateLimitType`, `overageStatus`, `isUsingOverage`, and `unifiedWindows.five_hour` / `seven_day` with `utilization` (a fraction, e.g. 0.63), `resetsAt` (unix seconds) and `status`. |
| `--session-id`, `--resume` | `--session-id <uuid>` became the session id in the `init` line. A second `-p` run with `--resume <uuid>` kept the same session id (no fork) and recalled the first run's context; its SessionStart hooks ran with source `resume`. |
| `--strict-mcp-config` without `--mcp-config` | `init` shows `mcp_servers: []`. |
| Reduced environment | `env -i HOME PATH LANG TERM USER claude -p ...` ran and answered; the CLI's own login works with only these variables. |
| `--model`, `--effort` | `--model sonnet` gave `model: "claude-sonnet-5-5"` in `init`. `--effort low` was accepted; its effect is not visible in the stream. Allowed values per `--help`: low, medium, high, xhigh, max. |
| `init` line | Carries `session_id`, `model`, `claude_code_version`, `permissionMode`, `plugins` and `mcp_servers`. |
| User plugins in stage sessions | Every run started the owner's other enabled plugins and their SessionStart hooks (five per run), including one that changes the agent's writing style. A stage session is not a clean agent unless its plugins are controlled. Whether `--settings` can disable a user-enabled plugin is [U]. |

Not induced, still [U]: how a run that hits the plan limit ends (it would mean exhausting the owner's plan; `status` values other than `"allowed"` were not seen). Still [U], not tested: whether background sessions refresh the status line's `rate_limits`. Switchyard's usage gate no longer depends on it, because every `-p` run reports `rate_limit_event`; the status-line snapshot stays an optional source between runs.

### 7.2 Plane adapter

The owner's self-hosted Plane serves REST API v1 only (`/api/v2/...` returned 404). v1 work items carry `state` as a state id, `labels` as label ids and `description_html`; lists page by `next_cursor` / `next_page_results`; `GET /projects/<id>/` gives the project `identifier`. `adapters/plane.py` (stdlib) passed all four operations against a scratch project, before and after the review fixes (block-level description parsing, uuid checks on `project` and `ref`, clean errors for network failures): `list` for `ready` returned the two labelled tasks with their kinds (`kind:investigate` read as `investigate`, the other `null`) and not the unlabelled one; `fetch` split the description into brief and criteria; `comment` posted escaped HTML; `set_state` moved a task to In Progress and to Blocked/In Review, after which `list` returned it under those states and no longer under `ready`; `set_state` with `done` was refused with exit 2 before any request.

### 7.3 P1 observations (2026-12-14)

- `claude agents --json --all` on Claude Code 2.1.347 returned 22 entries. The 17 background entries carried `id`, `sessionId`, `cwd`, `name`, `kind`, `startedAt` and `state` (`blocked`, `done`, `stopped`); none carried `status` or `waitingFor`, which the docs give only while the process lives (section 1.3). The 5 interactive entries carried `pid` and `status` (`idle`, `busy`) and no `id` or `state`. `claude attach <id|name>` and `claude stop <id>` exist (`claude --help`). Fixture: `tests/fixtures/claude/2.1.347/agents.json` (observed keys, synthetic values).
- `codex app-server` (codex-cli 0.169.0) `account/rateLimits/read`: `rateLimits.primary` and `.secondary` carry `usedPercent`, `windowDurationMins` (300 and 10080) and `resetsAt` in unix seconds. Switchyard names a window by its duration, not its position.
- `gh pr list --json statusCheckRollup` (gh 2.45.0) returned `CheckRun` entries with `status` and `conclusion`; checks are summarised with the GraphQL enums `CheckStatusState`, `CheckConclusionState` and `StatusState` (docs.github.com/en/graphql/reference/checks and /commits).
- The design's example config (section 6.1) was not valid TOML: the stage lines used `;` between keys. It now uses an array of inline tables, and a unit test parses it.
- The first task refresh for three Plane projects (nine `list` calls) took about 44 seconds: each `list` call pages through all of a project's work items and filters locally. Refreshes run in a thread per source, so this delays only the task panel. Each `list` call also cost 3 context requests, so one refresh made about 45 Plane requests; two instances at once got HTTP 429 from Plane (default limit 60 a minute per API key). `list` now takes a list of states and answers them from one read of the project (SWYD-8).
- The page updated 3.8 s and 2.9 s after a hand-started session changed state (a fake `claude` whose output was edited, in a local browser), against the 15 s in P1 AC6. The check through `ssh -L` from a second machine is still the owner's.

### 7.4 P1.6 spikes: `claude -p` with a Switchyard-style MCP server (2026-12-15)

Claude Code 2.1.347, model `haiku`, a minimal stdio MCP server that logged every message it received and one tool `ping`. Run from an empty directory with the Ask argv of design section 9.5: `claude -p <q> --output-format stream-json --verbose --strict-mcp-config --mcp-config '<inline JSON>' --tools "" --allowedTools "mcp__probe__*" --session-id <uuid>`.

- **Inline `--mcp-config` with `--strict-mcp-config` under `-p`: works.** The init line listed `mcp_servers: [{name: probe, status: connected, source: dynamic}]`.
- **`--tools ""` removes every built-in tool and keeps MCP tools.** The init line's `tools` was exactly `["mcp__probe__ping"]`.
- **`--allowedTools "mcp__probe__*"` lets the tool run without a prompt.** The tool result came back and `permission_denials` was empty. Without `--allowedTools` the call was denied ("Claude requested permissions to use mcp__probe__ping, but you haven't granted it yet."), the result listed it in `permission_denials`, and the run still ended `success`, so a missing allow rule fails quietly.
- **Environment is inherited.** A variable set on the `claude -p` process (not in the config's `env`) was visible to the MCP server it started.
- **Protocol version.** Claude Code first sent `server/discover` with `_meta.io.modelcontextprotocol/protocolVersion = "2026-07-28"`. The server answered JSON-RPC "method not found" (-32601), and Claude Code fell back to `initialize` with `protocolVersion: "2025-11-25"`, then `notifications/initialized`, `tools/list`, `tools/call` (`params._meta` carries `claudecode/toolUseId` and `progressToken`). A server that implements `initialize` only and echoes the client's version works.
- **Answer text.** Without `--include-partial-messages`: one `assistant` line per message, with `tool_use` and `text` blocks; `user` lines with `tool_result`; a final `result` line with `result` (the whole answer), `session_id` and `permission_denials`. With `--include-partial-messages`: `stream_event` lines whose `event.type` is `content_block_delta` with `delta.type` `text_delta` (also `thinking_delta`), so the page can show text as it arrives.
- **`--resume <id>` continues the conversation** and the follow-up answered from it; the `session_id` stayed the same.
- **Other observations.** The owner's user-level hooks ran in the session (five `hook_started` lines before init). With no stdin, `claude -p` waits 3 s and warns ("no stdin data received in 3s"); start it with stdin from `/dev/null`.
