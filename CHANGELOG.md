# Changelog

## 0.1.0 (2026-12-19)

First public release.

- Automatic capture through agent hooks (`SessionStart`, `Stop`, `PreCompact`, `SessionEnd`).
- Codex support: reads Codex rollout transcripts and extracts with `codex exec`.
- Claude Code support: reads Claude Code transcripts and extracts with `claude -p`.
- SQLite + FTS5 store with typed notes, AND-then-OR search and retrieval logging.
- `recall setup <agent>` prints hook configuration; `recall backfill` captures past sessions.
- Fix: incremental captures no longer skip the first new line after a saved offset.
