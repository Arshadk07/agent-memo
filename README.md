# agent-recall

Local, self-hosted memory for AI coding agents. Works with **Codex** and **Claude Code**.

Every session ends with decisions, gotchas and "where I left off" notes that the next
session has forgotten. `agent-recall` captures them automatically through the agents'
own hooks, stores them in a single SQLite file on your machine, and feeds the relevant
ones back when a new session starts in the same project.

- **No service, no API key, no dependencies.** Python standard library + SQLite FTS5.
  Extraction runs through the agent CLI you already pay for (`codex exec` or `claude -p`).
- **Cheap by design.** Captures are incremental (only new transcript bytes), throttled,
  and run in the background, so hooks return in milliseconds.
- **Inspectable.** Every note has an id you can `show`, `search` or `delete`, and a
  `usage` report shows which notes are ever retrieved.

```
 agent session ──hooks──▶ recall hook Stop / PreCompact / SessionEnd
                              │  (throttled, background)
                              ▼
                 condense new transcript lines ──▶ codex exec / claude -p ──▶ 0-8 notes
                                                                              │
 new session  ◀──SessionStart: recent notes for this project──  SQLite + FTS5 ◀┘
```

## Install

```bash
uv tool install git+https://github.com/Arshadk07/agent-recall
# or: pipx install git+https://github.com/Arshadk07/agent-recall
```

Requires Python 3.9+ with SQLite FTS5 (standard on macOS and most Linux builds).

## Connect your agent

`recall setup <agent>` prints the exact hook configuration. It never edits your config.

**Codex** (hooks are on by default in current Codex CLI):

```bash
recall setup codex   # paste the output into ~/.codex/config.toml
```

**Claude Code:**

```bash
recall setup claude  # merge the output into ~/.claude/settings.json
```

Optionally copy the skills in `integrations/<agent>/skills/` into your agent's skills
folder, so the agent can search memory (`recall`) and save notes (`remember`) on request.

To capture sessions you already have:

```bash
recall backfill            # dry run: lists uncaptured sessions from the last 14 days
recall backfill --run      # captures them one at a time
```

## Use

```bash
recall search flaky test retry      # words are ANDed, falls back to OR if nothing matches
recall recent --here --since 7d     # latest notes for the current project
recall add "Staging DB is read-only" "Writes go through the admin API." --type fact
recall show 42
recall delete 42
recall stats       # counts by type, agent and project
recall usage       # which notes are ever retrieved
```

Notes are typed so they stay useful: `decision`, `preference`, `gotcha`, `fact`,
`progress`, `todo`.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `RECALL_HOME` | `~/.agent-recall` | Database, logs, prompt override |
| `RECALL_EXTRACTOR` | `auto` | `codex` or `claude` to force one extractor for every session |
| `RECALL_CODEX_MODEL` | Codex default | Model for `codex exec` extraction (runs with low reasoning effort) |
| `RECALL_CLAUDE_MODEL` | `haiku` | Model for `claude -p` extraction |
| `RECALL_CODEX_BIN`, `RECALL_CLAUDE_BIN` | found on `PATH` | Path to the agent CLI |
| `CODEX_HOME` | `~/.codex` | Where Codex stores sessions (used by `backfill`) |

To change what gets remembered, copy `src/agent_recall/prompts/extract.md` to
`$RECALL_HOME/extract.md` and edit the rules, for example "never record customer data"
or "always tag the ticket id".

## Privacy

Everything stays in `$RECALL_HOME`. The only network call is the extraction request your
agent CLI makes to its own provider, with a condensed transcript (tool output is cut to
a few hundred characters per call). The extraction prompt tells the model never to
store secrets, but review `recall recent` if your sessions handle sensitive data.

## How it works

- **Incremental capture.** A byte offset per session means each capture reads only
  complete lines written since the last one; a half-written last line waits for the
  next capture.
- **Throttling.** `Stop` captures only after the transcript grew by 20 KB and 8 minutes
  passed; `PreCompact` and `SessionEnd` capture whatever is left. A per-session lock
  prevents overlapping captures.
- **Two transcript formats.** Codex rollout files (`response_item` messages, function
  and custom tool calls) and Claude Code transcripts are condensed into the same
  `USER / ASSISTANT / TOOL / RESULT` lines, so one prompt serves both.
- **No recursion.** The extractor runs with hooks disabled and `RECALL_NESTED=1`, so
  capturing a session never triggers another capture.
- **Retrieval logging.** Every search and injection is logged, so `recall usage` can
  show which notes earn their place and which are never read.

## Development

```bash
uv venv && uv pip install -e ".[dev]"
.venv/bin/python -m pytest
```

Tests use synthetic transcripts and fake agent CLIs; they make no network calls.

## License

MIT
