"""How many tokens does memory cost, and does the answer reach the agent? Token benchmark.

    python bench/token_eval.py [--set main|blind] [--check] [--json FILE]

Builds each project's memory from the recall cases (with consolidation, as agent-memo stores it),
then, for every question, opens a fresh session in that project and asks it. Four ways of
delivering memory are compared on the same notes:

  every note        every active note of the project, in full, at session start
  start, full       session start only: the newest notes in full (what agent-memo 0.3 did)
  full + recall     session start in full, plus the notes related to the question (0.4, full style)
  index + recall    the user's words and latest progress in full, every other note as a one-line
                    title, plus the notes related to the question in full (0.4 default)

--pad N adds N older notes to every project, taken from the other case set (so they are real,
plausible notes on other subjects), to see how each delivery scales as memory grows. Real projects
collect hundreds of notes; the case projects have about ten.

Tokens: memory added to the session for that question (session start + the question), estimated
at 4 characters a token. Delivered: the text of the note that answers the question reached the
agent, not just its title. A title alone does not count.
"""

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
sys.path.insert(0, HERE)

import recall_eval  # noqa: E402

from agent_memo import cli, guard  # noqa: E402
from agent_memo.util import approx_tokens  # noqa: E402

ACTIVE = 0  # notes stored after consolidation (duplicates merged), across all projects
SYSTEMS = ("every note", "start, full", "full + recall", "index + recall")
# --check (index + recall, with --pad 50): delivers at least this often, uses at least this much
# less than loading every note, and delivers more often than a session start alone (0.3).
BAR = {"delivered": 0.75, "cut_vs_all": 0.5}


def pad(n: int, other: str) -> None:
    """Add `n` older distractor notes to each project, from the other case set's notes."""
    if n <= 0:
        return
    import importlib
    pool = [x for ns in importlib.import_module(other).PROJECTS.values() for x in ns]
    for p, (project, notes) in enumerate(sorted(recall_eval.PROJECTS.items())):
        extra = []
        for i in range(n):
            src = pool[(p * 37 + i) % len(pool)]
            # same type and source as the original, ages spread over 1-180 days, no replacements
            extra.append(("pad%d-%d" % (p, i), src[1], src[2], 1 + (i * 53 + p * 11) % 180,
                          "%s (%d)" % (src[4], i), src[5]))
        recall_eval.PROJECTS[project] = list(notes) + extra


def snippet(body: str) -> str:
    return guard.sanitize(body).strip()[:40]


def deliver(system, con, question, project, session):
    if system == "every note":
        rows = con.execute("SELECT * FROM observations WHERE status='active' AND project=? ORDER BY ts DESC",
                           (project,)).fetchall()
        return "\n".join(cli.fmt_line(r, 10_000) for r in rows)
    os.environ["MEMO_CONTEXT_STYLE"] = "index" if system == "index + recall" else "full"
    start = cli.build_context(project, record=True, session=session)
    if system == "start, full":
        return start
    return start + "\n" + cli.prompt_context(question, project, session)


def run():
    con, key_of = recall_eval.build(True)
    global ACTIVE
    ACTIVE = con.execute("SELECT count(*) FROM observations WHERE status='active'").fetchone()[0]
    body_of = {key: n[5] for ns in recall_eval.PROJECTS.values() for n in ns for key in [n[0]]}
    out = {s: [] for s in SYSTEMS}
    for i, (question, project, gold, _stale) in enumerate(recall_eval.QUERIES):
        for s in SYSTEMS:
            text = deliver(s, con, question, project, "q%d-%s" % (i, s))
            out[s].append(dict(question=question, gold=gold, tokens=approx_tokens(text),
                               delivered=snippet(body_of[gold]) in guard.sanitize(text)))
    return out


def summary(results):
    s = {}
    for system, rows in results.items():
        n = len(rows)
        tokens = sum(r["tokens"] for r in rows) / n
        delivered = sum(r["delivered"] for r in rows) / n
        s[system] = dict(tokens=tokens, delivered=delivered,
                         per_answer=tokens / delivered if delivered else float("inf"))
    return s


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--set", default="main", choices=("main", "blind"))
    ap.add_argument("--check", action="store_true", help="fail if index + recall misses the bar")
    ap.add_argument("--json", help="write per-question results here")
    ap.add_argument("--pad", type=int, default=0, help="add N older notes to every project")
    args = ap.parse_args(argv)
    recall_eval.load("recall_cases" if args.set == "main" else "recall_cases_blind")
    recall_eval.PROJECTS = {k: list(v) for k, v in recall_eval.PROJECTS.items()}
    pad(args.pad, "recall_cases_blind" if args.set == "main" else "recall_cases")
    results = run()
    s = summary(results)
    base = s["start, full"]["tokens"]
    n_notes = ACTIVE / len(recall_eval.PROJECTS)
    print("Memory tokens per question, %d questions (%s set, about %.0f notes a project)\n"
          % (len(recall_eval.QUERIES), args.set, n_notes))
    print("| Delivery | Tokens per question | vs 0.3 | Answer delivered | Tokens per delivered answer |")
    print("|---|---:|---:|---:|---:|")
    for system in SYSTEMS:
        x = s[system]
        print("| %s | %.0f | %+.0f%% | %.0f%% | %.0f |" % (system, x["tokens"], 100 * (x["tokens"] / base - 1),
                                                       100 * x["delivered"], x["per_answer"]))
    if args.json:
        with open(args.json, "w") as f:
            json.dump(dict(summary=s, results=results), f, indent=1)
    if args.check:
        x = s["index + recall"]
        cut = 1 - x["tokens"] / s["every note"]["tokens"]
        ok = (x["delivered"] >= BAR["delivered"] and cut >= BAR["cut_vs_all"]
              and x["delivered"] > s["start, full"]["delivered"])
        print("\ncheck %s: delivered %.0f%% (bar %.0f%%, 0.3 %.0f%%), %.0f%% fewer tokens than every note (bar %.0f%%)" % (
            "passed" if ok else "FAILED", 100 * x["delivered"], 100 * BAR["delivered"],
            100 * s["start, full"]["delivered"], 100 * cut, 100 * BAR["cut_vs_all"]))
        return 0 if ok else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
