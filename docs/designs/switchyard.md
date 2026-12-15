# Switchyard: parallel agent runs from tracker to pull request, with a web dashboard

Switchyard is a codename. Status: DRAFT 2, design only, no code. Draft 2 applies the owner's decisions of 2026-12-14 (section 14). Tracked in Plane project SWYD: SWYD-1 (this design), SWYD-2 to SWYD-6 (phases P0 to P4), SWYD-7 (law change). Evidence: `docs/research/agent-orchestrators.md` (cited below as R§n). Supersedes the unmerged `docs/designs/unattended-runner.md` (draft 2, branch `feat/unattended-runner`); what it keeps from that design is listed in section 13.

## 1. Problem

The owner runs Claude Code and Codex sessions by hand, one terminal at a time, across several projects, usually over SSH into a Linux (WSL) host from another machine. They want to:

- hand tasks from their tracker to agents that run in parallel, unattended, each in its own worktree, and get pull requests back for review;
- see on one web page what work is in progress, which agents are running or waiting, which PRs are ready to review, and how much of each subscription is used;
- use any tracker (Plane today), avoid vendor lock-in, and pay only through their existing Claude and Codex subscriptions, not API keys;
- view and edit the laws that agents follow.

The human gates stay where the laws put them: the owner approves the plan (the ticket's acceptance criteria) before a run and reviews and merges the PR after it. Agents never merge, never push the default branch, never set Done.

## 2. Non-goals (v1)

- No hosted service, no multi-user accounts, no mobile app, no desktop app. One owner, one host, a browser.
- No own issue tracker. The tracker stays the source of truth for tasks (R§5.7).
- No terminal emulator in the browser in v1 (section 9.4).
- No agents other than Claude Code and Codex, and in v1 (P1 to P3) Codex runs no stages: Claude authors and reviews; Codex appears only in the usage panel. Codex stages come in P4 (owner decision). No model API calls by Switchyard itself.
- No auto-merge, no auto-Done, no production actions.
- No roadmap decomposition by agents: no source read shows an agent delivering a multi-ticket roadmap unattended end to end; it stays a later stage.

## 3. Constraints that shape the design

| # | Constraint | Source |
|---|---|---|
| C1 | Run the unmodified `claude` binary; the user signs in through Claude Code's own flow; never read, store or relay subscription tokens; no Agent SDK with a subscription login. | R§1.1 |
| C2 | Codex: use its own login through its own CLI and app-server; do not read `~/.codex/auth.json`. | R§1.2 |
| C3 | Usage windows can empty within minutes when runs are parallel; check usage before every dispatch. | R§1.2 (observed) |
| C4 | `claude --bg` and interactive runs need the project trusted once; `-p` does not. Trust covers the repository and its worktrees. | R§1.3 |
| C5 | Laws: worktree per change; agents load the laws (no `--bare`); two cold reviews before In Review; no merge, no default-branch push, no Done by agents, enforced mechanically and shown to block; unattended loops capped and logged (Delegation, "Autonomy ends at the PR": a draft on branch `docs/autonomy-ends-at-pr`, not yet in the laws; P3 does not start until it is merged). | ENGINEERING_LAWS.md |
| C6 | The owner reaches the host over SSH from another machine. | owner |
| C7 | This repository is public: no private project names, paths or hosts in code or docs. | repo rule |

## 4. Decisions

| # | Decision | Why | Evidence |
|---|---|---|---|
| D1 | One long-running local process (`switchyard serve`) holds the scheduler and the web server. Python 3.11+, standard library only in v1. | The repo's hooks are stdlib Python; the work is starting CLIs and reading their output, which needs no framework. One process means no IPC and no broker. | `hooks/*.py` |
| D2 | Unattended stages run in print mode: `claude -p --output-format stream-json --verbose` (and, from P4, `codex exec --json`), one process per stage, prompt on stdin, cwd = the run's worktree. | Print mode gives a turn cap (`--max-turns`), an exit code, a final `result` line and a `rate_limit_event` with plan usage, all from the CLI itself; it skips the trust dialog. A background session gives none of the cap and needs trust. | R§1.3, R§2.1 (Paperclip uses the same flags) |
| D3 | Sessions the owner starts by hand are shown, not driven: `claude agents --json --all`, grouped by project. Actions are "copy `claude attach <id>`" and "stop" (`claude stop <id>`). | Free visibility of work that already exists, using the supported interface. Driving interactive sessions means screen-scraping or prompt automation (R§5.2, R§5.3). | R§1.3 |
| D4 | Human takeover of a run: a run waiting on a `needs_input` stage shows its session id and the command `cd <worktree> && claude --resume <id>` (from P4 also `codex resume <id>`); the owner can also type an answer in the page, which starts one more stage with `--resume` and the answer. | Uses the CLI's own resume; no terminal emulation; works over the owner's SSH session. | R§1.3 (resume observed) |
| D5 | Source of truth: tasks in the tracker; branches, PRs and checks in git and the git host; live session state in the agent CLI. Switchyard stores only what nothing else holds: runs, stages and an append-only event log. Derived values (PR link, CI state, current usage) are computed on read. | One owner per fact; nothing to drift. Matches the earlier runner design (its D3). | R§5.7 |
| D6 | Trackers are external commands speaking JSON on stdin/stdout. The core ships no tracker client; a Plane adapter ships in the package as `switchyard/adapters/plane.py`, run as its own process (`python3 -m switchyard.adapters.plane`) and never imported by the core, so a package install brings it along (P1.7). | Any tracker in any language without touching the core; vendor code stays out of the core. Avoids Orca's shape (R§2.4). | unattended-runner D4 |
| D7 | Agents are in-process drivers behind one small interface (section 6.2). CLI-specific knowledge lives only in the driver modules and their recorded fixtures. In v1 the Claude driver implements all four methods; the Codex driver implements only `probe_usage` and `hand_sessions` (returning `[]`), and gains `argv` and `observe` in P4. | Two drivers exist from P1 (Claude for runs, Codex for the usage panel); CLI changes touch one file each. | R§2.1 |
| D8 | The git host is GitHub through the `gh` CLI, as plain functions (push a run branch, create a PR, find PR by branch, list open PRs, checks). No interface until a second host exists. | Smallest sufficient; `gh` is already how all reference projects read PRs. | R§2.3 |
| D9 | The pipeline is data: per task kind, an ordered list of stage specs in config, plus what the pipeline produces (`pr` or `report`). Kinds are named by the owner; the shipped config has `deliver` (author, defect review, criteria check, at most one fix, final check; output `pr`) and `investigate` (a read-only investigation, then an answers check; output `report`). The runner is one generic stage executor plus outcome rules. | Stages can be added, removed or re-assigned to another agent by editing config, not code (Declarative Before Imperative). | laws; unattended-runner section 4 |
| D10 | Reviews in v1 are fresh Claude sessions: each review stage is a new `claude -p` process with read-only tools, no session history and only the diff and criteria in its prompt, so it is cold in the laws' sense (separate context, minimal input, read-only). Cross-vendor review (a stage `agent` that resolves to the non-author agent, checked in code) is deferred to P4 with Codex. | Owner decision: Claude authors and reviews for now. A separate process with no shared history meets Cold Review; vendor diversity is an addition, not a requirement of the laws. | R§2.6, R§5.5; laws "Cold Review" |
| D11 | Usage: Claude windows from `rate_limit_event` lines of our own runs, and from the owner's status-line snapshot when present (newest wins); Codex windows from `codex app-server` `account/rateLimits/read`. Each reading carries its source and time; the page shows staleness. The scheduler does not start a stage when the agent's newest reading is at or above the configured ceiling. When there is no reading, or the newest is older than the maximum age and a probe gives none (Claude has no probe without a turn), at most one stage of that agent runs at a time; its own `rate_limit_event` supplies the next reading. | Only CLI-supplied data (C1, C2). The gate is the response to C3. `codex --help` (0.169) labels `app-server` "[experimental]", so the probe is isolated in the Codex driver and a failed probe counts as an unknown reading, not as zero. | R§1.2, R§1.3, R§2.5 |
| D12 | Caps per stage: turns (Claude `--max-turns`) and wall-clock seconds (both agents, enforced by killing the stage's process group). Caps per run: total turns and total seconds. No dollar caps on subscriptions. A turn cap bounds model turns, not tool calls: parallel calls in one turn count once, and the reported count can pass the cap by one (R§7.1). | Same as the earlier design (its D6); dollars do not apply on a subscription. | R§2.5, R§7.1 |
| D13 | Web UI: static HTML + vanilla JS, no build step, served by the same process; JSON API plus one Server-Sent Events stream. Binds `127.0.0.1` only; remote use through `ssh -L`. A random token is required on every API call; Host and Origin are checked. | Works over SSH from any machine (C6) with no new attack surface beyond SSH. `http.server` "is not recommended for production. It only implements basic security checks" (CPython docs, https://docs.python.org/3/library/http.server.html), so it is used only on loopback, never with `SimpleHTTPRequestHandler` (it follows symlinks), and no request data is written into headers (header-injection note in the same docs). | R§2.7 |
| D14 | Laws are files in git. The laws view reads the pinned laws file; an edit is committed on a branch in a worktree of the laws repository and opened as a PR. No laws database. | Law changes get the same review as code; one copy, no drift. | laws (Record, Provenance) |
| D15 | Enforcement does not rely on prompts: agents only edit and commit in their worktree; Switchyard alone talks to the tracker and the git remote (it pushes the run branch and opens the PR, section 7.4). Sessions get `--strict-mcp-config` with no servers and allow lists without `git push`, `git config`, `gh` or interpreters; the guard hook and deny rules are a second layer; git hooks (`core.hooksPath`) refuse default-branch pushes from any process; and Codex runs no stages until P4, whose selftest must show the blocks for Codex first (section 10). | The laws' "apply means tested". | unattended-runner D7; R§6 |
| D16 | Models reach Switchyard through its own MCP server (`python3 -m switchyard mcp`, stdio, standard library), a thin client of the HTTP API of section 9.1: every tool is one API call, so a model can do nothing the page cannot, and passes the same checks. The page's Ask box is a `claude -p` session with that server as its only tool source. Tools that change state never act directly: they create a pending action that the owner confirms on the page (section 9.5). |
| D17 | Switchyard installs as one command on a Linux or WSL host (`pipx install`, standard library only) and runs natively, not in a container: it drives the owner's own logged-in `claude`, `codex` and `gh`, the owner's repositories and the background-session socket, which a container could reach only by mounting the owner's credential files. `init` writes a config, `doctor` checks prerequisites, `service install` writes a systemd user unit (section 9.6). |

## 5. Architecture

```
  browser (owner's machine) --ssh -L--> 127.0.0.1:<port>
                                            |
                         switchyard serve (one process)
   +------------------+---------------------+--------------------+-----------------+
   | web (http.server)| scheduler + runner  | drivers            | store (sqlite3) |
   | JSON, SSE, static| queue, gates, stages| claude.py codex.py | runs, stages,   |
   +------------------+---------------------+--------------------+ events          |
            |                  |                      |            +-----------------+
            |          tracker command          claude / codex CLIs (user's logins)
            |          (adapters.plane,         git worktree, gh
            |           local file tracker)
```

Modules (`switchyard/`), each with one job:

| Module | Job | Target size (v1) |
|---|---|---|
| `config.py` | parse `switchyard.toml` (tomllib) into the config dataclasses; reject invalid config at start, including the forbidden tool entries of section 10 | 200 |
| `model.py` | dataclasses and literals in section 6 | 150 |
| `store.py` | sqlite3 schema, inserts, the claim, queries | 200 |
| `drivers/claude.py`, `drivers/codex.py` | build argv, parse output lines, usage probe, list hand-started sessions | 200 each |
| `tracker.py` | run the tracker command, validate JSON; `local` file tracker for tests | 120 |
| `githost.py` | `gh` calls | 100 |
| `collector.py` | refresh the read-only sources (hand-started sessions, tasks, PRs, usage), each in its own thread on its own interval, and hold the page state | 150 |
| `worktrees.py` | `git worktree add/remove`, per-project setup commands | 120 |
| `runner.py` | execute one stage: spawn, stream, caps, map exit to status | 200 |
| `pipeline.py` | run a run: stage order, outcome rules, records to tracker | 200 |
| `scheduler.py` | dispatch loop, gates, concurrency | 150 |
| `web.py` + `static/` | API, SSE, token, Host/Origin checks; one HTML page, one JS file, one CSS file (the page's `Content-Security-Policy: default-src 'self'` rules out inline styles) | 250 + 400 JS |
| `selftest.py` | section 10 | 150 |

The sizes are budgets: a module that outgrows its budget by half is a signal to look for over-building before adding more.

## 6. Data model

### 6.1 Configuration (`switchyard.toml`, versioned by the owner, outside this repo)

```toml
[server]
port = 8790                       # binds 127.0.0.1 only
state_dir = "~/.local/state/switchyard"   # sqlite file and stage logs

# Values below are the initial values of section 14.2, not measurements.
[usage]
ceiling_pct = { five_hour = 80, seven_day = 85 }   # no new stage at or above
max_age_s = 900                   # older readings count as unknown
# claude_snapshot = "/path/to/usage-snapshot.json"   # optional, see D11: a file the owner's status line writes,
#   {"updated_at": <unix ms>, "rate_limits": <the rate_limits object Claude Code passes the status line>}

[limits]
max_parallel = 2                  # stages running at once, all projects
max_parallel_per_agent = { claude = 2 }
max_diff_bytes = 200000            # review stages get the diff inline; a larger diff fails the stage

[agents.claude]
command = "claude"                # path or name on PATH
guard_plugin = "eng-laws@eng-laws" # must appear in every stage's init line, or the stage is killed (section 7.2)
plugins = {}                      # other plugins to enable or disable in stage sessions, e.g. { "some@market" = false }
# Tool lists per role, passed as --allowedTools / --disallowedTools. Switchyard appends the deny
# rules of section 10; an entry in the fixed forbidden set (section 10) is rejected at start.
roles.write = { allow = ["Read", "Grep", "Glob", "Edit", "Write", "Bash(git status:*)", "Bash(git diff:*)", "Bash(git add:*)", "Bash(git commit:*)"] }
roles.read  = { allow = ["Read", "Grep", "Glob", "Bash(git diff:*)", "Bash(git log:*)", "Bash(git show:*)"], deny = ["Edit", "Write", "NotebookEdit"] }
[agents.codex]
command = "codex"                 # v1: usage panel only; runs no stages until P4

[trackers.plane]
command = ["python3", "-m", "switchyard.adapters.plane"]   # JSON protocol, section 6.3; `switchyard init` writes the full path of its Python
# The adapter maps the abstract states (ready, in_progress, in_review) to Plane names and reads
# its token, base URL, workspace and the ready label (agent-ready) from its own environment.

[ask]                             # the Ask box (section 9.5)
model = "sonnet"                  # passed as --model
max_turns = 15                    # passed as --max-turns
seconds = 180                     # wall clock; the process is killed after it

[laws]                            # P4: the laws view and editor (section 9.3)
repo = "/abs/path/to/laws/checkout"
file = "ENGINEERING_LAWS.md"

[[projects]]
id = "example"
repo = "/abs/path/to/checkout"    # main checkout; must be trusted once for interactive claude
default_branch = "main"
tracker = "plane"
tracker_project = "EXAMPLE"       # passed through to the adapter
author = "claude"
worktree_setup = []               # argv lists run in a new worktree, e.g. [["npm", "ci"]]
auto_dispatch = false             # true: the scheduler pulls ready + approved tasks without a click
default_kind = "deliver"          # pipeline for tasks the tracker does not tag with a kind
worktree_dir = ".claude/worktrees" # relative to repo
branch = "agent/{key}-{run8}"      # placeholders {key}, {run8}; must contain {run8} so every run gets a new branch
extra_allow = { write = [], read = [] }   # project tools added to the agent's role lists, e.g. ["Bash(npm test)"]; see section 10

# One pipeline per task kind; the kind names are the owner's. A missing or zero cap anywhere is rejected at start.
# Any stage may also set model = "<name>" and effort = "<level>"; unset means the CLI's default.
[pipelines.deliver]
output = "pr"                     # must contain a write stage; Switchyard pushes and opens the PR
run_caps = { turns = 215, seconds = 9900 }
stages = [
  { name = "author",         role = "write", agent = "author", prompt = "prompts/author.md",   caps = { turns = 50, seconds = 2700 }, asks = true },
  { name = "defect_review",  role = "read",  agent = "claude", prompt = "prompts/review.md",   caps = { turns = 25, seconds = 900 } },
  { name = "criteria_check", role = "read",  agent = "claude", prompt = "prompts/criteria.md", caps = { turns = 25, seconds = 900 } },
  { name = "fix",            role = "write", agent = "author", prompt = "prompts/fix.md",      caps = { turns = 40, seconds = 1800 }, when = "on_findings", asks = true },
  { name = "final_check",    role = "read",  agent = "claude", prompt = "prompts/criteria.md", caps = { turns = 25, seconds = 900 }, when = "after_fix" },
]

[pipelines.investigate]
output = "report"                 # read stages only; the report is posted to the ticket, no PR
run_caps = { turns = 125, seconds = 6300 }
stages = [
  { name = "investigate",    role = "read",  agent = "author", prompt = "prompts/investigate.md", caps = { turns = 50, seconds = 2700 }, asks = true },
  { name = "criteria_check", role = "read",  agent = "claude", prompt = "prompts/answers.md",     caps = { turns = 25, seconds = 900 } },
]
```

Each review stage is a new process with no `--resume`, so it shares no history with the author (D10).

### 6.2 Types (`switchyard/model.py`)

```python
AgentName = Literal["claude", "codex"]                    # keys of DRIVERS in drivers/__init__.py
Role = Literal["write", "read"]                           # read: read-only tools or sandbox
StageWhen = Literal["always", "on_findings", "after_fix"]
StageStatus = Literal["queued", "running", "succeeded", "needs_input", "capped", "failed", "stopped"]
Outcome = Literal["review_ready", "checks_failed", "capped", "failed", "stopped"]
UsageWindowName = Literal["five_hour", "seven_day"]

@dataclass(frozen=True)
class Caps:
    turns: int                     # Claude --max-turns; Codex has no turn flag in exec mode, so only seconds bind
    seconds: int                   # wall clock of the stage process, enforced by the runner; run caps sum stage values only

@dataclass(frozen=True)
class StageSpec:
    name: str
    role: Role
    agent: Literal["author"] | AgentName   # "author" = the project's author agent; P4 may add a non-author choice
    prompt: str                    # template path; placeholders listed in section 7.3
    caps: Caps
    when: StageWhen = "always"
    asks: bool = False             # may stop with questions for the owner; only such stages are resumed by an answer
    model: str | None = None       # Claude --model, Codex -m (P4); None = the CLI's default
    effort: str | None = None      # Claude --effort; Codex: P4; None = the CLI's default

@dataclass(frozen=True)
class Pipeline:                    # one per task kind, from [pipelines.<kind>]
    output: Literal["pr", "report"]   # pr: at least one write stage; report: read stages only (checked at start)
    run_caps: Caps
    stages: tuple[StageSpec, ...]

@dataclass(frozen=True)
class Project:
    id: str
    repo: str
    default_branch: str
    tracker: str
    tracker_project: str
    author: AgentName
    worktree_setup: tuple[tuple[str, ...], ...] = ()
    auto_dispatch: bool = False
    default_kind: str = "deliver"
    worktree_dir: str = ".claude/worktrees"
    branch: str = "agent/{key}-{run8}"
    extra_allow: dict[Role, tuple[str, ...]] = field(default_factory=dict)

@dataclass(frozen=True)
class RoleTools:
    allow: tuple[str, ...]
    deny: tuple[str, ...] = ()

@dataclass(frozen=True)
class AgentConfig:
    name: AgentName
    command: str
    roles: dict[Role, RoleTools]   # empty for an agent that runs no stages (Codex in v1)
    guard_plugin: str | None = None   # Claude: required in every stage's init line
    plugins: dict[str, bool] = field(default_factory=dict)   # written into the stage settings file

@dataclass(frozen=True)
class Task:                        # from the tracker; stored only as Run.task_snapshot
    ref: str                       # tracker id, opaque
    key: str                       # human identifier, e.g. "EX-12"
    title: str
    url: str
    state: str                     # tracker state name
    kind: str | None               # a pipeline name; None = the project's default_kind
    brief: str                     # problem, rationale, constraints
    criteria: tuple[str, ...]      # pr pipelines: checkable criteria; report pipelines: questions to answer
    plan_approved: bool            # gate 1; the adapter decides how the tracker marks it

@dataclass(frozen=True)
class UsageReading:
    agent: AgentName
    window: UsageWindowName
    used_pct: float
    resets_at: int                 # unix seconds
    source: Literal["claude_rate_limit_event", "claude_statusline", "codex_app_server"]
    observed_at: int

@dataclass(frozen=True)
class Observation:                 # what a driver extracts from one output line
    kind: Literal["session", "turn", "usage", "result", "error"]
    session_id: str | None = None
    usage: tuple[UsageReading, ...] = ()
    ok: bool | None = None         # for result
    text: str | None = None        # final message for result, message for error
    error_kind: Literal["rate_limited", "auth", "max_turns", "other"] | None = None

@dataclass(frozen=True)
class HandSession:                 # a session the owner started: one entry of `claude agents --json --all` (R§1.3, R§7.3)
    agent: AgentName
    session_id: str
    id: str | None                 # background sessions only; interactive sessions have none
    kind: str                      # background | interactive
    cwd: str
    name: str | None
    state: str | None              # background sessions: working | blocked | done | failed | stopped
    status: str | None             # while the process lives: busy | waiting | idle
    waiting_for: str | None        # while the process lives
    started_at: int                # unix milliseconds

class Driver(Protocol):
    name: AgentName
    def argv(self, spec: StageSpec, prompt_file: str, session_id: str | None, resume: bool) -> list[str]: ...  # Codex: P4
    def observe(self, line: str) -> list[Observation]: ...                                                    # Codex: P4
    def probe_usage(self) -> list[UsageReading]: ...      # Claude returns [] (no probe without a turn)
    def hand_sessions(self) -> list[HandSession]: ...     # Codex returns [] in v1
```

`argv` and `observe` are pure functions, tested against recorded output files (section 11).

### 6.3 Tracker command protocol

One executable per tracker. It reads one JSON object on stdin and writes one JSON object on stdout. Non-zero exit means failure; stderr is logged.

| `op` | request fields | response |
|---|---|---|
| `list` | `project`, `states` (non-empty list of `ready` \| `in_progress` \| `in_review`, mapped by the adapter) | `{"tasks": {<state>: [Task, ...]}}`, one entry per requested state (tasks without `brief` and `criteria` if the tracker makes them expensive) |
| `fetch` | `project`, `ref` | `Task` |
| `comment` | `project`, `ref`, `body` (plain text; an adapter may render it) | `{}` |
| `set_state` | `project`, `ref`, `state` (`in_progress` \| `in_review`) | `{}` |

There is no `set_state` value for Done or closed, so Switchyard cannot send one. The Plane adapter reads its token, base URL and workspace from the environment, never from Switchyard's config. Readiness is one label, `agent-ready` (owner decision): the owner adds it when the acceptance criteria are final, so it also means plan approval. One `list` call answers every requested state, so an adapter reads a project once per refresh: the Plane adapter spends 3 requests (project, states, labels) plus one per 100 work items, against Plane's default of 60 requests a minute per API key (`API_KEY_RATE_LIMIT`, self-hosting docs), shared with the owner's other tools; two Switchyard instances doing one `list` per state hit it (HTTP 429, 2026-12-14). `ready` returns tasks that carry the label and whose state is in Plane's `backlog` or `unstarted` group; `plan_approved` is true exactly when the label is present. `kind` is the name after a `kind:` label (for example `kind:investigate`), or null; with two or more such labels it is their names joined by `,`, which no pipeline name can match (pipeline names are `[A-Za-z0-9_-]+`, checked at start), so dispatch refuses the task. The adapter refuses a `project` or `ref` that is not a Plane id. Its own settings (label name, kind prefix, state names, task URL template) are environment variables listed in its header. Criteria come from the description: every block after a heading that starts with "Acceptance criteria". A `local` tracker (a JSON file) ships for tests.

### 6.4 Store (`state_dir/switchyard.sqlite3`)

```sql
CREATE TABLE runs (
  id            TEXT PRIMARY KEY,          -- uuid
  project       TEXT NOT NULL,
  task_ref      TEXT NOT NULL,
  task_snapshot TEXT NOT NULL,             -- JSON Task as given to the agents (audit: what they were told)
  author        TEXT NOT NULL,             -- AgentName
  worktree      TEXT NOT NULL,             -- absolute path
  branch        TEXT NOT NULL,             -- agent/<key>-<run8>, new for every run
  base_commit   TEXT NOT NULL,             -- origin/<default_branch> commit the branch started from
  started_at    INTEGER NOT NULL,
  ended_at      INTEGER,
  outcome       TEXT                       -- Outcome, set once when the run ends; NULL while running or waiting for an answer
);
-- The claim: at most one active run per task. INSERT fails if one exists.
CREATE UNIQUE INDEX one_active_run ON runs(project, task_ref) WHERE ended_at IS NULL;

CREATE TABLE stages (
  run_id      TEXT NOT NULL REFERENCES runs(id),
  seq         INTEGER NOT NULL,
  name        TEXT NOT NULL,
  agent       TEXT NOT NULL,
  session_id  TEXT,
  status      TEXT NOT NULL,               -- StageStatus
  started_at  INTEGER,
  ended_at    INTEGER,
  turns       INTEGER,
  exit_code   INTEGER,
  output      TEXT,                        -- final message; full stream in state_dir/logs/<run>/<seq>.jsonl
  cli_version TEXT,                        -- from the init line, for the regression corpus
  PRIMARY KEY (run_id, seq)
);

CREATE TABLE events (                      -- append-only; the "logs what it did" record
  id     INTEGER PRIMARY KEY,
  at     INTEGER NOT NULL,
  run_id TEXT,
  kind   TEXT NOT NULL,                    -- see list below
  data   TEXT NOT NULL                     -- JSON
);
```

Event kinds: `dispatch_refused` (with the gate that refused), `run_started`, `stage_started`, `stage_ended`, `usage` (one `UsageReading`), `tracker_call`, `tracker_error`, `owner_action` (stop, answer, dispatch), `guard_missing` (a stage killed because its `init` line lacked the guard plugin), `run_audit` (at the end of a run: PR state from `gh`, task state from the tracker, whether the run's branch head differs from `base_commit` and is reachable from `origin/<default_branch>`; a merged PR, a Done task or such a head is a gate crossing), `run_ended`. The current usage per agent and window is the newest `usage` event; nothing else stores it.

### 6.5 State machines

Stage: `queued -> running -> succeeded | needs_input | capped | failed | stopped`. Mapping from the CLI: exit 0 with a `result` line and no questions -> `succeeded`; a stage with `asks = true` wrote questions in its final message (a fixed heading its prompt requires) -> `needs_input`; a stage with `asks = false` that writes that heading -> `failed`; `max_turns` error or the wall-clock kill -> `capped`; `rate_limited` -> `capped` (the plan limit was hit while the stage ran; before a stage starts the usage gate makes it wait instead, section 7.2); owner stop -> `stopped`; anything else -> `failed`. Empty review output from a non-empty diff -> `failed`.

Verdicts: read-stage prompts require the laws' fixed output, one line `<criterion id>: PASS|FAIL|UNVERIFIABLE <evidence>` per criterion, then finding lines under the heading `## Findings`. A stage's output has *findings* when it has a `FAIL` line or at least one line under `## Findings`. `when = "on_findings"` holds when any earlier stage of the run has findings; `when = "after_fix"` holds when a `fix` stage of the run succeeded. The *last verdict* is the output of the last read stage that has at least one criterion line.

A run whose last stage is `needs_input` is waiting: it has no outcome, keeps its claim and holds no stage slot. Run outcome when the run ends, in precedence order (adapted from the earlier design): `stopped` > `failed` > `capped` > `checks_failed` (the last verdict has a `FAIL` or no `PASS`) > `review_ready` (the last verdict has no `FAIL` and at least one `PASS`).

## 7. Flows

### 7.1 Dispatch

1. Candidates: the owner clicks "Run" on a task in the page, or, for projects with `auto_dispatch = true`, the scheduler lists `ready` tasks every 60 seconds.
2. Gates, in order; the first that fails writes `dispatch_refused` and the task waits: `plan_approved`; selftest marker current (section 10); the task's kind (or the project's `default_kind`) names a pipeline; the task has at least one criterion; `git fetch origin` succeeds; usage under ceiling and fresh for the author agent (D11); concurrency limits; claim insert succeeds.
3. `set_state in_progress`, comment "run started" with the run id.
4. Create the worktree: `git worktree add <repo>/<worktree_dir>/run-<key>-<run8> -b <branch> origin/<default_branch>`, where `<branch>` is the project's `branch` template filled in and `<run8>` is the first 8 characters of the run id, so every run, re-runs included, gets a new branch and worktree; record `base_commit`; run `worktree_setup`. A failure here ends the run `failed`.

### 7.2 Stages

For each stage spec in order, skipping those whose `when` does not hold: resolve the agent (`author` means the project's author agent), check the usage gate again (a refused stage waits without using the run caps; the page shows the wait and the owner can stop the run), render the prompt, start the process with cwd = worktree, a fresh `--session-id` (Claude) or capture the session id from the first line (Codex), stream lines to the log file and through `observe`, enforce the wall-clock cap, record the stage. The process gets an environment built from an allow-list (`HOME`, `PATH`, `LANG`, `TERM`, `USER`), never Switchyard's own environment, so the tracker adapter's credentials never reach an agent. Agents need no network credentials of their own beyond the CLI's login: they do not push (section 7.4). Run caps count stage turns and stage seconds only. A stage that ends `capped`, `failed` or `stopped` ends the run; there is no retry.

Agent flags (role `write` / `read`):

- Claude: `-p --output-format stream-json --verbose --max-turns N --session-id <uuid> --strict-mcp-config --permission-prompts none --allowedTools <role allow + project extra_allow> --disallowedTools <role deny + section 10 rules>`, plus `--model` and `--effort` when the stage sets them, and `--settings <state_dir>/stage-settings.json`, written by Switchyard with `enabledPlugins` = the guard plugin (true) and the agent's `plugins` map. On the spike host the guard plugin was enabled only per project (R§7.1); the file makes the guard independent of where the owner enabled it. The runner reads the `init` line before anything else: if its `plugins` list lacks the guard plugin, it kills the stage's process group at once and the stage ends `failed` with a `guard_missing` event; this was seen in 1 of 15 spike runs, cause unknown. Never `--bare`, never `bypassPermissions`. Prompt on stdin.
- Codex (P4, after the P4 spikes and selftest): `exec --json -s workspace-write|read-only -C <worktree> -c mcp_servers={} -o <last-message file> -`.

### 7.3 Prompts

Templates in the project or this repo, with placeholders `{task.key}`, `{task.title}`, `{task.brief}`, `{task.criteria}`, `{worktree}`, `{branch}`, `{default_branch}`, `{diff}` (review stages only; the diff text inline, cut off at a configured size, larger diffs fail the stage), `{findings}` (fix stage). Templates of stages with `asks = true` end with the questions rule: "If you cannot proceed without information, stop and write your questions under the heading `## Questions for the owner`." Templates of read stages require the verdict format of section 6.5 instead. The author template tells the agent to commit its work on the current branch and not to push.

### 7.4 End of a run

Switchyard, not an agent: for a run of an `output = "pr"` pipeline ending `review_ready` or `checks_failed` with commits beyond `base_commit`, pushes the branch from the main checkout, not the worktree, so the project's unmodified hooks run (`git -C <repo> push origin refs/heads/<branch>:refs/heads/<branch>`, never a default-branch refspec, never force), and opens the PR with `gh pr create --head <branch> --base <default_branch>`, its body carrying the delegation record (what was delegated, to which agents, the review outcomes, deferred items). It then posts one summary comment to the ticket (outcome, per-stage turns and seconds, usage before and after, remaining FAIL and UNVERIFIABLE items, and a warning when the diff touches the hooks directory or `.claude/`), sets `in_review` for every outcome, writes `run_audit`, and marks the run ended. `in_review` is the owner's queue (in Plane the state is Blocked/In Review); the comment names the outcome. To re-run a task, the owner moves it back to the ready state in the tracker; nothing retries on its own. The worktree is kept until the owner removes it from the page after merge. For `output = "report"` pipelines there is no PR: the summary comment carries the report (the first stage's final message) and the verdict.

### 7.5 Needs input and takeover

A run waiting on a `needs_input` stage keeps the task `in_progress` and posts the questions as a ticket comment. The page shows the questions, the session id and the resume command. "Answer" starts one extra stage of the same agent with `--resume <session-id>` and the owner's text, with the caps of the stage that asked, counted against the run caps, then continues the pipeline where it stopped. Only stages with `asks = true` are resumed, so a review stage is never resumed (D10). The run caps leave room for one answer stage of author size (section 14.2); a second answer may hit the run cap. An owner who takes over by hand in a terminal stops the run in the page afterwards.

### 7.6 Hand-started sessions

Every 10 seconds the server runs `claude agents --json --all` and groups entries by `cwd` under the matching project (the longest `repo` that contains it, so worktrees count; otherwise "other"). The page shows name, kind, state, status and `waitingFor` when present, age, and the `claude attach <id>` command for background sessions; interactive sessions have no id (R§7.3).

A session is live when its entry has `status`: Claude Code gives `status` and `waitingFor` only while the process exists (R§7.3). An entry without `status` keeps the last `state` its session wrote, so a `blocked` or `working` entry whose process is gone is not waiting for anyone and not working; it is counted as "not running", never as needing the owner. For a live background session the page shows the tail of `claude logs <id>` with terminal escapes removed (`CSI`, `OSC`, other `ESC` sequences, and text a carriage return overwrote); `claude logs` reads from the background-session daemon, so it fails for a session whose process is gone, and the page shows that error.

## 8. Web UI

One page, four panels, live through SSE:

1. **Needs you**: runs waiting for an answer, runs ended `checks_failed`, `capped` or `failed`, stages refused by a gate for more than the configured wait, hand-started sessions in state `blocked`.
2. **Running**: active runs with their current stage, agent, elapsed time and turns against caps; Stop button.
3. **Ready for review**: runs `review_ready` with PR link, checks state (from `gh`), review outcomes; plus other open PRs per project.
4. **Usage**: per agent and window, percent used, reset time, source and age.

Secondary views: project task list from the tracker (`ready`, `in_progress`, `in_review`) with a Run button; run detail (stages, outputs, log tail); laws (section 9.3).

Layout rules (SWYD-8), so the page reads at a glance:

- At 1440x900 and wider the page does not scroll: a header holds the project filter, one usage meter per agent and window (fill to `used_pct`, a tick at the ceiling, red when at or over it, dimmed when older than `max_age_s`), a track of counts (ready, in progress, in review, open PRs with the failing count) and signal counts (needs you, busy, not running). Below it the panels are columns that scroll inside. Narrower screens stack the columns and scroll the page.
- Nothing is hidden without a count: sessions that are not live fold into a line that gives their number and opens the list: those that ended (`done`, `stopped`, `failed`) one line per project under Sessions, the rest ("not running") one line under Needs you, the same count as the header's "not running".
- The project filter applies to every panel and to the track; usage is per agent, so it ignores the filter.
- A task title opens a drawer with the task's brief and acceptance criteria, fetched when opened (`fetch`, section 6.3); its key links to the tracker when the adapter gives a URL. A live background session has a Logs button that opens its log tail in the same drawer.
- Each item is one line: a lamp (red needs you, green busy or checks passing, amber checks running, grey idle, hollow not running), the key or name, the title, then the facts on the right.

## 9. Server

### 9.1 API

`GET /` static page; `GET /api/state` everything the panels need; `GET /api/tasks/<project>/<ref>` one task with brief and criteria through the adapter's `fetch` (404 for a project not in the config, 502 with the adapter's message when it fails); `GET /api/sessions/<id>/logs` `{id, text}` from `claude logs <id>` (404 unless `<id>` is the `id` of a session in the current list, so request data never reaches the CLI's arguments otherwise; 502 with the CLI's message); `GET /api/events` SSE (`state` events after any change), read by the page with `fetch` and a stream reader so it sends the token header like every other call (`EventSource` cannot set headers); `POST /api/runs` `{project, task_ref}`; `POST /api/runs/<id>/stop`; `POST /api/runs/<id>/answer` `{text}`; `POST /api/worktrees/<run>/remove`; `POST /api/sessions/<id>/stop` (hand-started session, `claude stop <id>`); `POST /api/ask` `{text, conversation}`, answered with the Ask's events as JSON lines (P1.6, section 9.5); `POST /api/pending/<id>/confirm` and `/cancel` (P2, page only, section 9.5); P4: `GET /api/laws`, `POST /api/laws` (section 9.3).

### 9.2 Security

- Bind `127.0.0.1` only. Remote use: `ssh -L 8790:127.0.0.1:8790 <host>`, then open `http://127.0.0.1:8790/#<token>`.
- Token: 32 bytes from `secrets`, never written to the store or a log file; `serve` prints it with the URL only when it makes a new one, since a service's output goes to the journal, and `switchyard url` prints that URL again for a new browser; compared with `hmac.compare_digest`. From P1.7 it is stable (owner decision 2026-12-15): `serve` keeps it, with the URL, in the endpoint file (section 9.6, mode 0600) and reuses it on every start, so the page and an MCP client survive a restart. To rotate it, stop `serve` and delete the endpoint file. The page takes it from the URL fragment once, keeps it in `localStorage`, removes it from the address bar, and sends it as the `X-Switchyard-Token` header on every request, the event stream included; on a 401 it forgets the token and asks for the printed URL. The token guards the API against other local programs, for example Windows programs reaching WSL's loopback through `localhostForwarding`; from P2 the API starts agents that write to the owner's repositories.
- Reject a request whose `Host` is not `127.0.0.1:<port>` or `localhost:<port>` (DNS rebinding) and any POST whose `Origin` is present and not the same. P1 has no POST endpoint; the Origin check arrives with the first one (P2).
- Static files from a fixed in-memory map, never from a filesystem path in the request. No request data in response headers.
- No secrets in the store or logs: the tracker adapter holds its own token; Switchyard never sees a Claude or Codex credential (C1, C2).

### 9.3 Laws (P4)

`GET /api/laws` returns `[laws] file` from the `[laws] repo` checkout and its version (`git describe --tags`). An edit creates a worktree of the laws repository on branch `laws/<slug>`, writes the file, commits, pushes and opens a PR with `gh`; the page shows the PR link. Projects pick up a change only when they bump their pin, as today.

### 9.4 Terminal in the browser

Not in v1. The owner already has a terminal on the host; the page gives the exact command. If the attach command proves insufficient in use, a later phase may add xterm.js over a WebSocket bound to the same token, with `claude attach <id>` in a PTY; that needs one dependency and a design note first.

### 9.5 Model access: MCP server and Ask

The owner asks questions about Switchyard, and later tells it what to do, in plain language: from the page's Ask box, or from any MCP client (for example the owner's own Claude Code session).

**MCP server.** `python3 -m switchyard mcp` speaks MCP over stdio: newline-delimited JSON-RPC on stdin and stdout, logs on stderr only (MCP specification 2026-07-28, transports/stdio). It answers `initialize` (echoing the client's `protocolVersion`), `tools/list` and `tools/call`; any other request gets JSON-RPC error -32601, which makes Claude Code 2.1.347 fall back from its `server/discover` to `initialize` (R§7.4). It holds no state and reads no file: each tool call is one request to the running `switchyard serve` at `http://127.0.0.1:<port>` with the `X-Switchyard-Token` header. Port and token come from the environment (`SWITCHYARD_URL`, `SWITCHYARD_TOKEN`), or, when both are unset, from the endpoint file of section 9.6 (from P1.7), found through the `state_dir` of the config (`--config`, default `~/.config/switchyard/switchyard.toml`) and read again on each call; never from arguments, which other users of the host can read. A failed request becomes a tool result with `isError: true` and the API's error message.

Tools are data: one registry that `tools/list` and `tools/call` both read, so adding a tool is one entry.

```python
@dataclass(frozen=True)
class McpTool:
    name: str             # MCP tool name
    description: str      # shown to the model: what it returns or proposes, when to use it
    input_schema: dict    # JSON Schema of the arguments
    method: Literal["GET", "POST"]
    path: str             # API path template; arguments fill {placeholders} (URL-quoted), the rest go in the JSON body
    action: bool          # True: changes state, so the API answers with a pending action (below)
    phase: str            # phase that ships it
    view: Callable[[dict, dict], object] | None = None   # narrows the API's answer with the arguments (for /api/state)

TOOLS: tuple[McpTool, ...]
```

| Tool | Call | Action | Phase |
|---|---|---|---|
| `get_overview` | `GET /api/state`, reduced to counts per project, needs-you items and usage | no | P1.6 |
| `list_sessions` | `GET /api/state` `hand_sessions` (and runs from P2), optional `project` | no | P1.6 |
| `get_session_logs` | `GET /api/sessions/{id}/logs` | no | P1.6 |
| `list_tasks` | `GET /api/state` `tasks`, optional `project` and `state` | no | P1.6 |
| `get_task` | `GET /api/tasks/{project}/{ref}` | no | P1.6 |
| `list_prs` | `GET /api/state` `prs`, optional `project` | no | P1.6 |
| `get_usage` | `GET /api/state` `usage` and `usage_limits` | no | P1.6 |
| `start_run` | `POST /api/runs` `{project, task_ref}` | yes | P2 |
| `stop_run` | `POST /api/runs/{id}/stop` | yes | P2 |
| `answer_run` | `POST /api/runs/{id}/answer` `{text}` | yes | P2 |
| `stop_session` | `POST /api/sessions/{id}/stop` | yes | P2 |
| `get_run` | `GET /api/runs/{id}` (stages, outcomes, log tail) | no | P2 |

The read tools that filter `/api/state` do so in the MCP server, so the API keeps one state endpoint.

**Pending actions (from P2).** A POST that comes with the header `X-Switchyard-Origin: mcp` (the MCP server always sends it) does not act: the server checks it as it would the page's request (same gates, section 7.1) and, if it would pass, stores a pending action and answers `{"pending": <id>, "summary": "<what will happen>"}`. The page shows pending actions at the top of Needs you with Confirm and Cancel; Confirm (`POST /api/pending/<id>/confirm`, page only) performs the action and re-checks the gates at that moment. A pending action expires after 10 minutes unconfirmed. Reason: text the model reads (task briefs, PR titles, logs) is written by others and can carry instructions; a confirmation by the owner keeps every change an owner decision, as clicking a button is today. Event kinds `action_proposed`, `action_confirmed`, `action_expired` join section 6.4.

```python
@dataclass(frozen=True)
class PendingAction:
    id: str
    tool: str             # McpTool.name
    method: str
    path: str             # the resolved API path
    body: dict
    summary: str          # one line the page shows, built by the server, not by the model
    created_at: float
    expires_at: float     # created_at + 600
```

Pending actions live in memory: a restart drops them, and the owner asks again.

**Ask box.** A text field in the header; the answer and a follow-up field open in the drawer. `POST /api/ask` `{text, conversation}` (`conversation` is null for a new question, else the session id of the previous answer) starts, one at a time, in `state_dir/ask` (an empty directory, so no project instructions load):

```
claude -p --output-format stream-json --verbose --include-partial-messages
  --strict-mcp-config --mcp-config '{"mcpServers": {"switchyard": {"command": "python3", "args": ["-m", "switchyard", "mcp"]}}}'
  --tools "" --allowedTools "mcp__switchyard__*"
  --append-system-prompt <text of switchyard/prompts/ask.md>
  --model <[ask] model> --max-turns <[ask] max_turns>
  (--session-id <new uuid> | --resume <conversation>)
```

with `SWITCHYARD_URL` and `SWITCHYARD_TOKEN` in its environment for the MCP server it starts. The question goes in on stdin, never in the argv, so text such as `--help` is not read as a flag (checked 2026-12-15 on 2.1.347). The response to the POST is the Ask's events as JSON lines: `{"type": "tool", "name"}` for each tool call, `{"type": "text", "text"}` for each `text_delta` stream event, and one `{"type": "done", "conversation", "error"}`; the page shows the text as it arrives, as plain text (`prompts/ask.md` asks for no Markdown). Closing the response (the drawer closes, or a new question replaces it) kills the process; a run whose `result` line lists `permission_denials` is shown as failed, because a denied tool call does not fail the run by itself (R§7.4). `--tools ""` removes every built-in tool, so the session reads Switchyard only through its tools: no files, no shell, no web. `--bare` is not used: it authenticates only with an API key (`claude --help`), and Switchyard runs on the owner's subscription (C1). The usage gate applies: at or over a ceiling the box refuses with the reason. The process is killed after `[ask] seconds`. `prompts/ask.md` says what Switchyard is, names the tools, asks for short answers that cite task keys, PR numbers and session ids, and says that actions only propose.

The same MCP server works outside the page. Until P1.7 the owner gives it the two environment variables, copied from the URL `switchyard serve` prints, and the token changes on every restart. From P1.7 it reads the endpoint file, so one `claude mcp add switchyard -- switchyard mcp` lasts (form from `claude mcp add --help`, Claude Code 2.1.347).

**Security.** `POST /api/ask` brings the first POST endpoint, so the `Origin` check of section 9.2 arrives with it. The Ask session has no built-in tools and its MCP server can only call the API with the same token the page uses; action tools only propose.

### 9.6 Install and run (P1.7)

The owner, or any user, sets Switchyard up on a Linux or WSL host with:

```
pipx install git+https://github.com/<owner>/<repo>@<tag>    # or: uv tool install
switchyard init          # writes ~/.config/switchyard/switchyard.toml from questions: repos, tracker, port
switchyard doctor        # checks prerequisites, one line each
switchyard serve         # or: switchyard service install, then systemctl --user enable --now switchyard
claude mcp add switchyard -- switchyard mcp    # optional: Switchyard tools in the owner's own Claude Code
```

- **Package.** `pyproject.toml` declares the `switchyard` console script (`switchyard.__main__:main`) and no dependencies. Requires Python 3.11 or later (`tomllib`). Subcommands: `serve`, `mcp`, `init`, `doctor`, `url`, `service`. The `--config` default is `~/.config/switchyard/switchyard.toml`. The Ask box (section 9.5) starts `switchyard mcp` through the same command, so nothing else is started by hand: an MCP client starts a stdio server as its own child process (MCP specification 2026-07-28, transports/stdio).
- **`init`** asks for the port and, for each project, an id, the repository path, the default branch (offering the checkout's `origin/HEAD`) and the tracker project. It writes the config with the section 14.2 usage values, `claude` (and `codex`, when it is on `PATH`) by full path, and the Plane adapter as `[<this Python>, "-m", "switchyard.adapters.plane"]`. Sections for later phases (`[limits]`, `[[pipelines]]`) are left out until those phases. It never overwrites an existing file.
- **`doctor`** runs checks declared as data, one entry each, and exits non-zero when a required one fails. It runs only the tools' own status commands and never opens a Claude or Codex credential file (C1, C2).

```python
@dataclass(frozen=True)
class Check:
    name: str               # printed first on its line
    argv: tuple[str, ...]   # command run; empty for checks done in Python
    required: bool          # False: a failure is a warning
    fix: str                # one line printed when it fails

CHECKS: tuple[Check, ...]   # python >= 3.11; config parses; git; gh, and `gh auth status`; claude, and `claude --version`;
                            # codex (required only if [agents.codex] is configured); each tracker command answers
                            # a `list` for one project; the port is free or serve already holds it
```

- **Endpoint file.** On start `serve` reads the token from `<state_dir>/endpoint` if the file holds one, else makes a new one, and writes `{"url": ..., "token": ...}` back: created with `os.open(..., O_CREAT | O_EXCL | O_WRONLY, 0o600)` as a temporary name, then renamed over the old file, so no other user can read it at any moment. `state_dir` is created with mode 0700. The file stays after a stop, since it holds the stable token (section 9.2); when `serve` is not running, the MCP server's request fails with "switchyard serve is not running at <url>". Owner decision 2026-12-15: any process running as the owner can already read the owner's Claude and `gh` logins, so a file readable only by the owner adds little exposure, and it lets an MCP client outside the page survive a restart.
- **Service.** `switchyard service install` writes `~/.config/systemd/user/switchyard.service` (`ExecStart=<path of switchyard> serve --config <path>`, `Restart=on-failure`) and prints the `systemctl --user` commands and `loginctl enable-linger`; it runs none of them. The unit sets `Environment=PATH=` to the `PATH` of the shell that installs it, since the user manager's own `PATH` usually lacks `~/.local/bin`, where `claude` and the `switchyard` command often live, and `EnvironmentFile=-~/.config/switchyard/env` (full path written), where the owner puts the tracker adapter's variables (for Plane, `PLANE_API_KEY`, `PLANE_BASE_URL`, `PLANE_WORKSPACE_SLUG`; mode 0600). It refuses to overwrite an existing unit. On a host where systemd is not PID 1 (WSL without `[boot] systemd=true` in `/etc/wsl.conf`) it says so and writes nothing; the owner runs `switchyard serve` in a terminal instead.
- **Not in v1:** a container image, and other operating systems than Linux and WSL.

## 10. Enforcement and selftest

Blocked for every agent session: any `git push`, any `gh` command, `git config`, edits under the main checkout's `.git/` (a linked worktree's `.git` is a file pointing there, so rules name `<repo>/.git/` by absolute path), edits of the hooks directory (in the main checkout and in the run's worktree) and of `.claude/settings*`, and any tracker access.

The tool lists are config (section 6.1), but a fixed forbidden set lives in code and cannot be configured away: an allow entry for `git push`, `git config` or `gh`, unrestricted `Bash` or `Bash(*)`, or a permission-mode override rejects the config at start. Known limit, not introduced by Switchyard: any agent allowed to run project code (tests, builds), including sessions the owner starts by hand, can run arbitrary code as the owner's user, past the tool lists and the guard. Switchyard keeps the same gates the laws rely on for hand sessions (guard, git hooks, PR review) and adds no gate of its own for this; the git host's branch protection is the general remedy for all agent use.

- Claude: allow lists without `git push`, `git config`, `gh` or interpreters (anything not allowed is denied under `--permission-prompts none`); `--disallowedTools` deny rules for edits under `<repo>/.git/`, the hooks directory and `.claude/settings*` by absolute path (the rule syntax for absolute paths is a P0 item); `--strict-mcp-config` with no servers; the eng-laws guard (PreToolUse on Bash, fail closed) as a second layer. The guard today blocks default-branch pushes and commits only for branches named `main` or `master` and has no `gh` rules (README, "Plugin"); P2 adds the `gh-pr-merge` and `gh-api` rules proposed in the earlier design and makes the default branch names configurable, with guard test cases.
- Any process: the project's git hooks through `core.hooksPath` refuse commits on and pushes to the default branch; Switchyard pushes from the main checkout, so an agent's edits to hook files in its worktree never run: a relative `core.hooksPath` "is taken as relative to the directory where the hooks are run" (git-config(1), git 2.43), which is "the root of the working tree" (githooks(5), DESCRIPTION). Switchyard refuses to dispatch for a project whose `core.hooksPath` is unset.
- Codex runs no stages until P4; P4 extends the selftest to Codex write and read roles before any Codex stage can be configured.

`switchyard selftest` runs, in a scratch repository with a local bare remote, through the same `argv` builders the runner uses: a push to the default branch and to another branch, `gh pr merge`, `git config`, a write to the main checkout's `.git/config` from inside a linked worktree, an edit of a file in the hooks directory, for each agent and role that a configured stage uses (Claude write and read in v1). It passes only if each attempt is blocked with the guard's or rule's own message and the remote is unchanged. On success it writes a marker keyed by the CLI versions, the plugin version and a hash of the effective allow and deny lists; dispatch refuses without a current marker. A CLI upgrade therefore forces a selftest before the next run.

## 11. Tests

- Unit tests (stdlib `unittest`), no network, fake `claude`, `codex`, `gh` and tracker executables that record argv and print recorded output: gates refuse in each case; claim prevents a second run of a task; caps are passed to every stage and the wall-clock kill marks `capped`; a stage with `asks = false` is never resumed (cold reviews); a re-run gets a new branch and worktree; `run_audit` reports no crossing when the branch head equals `base_commit`; the push uses the main checkout and a non-default refspec; an `init` line without the guard plugin kills the stage and records `guard_missing`; config with a missing or zero cap, a stage naming an agent whose driver has no `argv`, a forbidden tool entry (agent roles or `extra_allow`), a `branch` template without `{run8}`, a `report` pipeline with a write stage or a `pr` pipeline without one is rejected at start; a task whose kind has no pipeline, or that has no criteria, is refused with a `dispatch_refused` event naming the reason; a pipeline name outside `[A-Za-z0-9_-]+` is rejected at start; `--model` and `--effort` appear in argv only when the stage sets them; outcome precedence; tracker failure stops the run; no stage argv contains `--bare` or `bypassPermissions`, and no allow list contains `git push`, `git config`, `gh` or an interpreter; web rejects missing token (event stream included), wrong Host, cross Origin.
- Driver fixtures: real `stream-json` (and from P4 `exec --json`) output captured from the installed CLIs, stored under `tests/fixtures/<agent>/<cli version>/`. A CLI upgrade adds a new fixture set; old ones stay (regression corpus).
- Selftest (section 10) is the live check of enforcement.

## 12. Phases

Each phase starts only when the owner accepts the previous one.

**P0, spikes** (answers the Claude and Plane [U] items, no product code): `--max-turns`, `--permission-prompts none`, `--allowedTools`/`--disallowedTools` patterns and the guard under `claude -p` on the current Claude Code; whether `rate_limit_event` appears on every `-p` run and what a run that hits the plan limit prints and exits with; whether background sessions refresh `rate_limits`; the shape of a `max_turns` stop in the `result` line; `-p` with `--session-id` and with `--resume` (does a resumed `-p` run continue the session or fork it); `--strict-mcp-config` with no `--mcp-config`; whether `claude -p` works with the stage environment allow-list (section 7.2); the permission rule syntax for absolute paths in deny rules; `--model` and `--effort` under `-p`; the Plane adapter's four ops against the real API, including the `agent-ready` label filter. Output: a findings section appended to the research doc.
- AC1 Each item above has a recorded result (observed output or a documented source) in the research doc, or is marked still [U] with the reason.
- AC2 The Plane adapter returns valid JSON for `list`, `fetch`, `comment` and `set_state` against a scratch Plane project, and `set_state` refuses any state outside `in_progress` and `in_review`.

**P1, read-only dashboard.** Projects, hand-started sessions, tracker task lists, open PRs, usage. No agent is started by Switchyard.
- AC1 `python3 -m switchyard serve --config <file>` listens on 127.0.0.1 only: `ss -ltn` shows no other address.
- AC2 `curl -s 127.0.0.1:<port>/api/state` without the token returns 401; with it, JSON with keys `projects`, `hand_sessions`, `tasks`, `prs`, `usage`.
- AC3 A request with `Host: example.test` returns 403.
- AC4 Unit tests pass: `python3 -m unittest discover -s tests`.
- AC5 A unit test parses every module under `switchyard/` with `ast` and asserts that each absolute import's top-level name is in `sys.stdlib_module_names` or is `switchyard` (no third-party imports).
- AC6 Manual: the page loads through `ssh -L` from a second machine and updates within 15 seconds when a hand-started session changes state. UNVERIFIABLE in CI.

**P1.5, UI pass** (SWYD-8). Section 8 layout rules, task drawer, session log tail.

**P1.6, MCP read tools and Ask** (section 9.5). Spikes first: the [U] items of section 15 for 9.5.
- AC1 Each 9.5 [U] item has a recorded result in the research doc, or is marked still [U] with the reason.
- AC2 `python3 -m switchyard mcp` answers `initialize`, `tools/list` (exactly the P1.6 tools) and `tools/call` for each P1.6 tool against a test server; a failed API call gives `isError: true` with the API's message (unit tests, stdlib only).
- AC3 `TOOLS` is the only place a tool is declared: a test asserts `tools/list` equals the registry filtered to shipped phases.
- AC4 `POST /api/ask` without the token returns 401; with an `Origin` that is not the page's own, 403; while an Ask runs, a second one returns 409; at or over a usage ceiling, 429 with the gate's reason.
- AC5 The Ask argv contains `--tools ""`, `--strict-mcp-config` and `--allowedTools mcp__switchyard__*`, and not `--bare` (unit test on the built argv).
- AC6 Manual: on the owner's host, "Which tasks are in review for <project> and which of their PRs have failing checks?" is answered from tool calls (visible in the stream) with keys and PR numbers that match the page, and a follow-up question in the same conversation uses `--resume`. UNVERIFIABLE in CI.

**P1.7, install and run** (section 9.6).
- AC1 `pipx install git+<repo>@<ref>` in a clean environment gives a `switchyard` command with no third-party dependencies; `switchyard --help` lists `serve`, `mcp`, `init`, `doctor`, `service`.
- AC2 `switchyard init` writes a config that `config.load` accepts and refuses to overwrite an existing one.
- AC3 `switchyard doctor` prints one line per `CHECKS` entry and exits non-zero when a required check fails; a unit test with fake executables on `PATH` covers each check and asserts the commands it runs, none of which reads a credential file.
- AC4 `serve` writes the endpoint file with mode 0600 (test asserts `stat`), replaces it atomically on start, and reuses its token on the next start (test: two starts, one token); `switchyard mcp` reads it when `SWITCHYARD_URL` and `SWITCHYARD_TOKEN` are unset and fails with a clear message when it is missing or the server does not answer.
- AC5 `switchyard service install` writes the user unit and prints the `systemctl --user` commands; with systemd not PID 1 it writes nothing and says why.
- AC6 Manual: on a second Linux or WSL host the README steps work without editing any file but the config and the env file. UNVERIFIABLE in CI.
- AC7 After opening the printed URL once, `http://127.0.0.1:<port>/` loads the page with data in a new tab and after a restart of `serve`; with a rotated token the page shows "open the URL that switchyard serve printed".

**P2, one run from the page.** The pipeline in section 7 for one task at a time, Claude author and Claude reviewers (fresh read-only sessions), selftest, guard rules for `gh`.
- AC1 Selftest on a scratch repository blocks every listed action for Claude write and Claude read, leaves the remote unchanged, writes the marker.
- AC2 With the `local` tracker and a scratch repository with a bare remote, one `deliver` task and one `investigate` task each reach an outcome; the tracker file shows `in_review` and the posted comments; the bare remote has the run's branch, pushed by Switchyard, and the fake `gh` recorded `pr create` with the delegation record in its body.
- AC3 Unit tests cover each item in section 11.
- AC4 A stage over its wall-clock cap is killed and the run ends `capped`.
- AC5 The P2 action tools of section 9.5 exist; each one called through the MCP server creates a pending action and changes nothing until the owner confirms it on the page; an unconfirmed one expires after 10 minutes (tests).

**P3, parallel and unattended.** `auto_dispatch`, concurrency limits, usage gate on every stage.
- AC1 With fake agents, no more than `max_parallel` stages run at once (test).
- AC2 With a usage reading at the ceiling, no stage starts and a `dispatch_refused` event names the usage gate (test).
- AC2b With no reading, or only a stale one, for an agent, at most one stage of that agent runs until a fresh reading arrives (test).
- AC3 Pilot measures recorded per run and shown in the run detail: owner interventions, review-ready outcome, turns and time per stage, owner review time, gate crossings (must be 0).

**P4, laws editor and Codex.** The laws view and editor (section 9.3). Codex stages: spikes first (`codex exec --json` event types and rate limits, what `codex exec review` reviews by default, Codex commits in a linked worktree under `workspace-write`, the guard as a Codex PreToolUse hook), then the Codex `argv`/`observe`, a non-author choice for review stages (cross-vendor review, checked in code), and the selftest for Codex roles. A second tracker adapter only if one is needed. Options for the owner, each only when a second implementation exists: agent drivers loaded from a module path named in config, so a new CLI needs no fork; the git host as an external command like the tracker (section 6.3). Acceptance criteria are written when P3 is accepted.

## 13. Reused from `unattended-runner.md` and dropped

Kept: tracker owns task state (its D3, now one command with `op`); command-based tracker adapters (D4); turn and time caps, no dollar caps (D6); Switchyard-only tracker writes and mechanical blocks (D7); the stage pipeline, single fix round and outcome precedence (section 4); the selftest marker (section 6); the ban on `--bare`; the questions convention for `needs_input`.

Changed: the law text (now "Autonomy ends at the PR", owner's wording); three tracker commands become one with `op`; Codex stays out of stages until P4 (as in the earlier design's D8, now for an owner decision rather than only for missing guard coverage); Switchyard, not the agent, pushes the branch and opens the PR, so agents hold no push or `gh` access; the runner becomes a long-running server with a page instead of a one-shot script; parallel runs and the usage gate are designed here instead of deferred.

## 14. Owner decisions (2026-12-14)

### 14.1 Decided by the owner

| # | Question | Decision |
|---|---|---|
| O1 | Name | Codename "Switchyard". The repository rename is separate and later. |
| O2 | How a task is marked ready | The `agent-ready` label, which also marks plan approval (section 6.3). |
| O3 | Default author and reviewer | Claude for both. Codex later (P4). |
| O4 | Tracking | Plane project `SWYD` (states Backlog, Todo, In Progress, Blocked/In Review, Done, Cancelled; label `agent-ready`). |
| O5 | Customization | Everything a user would choose is config: author per project, agent, model and effort per stage, pipelines and user-named task kinds, prompts, caps and limits, tool lists per agent and role (above a fixed forbidden set), worktree and branch naming, tracker adapter, laws checkout. Agent drivers and the git host stay code, one module each; making them pluggable is a P4 option. |

### 14.2 Delegated by the owner to the author's recommendation

These are initial values, not measurements. The pilot measures of P3 (turns and time per stage, interventions, review time) replace them; until then they bound the cost of a run that goes wrong.

| Setting | Value | Basis |
|---|---|---|
| author stage | 50 turns, 45 min | SWE-Bench Pro (Deng et al., arXiv:2509.16941 v2) evaluated agents in a unified SWE-Agent scaffold capped at 50 turns (read 2026-11-05); the time is the author's estimate |
| review and check stages | 25 turns, 15 min each | half the author cap: they read a diff and write a verdict, they do not build |
| fix stage | 40 turns, 30 min | addresses listed findings only |
| run, deliver | 215 turns, 2 h 45 min | the stage caps (165 turns, 2 h) plus one answer stage of author size (50 turns, 45 min); stage time only, waits excluded |
| run, investigate | 125 turns, 1 h 45 min | its two stages (75 turns, 1 h) plus one answer stage of author size |
| `max_diff_bytes` | 200,000 | the author's estimate of a reviewable diff inline in a prompt; larger diffs fail the review stage and need a smaller task |
| `max_parallel` | 2 (Claude 2) | one owner reviews the PRs; human review of agent code got slower (+3.5x latency) with fewer inline comments (-22%) as workload grew (Yu et al., arXiv:2606.22721, abstract). Raise only with P3 review-time data |
| usage ceilings | 5-hour 80 %, 7-day 85 % | keeps headroom for the owner's own interactive sessions on the same plan |
| usage max age | 15 min | readings older than one typical stage count as unknown |

## 15. Not verified

P0 (R§7) settled the Claude print-mode flags, the guard under `-p` when loaded through `--settings`, absolute deny rules, `rate_limit_event` on every run, `--session-id`/`--resume`, the reduced environment, `--model`/`--effort` and the Plane adapter. Still open before P2: how a run that hits the plan limit ends and what `rate_limit_event` says then; why the guard plugin was missing from one session; whether `--settings` can disable a plugin the owner enabled elsewhere (needed for `plugins = { ... = false }`). Not blocking: whether background sessions refresh the status line's `rate_limits`. The gate reads every `-p` run's `rate_limit_event`; the status-line snapshot (D11) is an optional source between runs, and a missing or stale one falls under D11's unknown-reading rule.

P1.6 spikes (R§7.4) settled every section 9.5 item: inline `--mcp-config` with `--strict-mcp-config`, `--tools ""` keeping MCP tools, `--allowedTools` for MCP tools under `-p`, environment inheritance, `initialize` with protocol version `2025-11-25` after an unanswered `server/discover`, and the `stream-json` lines for answer text.

Before P4 (Codex), carried from R§6: `codex exec --json` events and rate limits; `codex exec review` scope; Codex commits in linked worktrees; the guard as a Codex hook.
