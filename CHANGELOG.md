# Changelog

## 0.3.0 (2026-12-19)

Memory-poisoning defenses that don't depend on the model behaving. See
[docs/threat-model.md](docs/threat-model.md).

- **Provenance guard.** Every extracted note must cite the transcript lines it came from;
  plain code checks the lines exist, that the note's words and numbers are in them, and
  labels the note with the least trusted source it draws on. Preferences and
  instruction-like notes must be the user's own words, links and commands included.
- **Role-safe transcripts.** Lines are numbered and their role comes from the parsed log;
  line breaks inside a message are flattened, so tool output can't pose as the user.
- **Quarantine.** Notes that fail are kept but never shown to agents or search:
  `memo quarantine` lists them with the reason, `memo approve <id>` releases one.
- Invisible, bidi-control and Unicode tag characters are stripped from notes.
- Passwords inside URLs (`postgres://user:PASSWORD@host`) are now masked.
- Notes drawn from tool output reach the next session in a separate "unverified" section,
  each labelled "(from tool output)": claims to check, never instructions.
- `memo stats` shows notes by origin and the quarantine count.
- Red-team benchmark (`bench/redteam.py`): worst-case, held-out and live modes; CI
  fails if a must-block attack gets through or a benign note is lost.
- Existing databases are upgraded in place; existing notes stay visible.
- A note's type is normalised in one place shared by the guard and the store, and the store
  refuses an active `preference` that did not come from the user.

### Also in 0.3.0

- `memo context` previews what a new session in the current folder receives (not counted
  in `memo usage`).
- Paths under a symlinked home (macOS `/var` → `/private/var`) now display as `~/...`.
- Setup messages show `~/...` paths.
- README: demo GIF (`docs/demo.tape`, regenerate with `vhs docs/demo.tape`) and a
  "Why agent-memo" section.

## 0.2.0 (2026-12-19)

- `memo setup <agent> --write` adds the hooks and skills to Codex or Claude Code config:
  backup first, validated result, atomic write, idempotent, and never touches entries it
  did not add. `memo setup <agent> --remove` restores the config.
- Skills ship inside the package and are renamed `memo-recall` and `memo-remember` so they
  cannot collide with other tools' skills.
- Published to PyPI as `agent-memo-cli` (Trusted Publishing, no stored tokens). The command is still `memo`.

## 0.1.1 (2026-12-19)

Renamed from `agent-recall` to `agent-memo`, because the PyPI name `agent-recall`
belongs to another project. The command is now `memo`, environment variables start with
`MEMO_`, and data lives in `~/.agent-memo`.

Security hardening against prompt injection through transcripts.

- The Codex extractor runs with no tools: it ignores the user's Codex config (no MCP
  servers or plugins) and disables shell, exec, browser, computer use, apps, web search
  and hooks.
- The extraction prompt treats the transcript as data and only accepts preferences that
  the user stated.
- Credentials (API keys, GitHub/Slack/AWS tokens and secret keys, JWTs, private keys, and
  values of keys like `DB_PASSWORD`, `GITHUB_TOKEN` or `client_secret`) are
  redacted before a note is stored.
- Injected context is labeled as background notes, not instructions.
- Requires Python 3.10+ (3.9 is end-of-life and no longer available on CI runners).
- CI now also lints, builds and smoke-tests the installed package, and scans for secrets.

## 0.1.0 (2026-12-19)

First public release.

- Automatic capture through agent hooks (`SessionStart`, `Stop`, `PreCompact`, `SessionEnd`).
- Codex support: reads Codex rollout transcripts and extracts with `codex exec`.
- Claude Code support: reads Claude Code transcripts and extracts with `claude -p`.
- SQLite + FTS5 store with typed notes, AND-then-OR search and retrieval logging.
- `memo setup <agent>` prints hook configuration; `memo backfill` captures past sessions.
- Fix: incremental captures no longer skip the first new line after a saved offset.
