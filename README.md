# <img src="docs/assets/logo.png" alt="" height="80" align="absbottom"> eng-laws

Rules for doing engineering work with AI coding agents such as Claude Code and Codex, and a Claude Code plugin that enforces some of them.

The rules are in [`ENGINEERING_LAWS.md`](ENGINEERING_LAWS.md). They cover how work is tracked and reviewed, working in git worktrees, testing, keeping changes small, and delegating to other agents. They are not tied to any language or project.

## Use the rules in a project

Clone this repository at a release tag, then import the rules at the top of the project's `CLAUDE.md`:

```bash
git clone --branch v0.1.5 https://github.com/andkii/eng-laws ~/.claude/eng-laws
```

```markdown
@~/.claude/eng-laws/ENGINEERING_LAWS.md

# Project-specific rules below
```

Put project-specific details (test commands, architecture, conventions) under the import. To update the rules, check out a newer tag.

## Install the plugin

```bash
claude plugin marketplace add andkii/eng-laws#v0.1.5
claude plugin install eng-laws@eng-laws
```

The plugin:

- blocks `git revert`, `--no-verify`, and commits or pushes to `main` or `master`;
- adds a read-only `verifier` agent that checks work against acceptance criteria.
- when Codex is installed, sends subagent work to Codex unless the brief gives a reason to use Claude.

Details, limits and the block log are in [`docs/plugin.md`](docs/plugin.md). To give Codex the same rules, see [`docs/codex.md`](docs/codex.md).

Changes are listed in [`CHANGELOG.md`](CHANGELOG.md).

## Related

[Switchyard](https://github.com/andkii/switchyard) is a dashboard for coding agents. The agents it runs follow these rules.
