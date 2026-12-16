# The plugin: guard, verifier, block log

Details moved from the README.


This repo is also a Claude Code plugin and a single-plugin marketplace (`.claude-plugin/`). It enforces mechanically what the laws state in prose.

| Component | Path | What it does |
|---|---|---|
| Bash guard hook | `hooks/guard-bash.sh` (wrapper) and `hooks/guard.py`, registered in `hooks/hooks.json` | Blocks `git revert`; `--no-verify` (including `commit -n`, `am -n`, abbreviations, `-c core.hooksPath`, and `git config core.hooksPath`); any push whose destination is a protected branch (`main`, `master`, and each `git config --get-all eng-laws.protectedBranch` value; changing that key is blocked too); `gh pr merge` and `gh api`; and `git commit` while the branch is `main`/`master` |
| Verifier agent | `agents/verifier.md` | Read-only (`Read, Grep, Glob`) evaluator that checks acceptance criteria against the changed files with `file:line` evidence |
| Block log and report | `hooks/blocklog.py`, `hooks/rules.py`, `hooks/report.py` | Records each block (rule id, git subcommand, time, redacted command) so false positives can be counted per rule; see "Block log" below |
| Guard tests | `tests/test_guard.py` | Regression corpus of block and allow cases. Run `python3 -m unittest discover -s tests` |

**Guard requirements and limits.**
- Requires `python3` (standard library only). It fails closed: a missing `python3`, an unreadable payload, or an unparseable git command blocks the call with a message instead of silently allowing it.
- It tokenizes the command and judges only what sits at command position, so quoted text, `echo` arguments, comments and heredoc bodies never trigger it. It looks inside `if`/`for`/`while`/`case` bodies, `{ }` groups, functions, `$(...)`, backticks, `bash -c`, `eval`, `find -exec`, and wrappers such as `sudo`, `env`, `timeout`, `xargs`.
- It tracks the working directory through `cd`, `pushd`/`popd`, `( )` subshell scope, `git -C`, `env -C`, and a fixed set of expansions: `$PWD`, `$HOME`, `$(pwd)`, `$(git rev-parse --show-toplevel)`, quoted or not. A command substitution never splits the command it sits in.
- It tracks a branch moved by a `git switch`/`checkout` earlier in the same command, for the directory where the switch ran (path checkouts, `--detach` and `checkout -` are handled), and a worktree created by `git worktree add` earlier in the same command. `git push origin "$(git branch --show-current)"` resolves to the current branch.
- It follows simple shell variables assigned at the top level of the same command (`BRANCH=feat/x; git push origin "$BRANCH"`, also `export`/`declare`/`readonly`/`local`) in push destinations and in `cd`, `pushd`, `git -C`, `env -C` and `git worktree add` targets, a `${VAR:-main}` default in a push destination (in a `cd` or `-C` target a `${VAR:-x}` fails closed), `cd -`, and a `mkdir x && cd x` target under an existing repository. `$PWD`, `$(pwd)` and the toplevel inside a value mean the directory at the moment of assignment, not the directory current when the variable is used. `unset NAME`, a `for NAME in` loop, `select NAME in` and `read NAME` forget an earlier assignment (the variable then counts as unassigned). A `for` loop over a literal path is therefore blocked for `git commit` (fails closed), and a push to a loop variable is allowed because an unassigned variable is out of scope. A value longer than 4,096 characters is dropped, so a self-doubling chain such as `A=$A$A` cannot exhaust memory; the variable then fails closed.
- Not followed: an assignment inside an `if`/`for`/`{ }`/function body, which means the guard silently keeps using the earlier top-level value (or none), `+=`, an empty value (`D=` is not treated as `cd` to home), the `env --chdir=` spelling, a literal loop list (`for b in main master`), a value holding `refs/heads/...` or `HEAD:...`, and `$(...)` values other than the current-branch queries. A checkout that creates a local branch from `origin/<name>` (DWIM or `--track`) counts as a switch.
- When the directory or branch cannot be determined, `git commit` and a push without a refspec are blocked with a message asking for a literal branch name and an absolute path. Known friction: a bare command substitution as a push destination (`git push origin $(some-command)`), any `$VAR` with no assignment in the same command, or any other `$(...)`, in a `cd`/`-C` target, and `git init x && cd x && git commit` outside a repository (the new repository does not exist yet when the guard runs). Inside a repository, `git init x`/`git clone … x` followed by `cd x && git commit` is judged against the parent repository's branch, not the new one. A variable with no assignment in the same command (loop variable, value from the environment) is not judged: it is variable indirection, out of scope below.
- The protected-branch list (`eng-laws.protectedBranch`) is read from the git config of the repository the command runs in, so a fresh clone or a repository without the key protects only `main` and `master`; a push from outside any repository is judged only against those two. The guard refuses `git config` calls that name the key or the `eng-laws` section, and `--remove-section`, `--rename-section` and `--edit`; it cannot stop an edit of `.git/config` by another tool (`sed -i`, a redirect), which Switchyard covers with its deny rules on `<repo>/.git/`. Branch protection on the git host is the backstop for all of it. `gh pr merge`, `gh api`, `gh alias`, `gh extension`, `gh auth token`, `gh auth git-credential` and `gh auth status --show-token` are blocked; `git credential fill` and a token used with `curl` are not (out of scope below). Rare false positives: `gh help api`, `gh pr merge --help` and a `gh` command whose arguments happen to read `pr merge`.
- It is a guard against mistakes, not a sandbox. Out of scope: other variable indirection (`g=git; $g revert`), aliases, scripts, `ssh`/`watch`/`parallel`/`env -S` wrappers, `GIT_*` environment overrides, and deliberate obfuscation. Edits made through tools other than Bash are not covered.
- It blocks `--no-verify` unconditionally, which is stricter than the law's "unless the user explicitly requests it". If the user requests it, the user runs the command themselves (the `!` prefix) or disables the plugin for that session.

A plugin-root `CLAUDE.md` is not loaded as context, so the laws still reach a project through the `@import` above; the plugin adds enforcement only.

Install: `claude plugin marketplace add andkii/eng-laws#<tag>` then `claude plugin install eng-laws@eng-laws`.

## Block log

Every block appends one JSON line to `${CLAUDE_PLUGIN_DATA}/blocks.jsonl`. Claude Code exports `CLAUDE_PLUGIN_DATA` to hook processes (hooks reference, "Command hook fields"); it resolves to `~/.claude/plugins/data/<id>/` (for this plugin, `~/.claude/plugins/data/eng-laws-eng-laws/`), is kept across plugin updates, and is deleted when the plugin is uninstalled from its last location. It is outside every repository. If the variable is unset or the write fails, logging is skipped silently and the block still happens.

Each entry holds: `id` (8 hex chars, used to mark it), `ts` (UTC), `rule` (an id from `hooks/rules.py`), `sub` (git subcommand, `null` when unknown), `cwd` (basename only), and `cmd`. `cmd` is only the blocked git invocation's own words (at most 16), never the rest of the command line, so a secret in a chained `curl`, `docker login` or `export` cannot reach the log. For a command that would not parse (`unparseable-git`) it is the first 4 words from the first `git`; for an unreadable payload it is `null`. Each word is redacted on its own: a word containing whitespace (a commit message, a header value) becomes `<text>`, URL userinfo, values of `name=value` words whose name contains `pass`, `token`, `secret`, `key`, `auth` or `credential`, well-known token prefixes, and any 32+ character token-like string become `<redacted>`, `$HOME` becomes `~`, and the whole is capped at 200 characters. This is best effort: a secret passed as a bare git argument (`git commit -m hunter2`), or in an option whose name carries no secret word (`--push-option=secret=abc`), survives, and other absolute paths (for example `-C /path`) are kept, so treat the file as sensitive (it is created mode 0600). Long hex strings such as commit SHAs are redacted too. There is no rotation; delete the file to reset it.

Read it (the path defaults to the data directory when `CLAUDE_PLUGIN_DATA` is set; otherwise pass `--file`):

```sh
python3 hooks/report.py --file ~/.claude/plugins/data/eng-laws-eng-laws/blocks.jsonl summary
python3 hooks/report.py --file ... list --unreviewed
python3 hooks/report.py --file ... mark <id> --note "dry run, not a real revert"          # false positive (default)
python3 hooks/report.py --file ... mark <id> --verdict true-block
```

`summary` prints blocks, false positives (`fp`), confirmed true blocks (`true`) and unreviewed (`open`) per rule and per day. Marks are appended to the same file and the last mark for an id wins.

## Versioning

`version` in `.claude-plugin/plugin.json` is the pin: installed repos stay on it until it changes. Every change that alters hook or agent behavior bumps `version` and gets a `CHANGELOG.md` entry. Add the marketplace at a tag (`#v0.1.0`) so adopters move only when they choose to.
