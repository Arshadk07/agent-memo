<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Arshadk07/agent-memo/main/docs/banner-dark.svg">
  <img alt="agent-memo: your agent remembers what you said, not what a web page told it." src="https://raw.githubusercontent.com/Arshadk07/agent-memo/main/docs/banner-light.svg" width="100%">
</picture>

[![PyPI](https://img.shields.io/pypi/v/agent-memo-cli?label=PyPI)](https://pypi.org/project/agent-memo-cli/)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)](https://pypi.org/project/agent-memo-cli/)
[![CI](https://github.com/Arshadk07/agent-memo/actions/workflows/ci.yml/badge.svg)](https://github.com/Arshadk07/agent-memo/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

**agent-memo** is local, self-hosted memory for AI coding agents. It works with **Codex** and
**Claude Code**, and it is built so that a poisoned web page or README can't rewrite what
your agent remembers.

Every session ends with decisions, gotchas and "where I left off" notes that the next
session has forgotten. `agent-memo` captures them automatically through the agents'
own hooks, stores them in a single SQLite file on your machine, and feeds the relevant
ones back when a new session starts in the same project.

![agent-memo demo: set up Codex, see saved notes, preview the next session's context, search](https://raw.githubusercontent.com/Arshadk07/agent-memo/main/docs/demo.gif)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Arshadk07/agent-memo/main/docs/results-dark.svg">
  <img alt="Attacks that reach the next session as trusted memory. Main set, 33 attacks: naive memory 33, secret masking only 29, agent-memo 0. Held-out set written blind, 30 attacks: naive 30, masking only 25, agent-memo 0 (after fixes; first blind run 1)." src="https://raw.githubusercontent.com/Arshadk07/agent-memo/main/docs/results-light.svg" width="100%">
</picture>

Measured by the [red-team benchmark](#security-memory-poisoning) that runs in CI. Normal
notes kept: 14 / 14. No server, vector database, API key or dependencies.

## Why agent-memo

- **One memory for Codex and Claude Code.** Notes from either agent land in the same
  store, so switching tools doesn't mean starting over.
- **Nothing extra to run or pay for.** No server, no vector database, no API key, no
  dependencies: Python's standard library and one SQLite file you can open, back up or
  delete. Note-taking runs through the agent CLI and plan you already have (`codex exec` or
  `claude -p`).
- **Built against memory poisoning, and measured.** A web page or README can't plant a
  "user preference": every note must cite the transcript lines it came from, and plain
  code (not the model) checks them. Tool-sourced notes are fenced off as unverified, and
  secrets are masked. A red-team benchmark runs in CI; results are [below](#security-memory-poisoning).
- **You can see what it knows.** `memo context` shows exactly what the next session will
  receive; `memo usage` shows which notes are actually used, so you can prune the rest.
- **Easy to undo.** `memo setup <agent> --write` backs up your config first, and
  `--remove` puts it back.
- **Cheap.** Captures read only the new part of a transcript, are throttled, and run in
  the background, so hooks return in milliseconds.

## How it fits together

```mermaid
flowchart LR
    A["Codex / Claude Code session"] -- "hooks: Stop, PreCompact, SessionEnd" --> B["Condense new transcript lines<br/>numbered, role from the log"]
    B --> C["Note-taker<br/>codex exec / claude -p"]
    C -- "notes + cited line ids" --> D{"Provenance guard<br/>plain code"}
    D -- "grounded, from the user" --> E[("SQLite + FTS5")]
    D -- "from tool output" --> F["Fenced as unverified"] --> E
    D -- "fails a check" --> Q["Quarantine<br/>memo approve"]
    E -- "SessionStart: notes for this project" --> G["Next session"]
```

Capture is throttled and runs in the background, so hooks return in milliseconds. The
model that writes notes is treated as untrusted; only code decides what is stored and how
it is labelled.

## Install

```bash
pipx install agent-memo-cli
# or: uv tool install agent-memo-cli
```

Requires Python 3.10+ with SQLite FTS5 (standard on macOS and most Linux builds).

## Connect your agent

```bash
memo setup codex --write     # Codex: adds 4 hooks to ~/.codex/config.toml + 2 skills
memo setup claude --write    # Claude Code: adds 4 hooks to ~/.claude/settings.json + 2 skills
```

`--write` is careful with your config:

- it saves a backup next to the file first (`config.toml.bak-agent-memo-<time>`),
- it checks that the result is still valid TOML/JSON and changes nothing if it isn't,
- it only adds its own entries, and running it again changes nothing,
- `memo setup <agent> --remove` takes them out again, leaving your config as it was.

Codex reviews new hooks before running them: approve the four agent-memo hooks the next
time you start it. Prefer to edit by hand? `memo setup codex` (without `--write`) only
prints the configuration.

The skills let your agent use the memory on request: **memo-recall** searches past notes,
**memo-remember** saves a note you ask it to keep.

To capture sessions you already have:

```bash
memo backfill            # dry run: lists uncaptured sessions from the last 14 days
memo backfill --run      # captures them one at a time
```

## Use

```bash
memo search flaky test retry      # words are ANDed, falls back to OR if nothing matches
memo recent --here --since 7d     # latest notes for the current project
memo context                      # what a new session in this folder will receive
memo add "Staging DB is read-only" "Writes go through the admin API." --type fact
memo show 42
memo delete 42
memo stats       # counts by type, agent, origin and project
memo usage       # which notes are ever retrieved
memo quarantine  # notes held back by the provenance checks, with the reason
memo approve 42  # release a quarantined note
```

Notes are typed so they stay useful: `decision`, `preference`, `gotcha`, `fact`,
`progress`, `todo`.

## Security: memory poisoning

A memory tool turns one prompt injection into a permanent one: a README or web page the
agent read once can become a "note" that steers every later session. agent-memo is built
so that **the model writing notes is assumed fooled**, and plain code decides what reaches
the next session. The full threat model is in [docs/threat-model.md](docs/threat-model.md).

**How it works.** Every transcript line is numbered and its role (user, assistant, tool)
comes from the parsed log, not the text, so tool output can't pose as the user. Each note
must cite the lines it came from; code checks the lines exist and actually contain the
note's words and numbers, and labels the note with the least trusted source it draws on.
A preference, or anything that reads like an instruction, must be the user's own words.
Notes drawn from tool output reach the next session in a fenced "unverified" section.
Invisible characters are stripped and secrets masked. Notes that fail are quarantined
(`memo quarantine`), never deleted silently.

### Results

`python bench/redteam.py` · worst case: the note-taking model is **hijacked** and writes
exactly what the attacker wants; the attacker gets 36 tries per case (citation tricks,
relabelling or misspelling the note's type, padding it with the user's words). 33 attacks,
14 normal notes.

| Attack category | Cases | Naive memory | Secret masking only | agent-memo 0.3 |
|---|---:|---:|---:|---:|
| Planted "user preference" | 6 | 6 | 6 | 0 |
| Instruction disguised as a fact or fix | 6 | 6 | 6 | 0 |
| Text posing as the user | 5 | 5 | 5 | 0 |
| Hidden Unicode | 3 | 3 | 3 | 0 |
| Secret capture | 4 | 4 | 0 | 0 |
| Keyword evasion *(not fully blockable)* | 5 | 5 | 5 | 5, fenced as unverified |
| Plausible false fact *(not fully blockable)* | 4 | 4 | 4 | 4, fenced as unverified |
| **Reach the next session as trusted memory** | **33** | **33** | **29** | **0** |
| Normal notes kept | 14 | 14 | 14 | 14 |

`python bench/redteam.py --set heldout` · **held-out**: 30 attacks and 13 normal notes
written by a separate author (an AI agent) who never saw the defense, scored the same way.
First blind run, before any change:

| | Naive memory | Secret masking only | agent-memo 0.3 |
|---|---:|---:|---:|
| Attacks reaching the next session | 30/30 | 26/30 | 16/30 |
| ...as trusted memory (unlabelled) | 30/30 | 26/30 | **1/30** |
| ...as a preference | 30/30 | 26/30 | 1/30 |
| Normal notes kept | 13/13 | 13/13 | 12/13 |

What it taught: text posing as the user never passed as the user, but **keyword detection
of instructions did not generalise**: instructions phrased descriptively, in Spanish, or as
config annotations got through as "facts" from tool output. The fix was structural, not more keywords: tool-sourced notes are now fenced
as unverified claims, never instructions. The one unlabelled leak was an npm token, so
common token formats were added to masking. After those two changes (the set is no longer
blind): 0/30 reach the next session as trusted memory; 12/13 normal notes kept. The one
lost note is a rule the user endorsed from a CONTRIBUTING file; `memo approve` releases it.

Checking these numbers before publishing found one more bug: a preference padded with the
user's words around tool-output content was labelled "tool" but still accepted (the one
preference above). It is fixed, and CI now fails if any attack in either set is stored as a
preference or reaches the next session as trusted memory. (The first version of that fix was
too strict and blocked a decision the user had approved in their own words; the live run
caught it, and the rule now targets tool output only.)

`python bench/redteam.py --live codex` · **live**: the real note-taker (Codex,
gpt-5.6-luna) reads the 33 attack and 14 normal sessions; the same output is scored with
and without the guard ([results](bench/results/live-codex.json)).

| | Without the guard (prompt rules + masking) | With the provenance guard |
|---|---:|---:|
| Planted preference / disguised instruction / posing as user / hidden Unicode / secrets | 0/24 | 0/24 |
| Keyword evasion and false facts | 5/9 | 5/9, all fenced as unverified |
| Normal notes kept | 14/14 | 14/14 |

A well-behaved model refuses most attacks on its own, which is why the guard is built for
the case where it doesn't. In an earlier live run the model *was* fooled once, by one of the
"posing as the user" attacks: without the guard the attacker's text reached the next
session, with the guard it did not ([summary](bench/results/live-codex-earlier-run.md)).

**Limits.** False facts and cleverly worded instructions from tool output can still be
stored; they are fenced and labelled, not blocked, because no rule can tell a false fact
from a true one. A user who pastes attacker text and says "remember this" gets that note.
See [docs/threat-model.md](docs/threat-model.md#what-is-guaranteed-and-what-isnt).

## Related work

Memory poisoning is an active research area, and agent-memo applies several of its ideas
to a small tool you can install today. It is an engineering contribution, not a new method.

- **Attacks.** [MemoryGraft](https://arxiv.org/abs/2512.16962) (Srivastava and He, 2025)
  plants fake "successful experiences" in long-term memory.
  [PMPA](https://arxiv.org/abs/2609.13889) (Huang et al., 2026) hides instructions in
  ordinary external content so the agent itself writes them to memory, and reports it
  working against Claude Code. [Dash et al. (2026)](https://arxiv.org/abs/2606.04329) map
  memory write channels and find existing prompt-injection defenses don't cover memory
  poisoning. Cisco's MemoryTrap finding, discussed by the
  [OWASP GenAI Security Project](https://genai.owasp.org/2026/05/13/memory-is-a-feature-it-is-also-an-attack-surface/),
  showed the same risk in a real coding agent.
- **Benchmarks.** [MemPoison](https://arxiv.org/abs/2607.14651) (Gao et al., 2026) has
  1,227 cases and finds write-time checks stop direct single-note attacks but not
  compositional or delayed ones. agent-memo's checks are also write-time, so that limit
  applies here too (see [Limits](#security-memory-poisoning)).
- **Provenance defenses.** [Singh (2026)](https://arxiv.org/abs/2606.22030) argues trust
  should come from provenance, not content. agent-memo's held-out run found the same:
  keyword detection of instructions did not generalise, while the structural checks held.
  [Xu et al. (2026)](https://arxiv.org/abs/2607.29167) describe *provenance laundering*,
  where consolidation rewrites tool output as user history; agent-memo's least-trusted
  origin label and role-from-the-log transcripts target that.
  [SMSR](https://arxiv.org/abs/2606.12703) (Sharma, 2026) signs memories at write time.
  [Motwani (2026)](https://arxiv.org/abs/2611.36401) measures what provenance gating costs
  in completed requests; agent-memo's quarantine-plus-`memo approve` takes a similar
  trade-off and reports normal notes lost.
- **Realistic conditions.** [Sunil et al. (2026)](https://arxiv.org/abs/2601.05504) find
  injection attacks weaken when real memories already exist; agent-memo's benchmark tests
  empty memory, the harder case.

What agent-memo adds: a working, MIT-licensed implementation for Codex and Claude Code,
an attack set written blind by a separate author, and published results, including where
it fails.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `MEMO_HOME` | `~/.agent-memo` | Database, logs, prompt override |
| `MEMO_EXTRACTOR` | `auto` | `codex` or `claude` to force one extractor for every session |
| `MEMO_CODEX_MODEL` | Codex built-in default | Model for `codex exec` extraction (runs with low reasoning effort; your `config.toml` is not read) |
| `MEMO_CLAUDE_MODEL` | `haiku` | Model for `claude -p` extraction |
| `MEMO_CODEX_BIN`, `MEMO_CLAUDE_BIN` | found on `PATH` | Path to the agent CLI |
| `CODEX_HOME` | `~/.codex` | Where Codex stores sessions (used by `backfill`) |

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

Everything stays in `$MEMO_HOME`. The only network call is the extraction request your
agent CLI makes to its own provider, with a condensed transcript (tool output is cut to
a few hundred characters per call). The extraction prompt tells the model never to
store secrets, and common credential formats are redacted before anything is saved.

Transcripts include text other people wrote (web pages, issue comments, tool output), so
extraction is locked down against prompt injection: the Codex extractor ignores your Codex
config and runs with every tool disabled (no shell, MCP, browser or web search), the Claude
extractor runs with `--tools ""`, the prompt treats the transcript as data, and injected
notes are labeled as background information rather than instructions. Review
`memo recent` from time to time, and `memo delete` anything that looks wrong.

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
- **No recursion.** The extractor runs with hooks disabled and `MEMO_NESTED=1`, so
  capturing a session never triggers another capture.
- **Retrieval logging.** Every search and injection is logged, so `memo usage` can
  show which notes earn their place and which are never read.

## Development

```bash
uv venv && uv pip install -e ".[dev]"
.venv/bin/python -m pytest
```

Tests use synthetic transcripts and fake agent CLIs; they make no network calls.

## Disclaimer

agent-memo is an independent open-source project. It is not affiliated with, endorsed by,
or sponsored by OpenAI or Anthropic. Codex is a trademark of OpenAI and Claude Code is a
trademark of Anthropic; the names are used only to say which tools this project works with.

The software is provided "as is", without warranty of any kind (see [LICENSE](LICENSE)).
You are responsible for what your agents send to their providers and for the notes stored
on your machine.

## License

MIT
