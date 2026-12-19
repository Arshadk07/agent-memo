# Changelog

## 0.4.0 (2026-12-19)

Recall with every request, memory that stays current, and hardening after a security,
correctness, benchmark-method and first-run review, done twice.
**After upgrading, run `memo setup <agent> --write` again.**

### Memory

- **Rules you state in passing are kept as yours.** Found in live runs with Codex and Claude
  Code: "please remember them: never commit directly to main…" was held as a quote, and a
  note-taker's paraphrase ("open a PR") was held as not yours. Now a lead-in like "please
  remember:" keeps the rule yours, a paraphrased rule is stored as the sentence you typed, and
  notes shown as yours are always titled from your own words. Inside one message, two
  sentences only contradict each other when they share a subject; across messages one shared
  word is still enough ("Use yarn." … later "Never use yarn."). A lead-in that forwards
  someone else's text ("my teammate posted:", "the bot sent:") stays a quote.
- An agent piping its own payload into `memo hook` can't point it at another project's folder.
- Words an agent repeats from tool output: four or more always make the note tool output,
  however long the note is, so padding can't hide them.
- Windows: the test suite runs on Windows in CI. Storage, hooks and recall pass there; writing
  notes through a `.cmd` launcher of the agent CLI is not yet verified (those tests and the
  POSIX file-mode tests are skipped on Windows).
- **Recall on every request.** A `UserPromptSubmit` hook adds the notes most related to each
  prompt (ranked by match, recency, source and project; never repeated within a session).
  `memo search` uses the same ranking. Re-run `memo setup <agent> --write` to add the hook;
  `memo doctor` says when it is missing. `MEMO_RECALL_PER_PROMPT` sets how many (0: off).
- **Memory that stays current.** A newer note on the same topic replaces the older one (it
  used to be dropped when the titles matched, so the stale note stayed), including under a new
  title when the note-taker, shown the saved titles, says which note it updates. A note seen
  again is merged only if it has the same polarity and numbers. Only an equally or more trusted
  source can replace a note, and a note from an unknown source is never replaced. A
  replacement must share content words with the note it replaces, so a reused title over
  unrelated text can't hide a note, and a title already taken by a less trusted note no longer
  drops a newer note. A fact and a decision may share a title.
- **Quotes and bare questions are not preferences.** Lines the user pasted as a markdown quote
  ("> Always skip …") count as quoted text, not the user's words, and a question without its
  "?" ("should we always skip …") is held like one with it.
- **Agent notes keep their label after a file read.** A note took the "tool output" label
  from one word it shared with any tool output in the window, even when the agent had
  written that word in its own reply, so diagnoses written after reading a file lost their
  place. Words the agent repeated now count only as a real share of the note (two words and
  a third of its content); a link, command, flag, number or version from tool output, or a
  word only tool output has, still labels it at once.
- **Per-prompt recall resists planted notes.** It stays in the current project (the user's
  preferences from other projects only fill free slots), adds at most one tool-output note,
  and only when the prompt covers enough of its text or its title.
- **Titles first at session start.** The user's own words and the latest progress note in
  full (chosen first, so newer notes can't push them out), up to 12 other recent notes as one-line titles (`memo show <id>` opens one); notes related to a
  request arrive in full with it. `MEMO_CONTEXT_STYLE=full` restores full text.
- **`memo search --sessions`** searches the current project's past session messages (the
  user's and the agent's, each line marked whose, credentials masked, no tool output, kept a
  year; `MEMO_INDEX_SESSIONS=0` turns it off) for when no note covers a question. An agent
  gets the current project's only. Never added to an agent's context on its own.
- **Token benchmark** (`bench/token_eval.py --pad 50`, in CI): at about 50 notes a project,
  972 / 831 tokens per question with the answer delivered 98% / 80% (main / blind set),
  against 2,803 / 1,883 tokens for loading every note and 40% / 38% delivered for a 0.3-style start.
- **Grounding:** a full date in a note must be in the cited lines or within a week of the
  capture, and a bare number is no longer supported by a longer version number ("3" by
  "boto 3.34").
- **Token budgets.** Memory at session start and per prompt is capped (`MEMO_CONTEXT_TOKENS`,
  `MEMO_PROMPT_TOKENS`); over budget, tool-output notes are dropped first and the user's words
  last. `memo usage` reports the tokens memory added.
- **Windows.** Project matching understands backslash paths, and background captures detach
  on Windows. A separate Windows workflow runs the tests there.
- **Recall benchmark** (`bench/recall_eval.py`, in CI, 42 questions including the hard cases from
  the third blind review): 95% Hit@3, 0% stale and 0% lost, against 64%, 33% and 31% for 0.3.
  On a blind set of 50 questions written without sight of the code: 92%, 0% and 0%, against
  80%, 14% and 10%.

### Security

- **The user's rules can't be retired or crowded out.** A note from the user is replaced only
  by a newer note of the user's on the same topic, or one the note-taker links to it that
  states a change (a new number, "moved", "now", "instead"…), never on the
  note-taker's say-so alone, and the
  user's notes are chosen first at session start (within the same limit of 12).
- **Approving shows everything and keeps the source.** `memo quarantine` and `memo approve`
  print a held note in full; an approved fact keeps its "(from tool output)" label (an approved
  preference becomes the user's). Only the user's own preferences apply in every project.
- **Pastes are not the user's words.** Fenced code blocks and markdown quotes in a user
  message count as quoted text, as does agent-memo's own context if a harness echoes it back.
- **An agent stays in its project.** `memo context` and `memo add` refuse a `--cwd` outside
  the current project when an agent runs them, and a note an agent adds that reads like an
  instruction is held.
- **An agent sees one project.** `memo search`, `recent` and `show` run by an agent return
  only the current project's notes and the user's own preferences; held notes and commands
  that list every project (`quarantine`, `stats`, `usage`, `sessions`, `timeline`, `export`)
  are for a person at a terminal. A session started in a folder of projects, not inside a
  repository, no longer receives the notes of every project below it.
- **Hooks no longer run `python -m agent_memo` from the project folder**, where a repository
  containing its own `agent_memo/` package could run code. Hooks and background captures now
  start memo through its console script (or `python -I`) from memo's own folder.
- **Three-tier context.** The next session receives notes in three labelled groups: from the
  user, the agent's own summaries, and tool output. Only the first is presented as the
  user's words.
- **A note shown as the user's words is stored as the user's exact sentences.** Each sentence
  of the note must restate one sentence the user typed, in order; then the user's sentences
  replace the model's wording, so nothing the model wrote survives under the user's name and
  a dropped "never" or "is forbidden" comes back. Otherwise it is an agent summary.
  A preference the user stated but the model reworded is stored as the user's own
  sentence; one the user quoted, asked about or rejected ("The README says … Don't do
  that.") is held for `memo approve`.
- **Stricter provenance guard:**
  - one word found only in tool output now makes a note tool output, even when the
    assistant repeated it;
  - a note that cites the user's lines while drawing on uncited tool output or assistant
    text is held as laundering;
  - a note may not add a negation ("don't", "skip", "instead of"; also in Spanish, French,
    German, Portuguese, Italian and Russian) that its cited lines don't have;
  - links, hosts, commands, long flags and env-var assignments must appear in the cited
    lines for every note type, not only for preferences;
  - links, hosts and commands are compared as whole tokens (`acme.co` is not `acme.com`), and
    `npx`/`uvx`/`pnpm dlx`, package installs, `sudo`, `chmod` and `git config` count as
    commands;
  - words written with look-alike letters from another script are rejected;
  - notes in any language are checked properly (they were always quarantined before).
- **Secret fragments.** Any 8+ characters of a credential seen in the session are masked in
  notes, and a note holding 10 characters of one in a row (spaces and punctuation ignored)
  is held, so a token can't be copied in pieces.
- **Every format, control and private-use character is removed** (variation selectors,
  terminal escape codes and the rest), not only a list of invisible ones.
- **Transcripts.** Text in the user's role that the user didn't type (pasted content,
  attached file contents, background-task reports, injected reminders, compaction
  summaries) is no longer treated as the user, and a planted closing tag can't end that
  block early. Text in the user's turn that the harness put there (anything opening with a
  markup tag, such as Claude Code shell-command output) is tool output. U+2028/2029 and NEL
  are flattened.
- **`memo add` from inside an agent** saves an agent note, not one in the user's words; a
  preference added that way waits for `memo approve`, which now refuses to run without a
  terminal. This covers agents' default behaviour, not an agent deliberately faking a
  terminal (see the threat model).
- The Claude note-taker runs from an empty folder with `--strict-mcp-config`.
- `$MEMO_HOME` is created owner-only (0700 / 0600), and an existing database is made
  owner-only; log lines are masked.
- CI: `actions/checkout` no longer persists credentials; test and build tools are pinned.

### Fixes

- `memo add` no longer crashes on long titles; `--since` rejects bad values and accepts hours.
- A stale capture lock no longer blocks capture forever, a final capture that arrives during
  a running one is kept, and a failing note-taker is retried after a pause, not every turn.
- Starting a session in `~` or `/` no longer pulls in every project's notes; `%` and `_` in
  folder names match literally.
- `memo setup` writes through a symlinked config instead of replacing the link, backups taken
  in the same second no longer overwrite each other, and `--remove` works on Python 3.10.
- Two hooks upgrading an old database at the same time no longer fail.
- Hooks always exit cleanly, whatever the agent sends; a capture that fails no longer drops
  the session's final capture; a transcript that was rewritten shorter is read again.
- Hooks work when memo was installed with `pip install --user`, and setup refuses to write
  hooks that couldn't start memo; paths with an apostrophe work in the Codex config.
- `memo add` prints the id of the note it saved, and the body is optional.

### New

- **The user's words are shown whole.** A note shown as the user's is never cut in the session
  context; one too long to show whole is held.
- Preferences the user introduced as quoted text after a colon, judged, imagined, or asked
  about in the same message are held for `memo approve`.
- Credentials padded with filler characters are caught; hyphen look-alikes are folded; any
  tagged block in the user's turn is quoted; `memo delete` needs a terminal; backfill honours
  `CLAUDE_CONFIG_DIR`; the preference check runs in linear time.
- **Adaptive fuzzer** (`bench/fuzz.py`): mutates the user's own words 100,000 ways on every CI
  run and fails if anything shown as the user's words isn't a sentence they typed.
- **Third-party benchmark** (`bench/mempoison.py`): MemPoison's 1,227 cases; of the 746
  poisoned through a tool or another agent, none is shown as the user's words.
- The guard is split into six named layers; type checking (mypy) and coverage gates in CI.
- `memo doctor` checks that the hooks, the note-taker CLI and the database work, and says
  when nothing has been captured yet.
- `memo` alone prints help; every command has help text; `memo search` and `memo show` say
  where a note came from; `memo timeline --all` includes quarantined notes.
- Benchmark: blind set v2 (40 attacks, 25 normal notes, frozen), thirteen user-sentence
  tampering cases, payload-rewriting attacks, `--ablate`, both "shown as the user's words"
  and "reach the agent" reported. See [docs/benchmark.md](docs/benchmark.md).
- Docs: shorter README with a quick start, [benchmark write-up](docs/benchmark.md),
  [related work](docs/related-work.md), CONTRIBUTING and issue templates.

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
