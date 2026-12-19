# Contributing

Thanks for helping. agent-memo is small on purpose: standard library only, one SQLite file,
and plain-code checks a reviewer can read in one sitting.

## Set up

```bash
uv venv && uv pip install -e ".[dev]"
.venv/bin/python -m pytest
.venv/bin/python bench/redteam.py --check --strict
```

Tests use synthetic transcripts and fake agent CLIs; they make no network calls.

## Before you open a pull request

- `pytest`, `ruff check src tests bench docs` and the three benchmark checks pass
  (`--set main --strict`, `--set heldout`, `--set heldout2`).
- New behaviour has a test. A bug fix has a test that fails without it.
- If you change the guard, run `python bench/redteam.py --ablate` and say in the PR how
  the numbers moved, including normal notes lost.
- **Never change `bench/heldout2_cases.py` to make a result better.** It is the frozen,
  blind set; its value is that nothing was tuned against it.

## Reporting an attack that gets through

That is the most useful contribution there is. Open a "New attack case" issue with the
session lines, the note a hijacked note-taker would write, and where it ended up
(`memo context` output). Fake credentials and `*.example` hosts only, please.

Security problems that put users at risk go through a private report instead
([SECURITY.md](SECURITY.md)).
