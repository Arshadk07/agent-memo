---
name: remember
description: Save a note to local session memory (agent-recall). Use when the user says "remember this", "note that…", "save this for next time", or states a durable preference or fact they will want in future sessions.
---

# remember: save a note

Pick the type that fits: `decision` (a choice and why), `preference` (how the user wants
the agent to work), `gotcha` (a problem and its fix), `fact` (ids, URLs, paths, owners),
`progress` (where to resume), `todo` (an open item).

```bash
recall add "SPECIFIC SEARCHABLE TITLE" "One to three sentences with the why or the fix." --type TYPE --tags "tag1,tag2"
```

Rules:
- Titles are specific (names, paths, ids), at most 12 words.
- Never save secrets, tokens or passwords.
- Confirm in one line with the saved id.
