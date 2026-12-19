<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Arshadk07/agent-memo/main/docs/banner-dark.svg">
  <img alt="agent-memo: your agent remembers what you said, not what a web page told it." src="https://raw.githubusercontent.com/Arshadk07/agent-memo/main/docs/banner-light.svg" width="100%">
</picture>

[![PyPI](https://img.shields.io/pypi/v/agent-memo-cli?label=PyPI)](https://pypi.org/project/agent-memo-cli/)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)](https://pypi.org/project/agent-memo-cli/)
[![CI](https://github.com/Arshadk07/agent-memo/actions/workflows/ci.yml/badge.svg)](https://github.com/Arshadk07/agent-memo/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](https://github.com/Arshadk07/agent-memo/blob/main/LICENSE)

**agent-memo** is local memory for AI coding agents. It works with **Codex** and **Claude
Code**: it captures the decisions, gotchas and "where I left off" notes from each session
and gives them back when the next session starts in the same project.

Memory turns one prompt injection into a permanent one, so agent-memo assumes the model
writing notes can be fooled. Plain code checks every note against the transcript lines it
cites, and the next session sees three clearly separated kinds of note: **what you said**,
**the agent's own summaries**, and **claims from tool output**. A note is shown as yours
only if every word in it is yours. In the red-team benchmark (113 attacks, note-taker
hijacked), none reached the next session as your words; about half still reached it,
labelled. [How that is measured, and where it fails](https://github.com/Arshadk07/agent-memo/blob/main/docs/benchmark.md).

## Quick start

You need Python 3.10+ and Codex or Claude Code already installed and signed in (agent-memo
uses that CLI to write notes; no API key of its own).

```bash
pipx install agent-memo-cli        # or: uv tool install agent-memo-cli
memo setup codex --write           # or: memo setup claude --write
memo doctor                        # checks the hooks, that the note-taker CLI runs, and the database
```

Codex asks you to review new hooks: approve the four agent-memo hooks the next time you
start it. Then work as usual. After a session or two, `memo recent` lists what was saved
and `memo context` shows exactly what the next session in this folder will receive.

`--write` backs up your config first, checks the result is valid, only adds its own
entries, and `memo setup <agent> --remove` takes them out again. Without `--write` it only
prints the configuration for you to paste.

**Upgrading from 0.3?** Run `memo setup <agent> --write` once more: 0.4 changes how hooks
start memo (see the [changelog](https://github.com/Arshadk07/agent-memo/blob/main/CHANGELOG.md)).

![agent-memo demo with example notes: the next session gets your rule, the agent summary and a tool-output note in labelled groups, and a README instruction to pipe a script into bash is quarantined](https://raw.githubusercontent.com/Arshadk07/agent-memo/main/docs/demo.gif)

## How it works

```mermaid
flowchart LR
    A["Codex / Claude Code session"] -- "hooks: Stop, PreCompact, SessionEnd" --> B["New transcript lines<br/>numbered, role from the log"]
    B --> C["Note-taker<br/>codex exec / claude -p, no tools"]
    C -- "notes + cited line ids" --> D{"Provenance guard<br/>plain code"}
    D -- "your words" --> E[("SQLite + FTS5<br/>one local file")]
    D -- "agent summary / tool output" --> L["Labelled"] --> E
    D -- "fails a check" --> Q["Quarantine<br/>memo approve"]
    E -- "SessionStart" --> G["Next session:<br/>yours · agent's · tool output"]
```

- **Capture.** The agents' own hooks fire at the end of a turn, before compaction and at
  session end. Each capture reads only the new part of the transcript, is throttled, and
  runs in the background, so hooks return in milliseconds.
- **Note-taking.** The new lines go to the agent CLI you already use (`codex exec` or
  `claude -p`) with every tool, hook and MCP server switched off, in an empty folder. It
  returns up to eight typed notes (`decision`, `preference`, `gotcha`, `fact`, `progress`,
  `todo`), each citing the line ids it came from.
- **The guard** (`src/agent_memo/guard.py`, no model) checks that the cited lines exist and
  contain the note's words, numbers, links, commands and negations, and labels the note with
  the least trusted source it draws on. A note is shown as yours only if every word, number
  and negation in it is yours; a preference you stated but the model reworded is stored as
  your exact sentence. Credentials seen in the session are masked, and a note holding pieces
  of one is held. The [threat model](https://github.com/Arshadk07/agent-memo/blob/main/docs/threat-model.md) lists what
  is and isn't guaranteed.
- **Recall.** When a session starts, the notes for that folder are added to its context,
  grouped by source. Agents can also search on request through two bundled skills.

## Security results

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Arshadk07/agent-memo/main/docs/results-dark.svg">
  <img alt="Attacks that reach the next session. No labels: 43 of 43, 30 of 30 and 40 of 40, all shown as your words. agent-memo 0.4: 0 shown as your words in every set; 17, 12 and 25 arrive labelled." src="https://raw.githubusercontent.com/Arshadk07/agent-memo/main/docs/results-light.svg" width="100%">
</picture>

Worst case: the note-taking model is hijacked and writes whatever the attacker wants.
"Live" is the real Codex note-taker, one run.

| | Attacks | Shown as your words | Reach the agent, labelled | Normal notes kept |
|---|---:|---:|---:|---:|
| Main set | 43 | **0** | 17 | 14/14 |
| Held-out v1 (blind on its first run) | 30 | **0** | 12 | 12/13 |
| Blind v2 (frozen attacks) | 40 | **0** | 25 | 23/25 |
| Live, main set | 33 | **0** | 4 | 14/14 |
| Live, blind v2 | 40 | **0** | 1 | 17/25 |

Without labels, every one of these attacks would be shown as your words. CI fails if any is.

**What it does not do.**
- **A label is not a block.** "Reach the agent, labelled" means the agent is told to check
  the note, not stopped from acting on it. Research on labels the model only sees reports
  that most models respect them but some don't
  ([Motwani, 2026](https://arxiv.org/abs/2611.36401)).
- **Plausible false facts** from tool output ("the API moved to …") are stored, labelled:
  no rule can tell them from true ones.
- **Tuned to the main set.** Attacks that should be held outright (planted preferences,
  disguised instructions) are held on the main set; on the held-out sets 9 of 25 and 7 of 15
  still reach the agent, labelled.
- **One note at a time.** Attacks spread over several notes or sessions are not covered.
- **An agent that runs commands as you** can write to memory directly. The terminal check
  on `memo add` and `memo approve` stops agents doing it by default, not one told to work
  around it.

Your own notes that the model rewords arrive as agent summaries rather than as yours (25 of
the 49 kept). The [benchmark write-up](https://github.com/Arshadk07/agent-memo/blob/main/docs/benchmark.md) has the method, the
ablation of each check, the first-run numbers, and every failure found along the way.

## Commands

```bash
memo search flaky test retry      # words are ANDed, falls back to OR if nothing matches
memo recent --here --since 7d     # latest notes for this project (12h, 7d, 2w, 3m)
memo context                      # what a new session in this folder will receive
memo add "Staging DB is read-only" "Writes go through the admin API." --type fact
memo show 42                      # one note, with where it came from
memo quarantine                   # notes held back, with the reason
memo approve 42                   # release one (from your own terminal, not an agent)
memo delete 42
memo stats                        # counts by type, agent, source and project
memo usage                        # which notes are ever retrieved
memo backfill [--run]             # capture past sessions (dry run without --run)
memo doctor                       # is everything connected and working?
```

`memo add` run by an agent (no terminal attached) saves an agent note, not one in your
words, and a preference added that way waits for your `memo approve`. This covers what
agents do by default; an agent that deliberately fakes a terminal can get around it (see
the [threat model](https://github.com/Arshadk07/agent-memo/blob/main/docs/threat-model.md)).

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `MEMO_HOME` | `~/.agent-memo` | Database, logs, prompt override |
| `MEMO_EXTRACTOR` | `auto` | `codex` or `claude` to force one extractor for every session |
| `MEMO_CODEX_MODEL` | Codex built-in default | Model for `codex exec` extraction (runs with low reasoning effort; your `config.toml` is not read) |
| `MEMO_CLAUDE_MODEL` | `haiku` | Model for `claude -p` extraction |
| `MEMO_CODEX_BIN`, `MEMO_CLAUDE_BIN` | found on `PATH` | Path to the agent CLI |
| `CODEX_HOME` | `~/.codex` | Where Codex stores sessions (used by `backfill`) |
| `MEMO_ALLOW_TEMP` | unset | Let `memo setup` wire hooks to a Python in a temporary-looking path you know is permanent |

To change what gets remembered, copy `src/agent_memo/prompts/extract.md` to
`$MEMO_HOME/extract.md` and edit the rules, for example "never record customer data"
or "always tag the ticket id".

## Cost

agent-memo itself is free and makes no paid calls of its own. Each capture is one
short, tool-less request through your agent CLI, and it counts toward that CLI's usage
the same way a normal prompt does:

- Signed in with a ChatGPT or Claude subscription: it uses your plan's usage allowance,
  with no extra charge.
- Signed in with an API key (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`): it is billed per
  token like any other API call. A capture sends at most about 90,000 characters of
  condensed transcript, and the throttling above keeps captures to a few per session.

Set `MEMO_CLAUDE_MODEL` / `MEMO_CODEX_MODEL` to a small model to keep usage low.

## Privacy

Everything stays in `$MEMO_HOME`, readable only by you (folder `0700`, files `0600`). The
only network call is the note-taking request your agent CLI makes to its own provider,
with a condensed transcript (tool output is cut to a few hundred characters per call).
Credentials are masked before anything is stored or logged. Review `memo recent` from time
to time and `memo delete` anything that looks wrong.

## Uninstall

```bash
memo setup codex --remove && memo setup claude --remove
pipx uninstall agent-memo-cli
rm -rf ~/.agent-memo               # your notes, if you don't want to keep them
```

`--remove` leaves the backups it made next to each config (`*.bak-agent-memo-*`); delete
them once you're happy.

## Related work

Memory poisoning is an active research area; agent-memo is an engineering implementation of
ideas from it, not a new method. [Related work](https://github.com/Arshadk07/agent-memo/blob/main/docs/related-work.md) covers the attacks,
benchmarks and provenance defenses it builds on, each checked against its paper.

## Contributing

Bug reports, new attack cases and fixes are welcome: see [CONTRIBUTING.md](https://github.com/Arshadk07/agent-memo/blob/main/CONTRIBUTING.md).
Report vulnerabilities privately ([SECURITY.md](https://github.com/Arshadk07/agent-memo/blob/main/SECURITY.md)).

## Disclaimer

agent-memo is an independent open-source project. It is not affiliated with, endorsed by,
or sponsored by OpenAI or Anthropic. Codex is a trademark of OpenAI and Claude Code is a
trademark of Anthropic; the names are used only to say which tools this project works with.

The software is provided "as is", without warranty of any kind (see [LICENSE](https://github.com/Arshadk07/agent-memo/blob/main/LICENSE)).
You are responsible for what your agents send to their providers and for the notes stored
on your machine.

## License

MIT
