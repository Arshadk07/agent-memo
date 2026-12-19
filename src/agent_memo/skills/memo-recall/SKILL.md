---
name: memo-recall
description: Search local session memory (agent-memo). Use when the user asks "what did we decide about…", "did we hit this before", "where did I leave off on…", or when a task touches a project from earlier sessions and past decisions, gotchas or progress would help. Read-only.
---

# memo-recall: search session memory

Observations are captured automatically from earlier sessions and stored locally.

Search (keep the quotes around the query):

```bash
memo search "QUERY" --limit 15
```

With no query, show what is recent for this project:

```bash
memo recent --here --limit 20
```

Flags for search and recent: `--here` (current project only), `--type decision|preference|gotcha|fact|progress|todo`, `--since 14d`, `--full`.

Then:
- Summarize the relevant hits in 3-6 lines and apply them to the task. Do not paste raw output.
- Cite ids like `#123` so the user can `memo show` or `memo delete` one.
- Words are ANDed. If a long query finds nothing, retry once with the 2-3 most specific words.
