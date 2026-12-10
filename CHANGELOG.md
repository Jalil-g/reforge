# Changelog

## 0.1.0 (unreleased)

Works with Claude Code 2.1.x and Codex CLI 0.58 to 0.173 logs as of December 2026.

### Discovery
- Reads zstd-compressed Codex rollouts (`rollout-*.jsonl.zst`) through
  `compression.zstd` (Python 3.14+), the optional `zstandard` extra
  (`pip install 'reforge[zstd]'`) or the `zstd` binary; lists them with a
  marker and a hint when none is available.
- Also scans `~/.codex/archived_sessions/` with the default Codex root.
- An unreadable or undecodable session file is reported on stderr instead of
  aborting `reforge list`.
- Codex thread titles come from `~/.codex/session_index.jsonl`.

### Parsing
- Claude Code: only prompts you typed are kept. Task notifications, peer-agent
  messages, interruption markers, compaction summaries, `!` shell commands,
  command expansions and side-session events are dropped; `<system-reminder>`
  blocks are stripped; pasted text is unwrapped.
- Claude Code: titles from `custom-title` (then `ai-title`); tool results carry
  the tool name and input; the session id is the file name; project names map
  worktrees back to the repository and a home-directory cwd to `home`.
- Codex: current tool-failure formats (`Script failed`, `Exit code: N`,
  `metadata.exit_code`) and failed `item_completed` command and MCP items are
  detected; app-injected user turns (`<external_codex_apps_*>`,
  `<realtime_delegation>`, `<recommended_plugins>`, AGENTS.md instructions)
  are dropped; answers to an agent's question are kept; subagent threads are
  flagged and hidden from `list` unless `--include-subagents`.

### Output
- `spec.md` keeps every prompt in full (line breaks, code blocks) in fenced
  blocks; prompts over 8000 characters are cut with an explicit marker
  (`--max-prompt-chars`, 0 = no limit). "Goal" is now "First request".
- `lessons.md` names the tool and what it ran, skips declined calls and harness
  precondition errors, and collapses repeated failures.
- Bundle directory names no longer collide for Codex sessions started close
  together.

### Redaction
- Masks `sk-proj-` / `sk-svcacct-` / `sk-admin-` keys, the OS username
  (including the `-Users-<name>-` project-slug form), Windows home paths, PEM
  private keys, URL credentials, Slack webhooks, Basic auth and quoted values
  with spaces. `--redact-term` masks extra names.
- No longer masks `author:`, `max_tokens=` and similar, or `git@host:` remotes.
- Redaction is described as best-effort: read a bundle before sharing it.

### Enrichment
- Default model `claude-opus-5-5`, defined once; override with `--model` or
  `REFORGE_MODEL`. Requests use adaptive thinking and `effort: high`.
- Refusals and empty output are errors; a `max_tokens` stop writes the file
  with a truncation notice. Any enrichment failure exits 3 and keeps the base
  bundle. The CLI states model, destination and size before sending.
- `enrich` extra requires `anthropic>=0.78`.

### CLI
- `distill <id>` matches id prefixes only and lists candidates (exit 2) when a
  prefix is ambiguous; `--stdout` prints the bundle without writing files;
  an unwritable output directory is a one-line error (exit 1).
- `list`: `--project`, `--json`, `--limit` must be 1 or more, the ID column
  widens until prefixes are unique, and "No sessions found" names the
  directories searched.

### Project
- MIT `LICENSE` file, GitHub Actions CI on Python 3.9 to 3.14, this changelog,
  SPDX license metadata, single-sourced version, tests left out of the sdist.

## 0.0.1 (2026-06-22)

Initial build: `reforge list` and `reforge distill` for Claude Code and Codex
session logs, rule-based `spec.md` and `lessons.md`, redaction, and optional
`--enrich` via the Claude API.
