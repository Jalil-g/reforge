# reforge

[![CI](https://github.com/Jalil-g/reforge/actions/workflows/ci.yml/badge.svg)](https://github.com/Jalil-g/reforge/actions/workflows/ci.yml)

**Turn your past Claude Code / Codex coding sessions into model-agnostic build specs — so when a better model ships, you can rebuild the app *better*, not from memory.**

---

## The problem

Every coding session with Claude Code or Codex contains hard-won knowledge: the
intent behind each prompt, the bugs you hit, *why* they happened, and how they
got fixed. Today that knowledge evaporates when the session ends. When a better
model comes out, you can't cheaply capitalize on it — you'd have to rebuild from
memory.

These tools already write everything to disk. reforge mines those logs and turns
each session into something a *future* model can consume to do better than the
last one did.

## The idea: a distilled spec, not a replay

The naive approach — "save my prompts and re-feed them to a new model" — doesn't
work. A coding session is a conversation: your 5th prompt ("now fix the bug you
just introduced") only makes sense given what the model *did* in between. Replay
the prompts alone and nothing reconstructs that state.

So reforge doesn't replay prompts. It distills each session into a clean,
**model-agnostic brief**:

```
spec.md      what you asked for — every request you typed, in order, in full
lessons.md   what went wrong last time — which tool failed, on what, and what came next
```

Then the replay is simply: open a fresh session with the newest model, hand it
the spec, and say *"build this — and here's what tripped up the last model."*
The new model plans its **own** build from a good brief, using the lessons only
as guardrails. No fragile state to reconstruct; just a great briefing and a list
of landmines.

```
       past session logs                    distilled bundle              new model
  ┌───────────────────────────┐        ┌───────────────────────┐    ┌──────────────┐
  │ Claude Code  *.jsonl       │        │  spec.md  (the brief) │    │ plans + builds│
  │ Codex  rollout-*.jsonl     │  ───▶  │  lessons.md (pitfalls)│ ─▶ │ its own way,  │
  │        rollout-*.jsonl.zst │        │  (redacted)           │    │ avoids old    │
  └───────────────────────────┘        └───────────────────────┘    │ mistakes      │
        discover → parse → redact → distill                          └──────────────┘
```

## Requirements and install

- Python 3.9 or newer. The core has no dependencies.
- To read older Codex sessions, which Codex stores zstd-compressed
  (`*.jsonl.zst`): Python 3.14+, or the `zstd` command
  (`brew install zstd`, `apt install zstd`), or `pip install 'reforge[zstd]'`.
  Without one of them those sessions are listed as unreadable.
- `--enrich` only: the `anthropic` SDK (`pip install 'reforge[enrich]'`) and
  credentials (`ant auth login`, or set `ANTHROPIC_API_KEY`).

```bash
# as a command, straight from GitHub
pipx install git+https://github.com/Jalil-g/reforge

# or from a clone
git clone https://github.com/Jalil-g/reforge && cd reforge
python3 -m venv .venv && . .venv/bin/activate
pip install --upgrade pip   # macOS's bundled pip 21 cannot do editable installs of this project
pip install -e .            # add [zstd] and/or [enrich] as needed
python3 -m reforge list     # also works without installing, from the clone
```

reforge is not on PyPI; the name `reforge` there belongs to an unrelated project.

## Usage

```bash
reforge list                             # every session reforge can see, newest first
reforge list --source codex --limit 20
reforge list --project todo              # project name contains "todo"
reforge list --json                      # machine-readable

reforge distill <id> -o out/             # writes out/<project>-<id>/{spec.md,lessons.md}
reforge distill <id> --stdout            # print the bundle, write nothing
reforge distill <id> --redact-term "Acme Corp" --redact-term my-gh-handle
reforge distill <id> --max-prompt-chars 0   # never cut long prompts (default cap: 8000)
```

`<id>` is a session id or any unique prefix of one, as shown in the `ID` column.
If a prefix matches several sessions, reforge lists them and exits with code 2.

Sample `reforge list` (from the synthetic test fixtures):

```
SOURCE       DATE        PROJECT  PROMPTS  ID        TITLE
-----------  ----------  -------  -------  --------  -----------
codex        2026-12-01  scraper  2        01a2c3d4  CSV scraper
claude-code  2026-12-01  proj     4        5c1e2a90  Todo CLI

2 session(s).
```

A `spec.md` (shortened):

````markdown
# Build spec: Todo CLI

> Reconstructed by reforge from a `claude-code` session (2026-12-01).
> The original build used claude-opus-5-5. Hand this brief to the newest model
> and let it plan its own implementation — `lessons.md` lists what to avoid.

## First request

Build a CLI todo app

## Requests, in order (4)

### 1.

```text
Build a CLI todo app
```

### 2.

```text
Add due dates
```
...

## Provenance

- Source: `claude-code` · session `5c1e2a90-7d4b-4f0e-9a51-3b8f6d2c1e07`
- Project: `proj`
- Branch: `main`
- Dates: 2026-12-01 · 4 prompt(s)
- Original model(s): claude-opus-5-5
````

And its `lessons.md`:

```markdown
# Lessons from the previous build

Guardrails mined from the previous session's failures. **Do not repeat these.**
They are not build steps — just mistakes to avoid.

## Errors encountered (1)

1. **`Bash` failed**: `pytest -q` — Exit code 1 E ModuleNotFoundError: No module named 'todo'
   - user then asked: Add due dates

_1 failed tool call(s) not listed: declined by the user, denied by a permission check, or refused by the harness before running._
```

### Optional: Claude-polished spec

```bash
pip install -e '.[enrich]'
reforge distill <id> --enrich            # also writes spec.enriched.md
```

This is the only command that sends anything off your machine: it sends the
bundle, after best-effort redaction, to the Anthropic API and says so (model,
size) before sending. The default model is `claude-opus-5-5`; change it with
`--model` or the `REFORGE_MODEL` environment variable. If enrichment fails or
the model declines, the base bundle is kept and reforge exits with code 3.

Exit codes: 0 ok, 1 error (bad arguments, unwritable output), 2 no single
session matches the id, 3 bundle written but `--enrich` failed.

## What it reads (already on your disk — no capture setup)

| Source | Location | What reforge uses |
| --- | --- | --- |
| **Claude Code** | `~/.claude/projects/<slug>/<session-id>.jsonl` | `user` records (your prompts and tool results), `assistant` records (tool calls, model name), `custom-title` / `ai-title`, `cwd`, `gitBranch` |
| **Codex** | `~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl[.zst]` and `~/.codex/archived_sessions/` | `response_item` messages and tool calls/outputs, `event_msg` `item_completed` (command and MCP failures), `session_meta` (cwd, subagent flag), `turn_context` (model) |
| **Codex** | `~/.codex/session_index.jsonl` | thread titles |

Claude Code subagent transcripts (`<session>/subagents/agent-*.jsonl`) are not
sessions and are skipped. Codex threads spawned by another agent are hidden
from `list` unless you pass `--include-subagents`.

No hooks, no wrappers, no daemon: reforge reads what is already there.

### How it decides what a prompt is

Most "user" records in these logs were not typed by you. reforge keeps a record
as a prompt only if:

- it is not marked as meta, a compaction summary or a sidechain, and, when it
  has an `origin`, the origin is `human` (task notifications and messages from
  other agents are dropped);
- after removing `<system-reminder>` blocks something is left, and it does not
  start with a harness wrapper (`[Request interrupted by user`,
  `<task-notification>`, `<bash-input>`, `<command-name>`, ...);
- for Codex, it is not injected context (`<environment_context>`, AGENTS.md
  instructions, `<external_codex_apps_*>`, `<realtime_delegation>`, ...).

Pasted text is kept (the `<pasted_content>` wrapper is removed), and Codex
answers you gave to an agent's question count as prompts.

### Supported versions

Tested against Claude Code 2.1.x logs and Codex CLI 0.58 to 0.173 logs as of
December 2026. Both formats change without notice; if `list` suddenly shows odd
prompt counts, a format probably moved.

## Privacy: redaction is best-effort

Session logs contain absolute paths and sometimes secrets. Every string reforge
writes goes through redaction first, which masks:

- API keys with known prefixes (Anthropic, OpenAI including `sk-proj-`, GitHub,
  AWS, Google, Slack, JWTs), PEM private keys, Slack webhook URLs;
- `KEY=value`, `KEY: value` and `"key": "value"` where the key ends in a
  sensitive word (`TOKEN`, `SECRET`, `PASSWORD`, `API_KEY`, `AUTH`, ...);
- `Bearer` / `Basic` credentials and `user:password@` in URLs;
- email addresses;
- your home directory (`/Users/<you>`, `/home/<you>`, `C:\Users\<you>`, and the
  `-Users-<you>-` form in Claude project paths) and your OS username anywhere;
- anything you add with `--redact-term`.

It is pattern matching, not a guarantee: it does not try to spot unlabelled
random-looking strings, and it does not hide names, handles or client details
it has no pattern for. **Read a bundle before you share it or `--enrich` it.**
reforge runs fully locally; `--enrich` is the only thing that sends data
anywhere, and it is off by default.

## Limitations

- Rule-based: `spec.md` is what you typed, in order, not a summary. The first
  request is only the first thing you typed. Use `--enrich` (or your own model)
  for a polished PRD.
- One session at a time; projects that span many sessions get one bundle each.
- Lessons are tool failures plus the next message; they are only as good as the
  failure signals in the log.
- Prompts longer than 8000 characters are cut (with a marker) unless you pass
  `--max-prompt-chars 0`.
- Redaction is best-effort (see above).

## Development

The core is stdlib-only and the tests run offline against small, hand-written
synthetic log fixtures in `tests/fixtures/` (never real prompts or secrets).
The spec is generated by rules, not an LLM, so output is reproducible;
enrichment is tested against a stub client.

```bash
python3 -m unittest discover -s tests -v
```

CI runs the suite on Python 3.9 to 3.14. See [CHANGELOG.md](CHANGELOG.md).

## Roadmap

- Cross-session knowledge: merge specs and lessons across the sessions of one
  project.
- Diff old build vs. reforged build to make "rebuilt better" measurable.
- Live capture for tools that log poorly.

## License

MIT, see [LICENSE](LICENSE).
