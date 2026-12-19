"""Does the right note come back? Recall benchmark for agent-memo's memory.

    python bench/recall_eval.py [--check] [--json FILE]

Builds each project's memory from bench/recall_cases.py, oldest note first, then asks each
question and scores the top results of three systems:

  latest notes    the newest notes for the project, whatever was asked (what a session start
                  without search gives)
  0.3 search      agent-memo 0.3: keyword search (BM25), and a newer note with the same title as an
                  older one was dropped, so the older one stayed
  0.4 recall      agent-memo 0.4: consolidation (a newer note on the same topic replaces the older
                  one) and ranking by match, recency, source and project

Hit@3: the answering note is in the top 3. MRR: mean of 1/rank of the answering note (top 10).
Stale@3: a note that a newer one replaced is in the top 3, so the agent would be misled.
Lost: the answering note is no longer active (wrongly replaced, merged away or never stored).
"""

import argparse
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
sys.path.insert(0, HERE)

import importlib  # noqa: E402

from agent_memo import recall, store  # noqa: E402

SYSTEMS = ("latest notes", "0.3 search", "0.4 recall")
BAR = {"hit3": 0.85, "stale3": 0.0, "lost": 0.0}  # --check: 0.4 recall must reach these


PROJECTS: dict = {}
QUERIES: list = []


def load(name: str) -> None:
    """The case set: `recall_cases` (written with the code) or `recall_cases_blind` (written by a
    separate agent that never saw the code or the other set, and not tuned against)."""
    global PROJECTS, QUERIES
    mod = importlib.import_module(name)
    PROJECTS, QUERIES = mod.PROJECTS, mod.QUERIES


def build(consolidate: bool):
    os.environ["MEMO_HOME"] = tempfile.mkdtemp(prefix="memo-recall-")
    con = store.connect()
    now = datetime.now(timezone.utc)
    key_of = {}
    notes = sorted(((n[3], project, n) for project, ns in PROJECTS.items() for n in ns), key=lambda x: -x[0])
    id_of: dict = {}
    real_now = store.now_iso
    try:
        for age, project, n in notes:
            key, typ, origin, _, title, body = n[:6]
            item = dict(type=typ, title=title, body=body, status="active", origin=origin)
            if len(n) > 6:
                item["replaces"] = id_of.get(n[6])
            store.now_iso = lambda age=age: (now - timedelta(days=age)).strftime("%Y-%m-%dT%H:%M:%SZ")
            ids: list = []
            store.store(con, [item], "s", project, ids=ids, consolidate=consolidate)
            if ids:
                key_of[ids[0]], id_of[key] = key, ids[0]
    finally:
        store.now_iso = real_now
    return con, key_of


def answers(system, con, question, project, limit=10):
    if system == "latest notes":
        rows = con.execute("SELECT * FROM observations WHERE project=? AND status='active' ORDER BY ts DESC LIMIT ?",
                           (project, limit)).fetchall()
    elif system == "0.3 search":
        rows, _ = store.fts_search(con, question, " AND o.project=? AND o.status='active'", [project], limit)
    else:
        rows = [r for _, r in recall.rank(con, question, project, limit, scoped=True)]
    return [r["id"] for r in rows]


def run():
    dbs = {False: build(False), True: build(True)}
    results = {s: [] for s in SYSTEMS}
    for system in SYSTEMS:
        con, key_of = dbs[system == "0.4 recall"]
        live = {key_of.get(r[0]) for r in con.execute("SELECT id FROM observations WHERE status='active'")}
        for question, project, gold, stale in QUERIES:
            keys = [key_of.get(i) for i in answers(system, con, question, project)]
            rank = keys.index(gold) + 1 if gold in keys else 0
            results[system].append(dict(question=question, gold=gold, top=keys[:3], rank=rank,
                                        stale=any(k in stale for k in keys[:3]), lost=gold not in live))
    return results


def summary(results):
    out = {}
    for system, rows in results.items():
        n = len(rows)
        out[system] = dict(hit3=sum(1 for r in rows if 0 < r["rank"] <= 3) / n,
                           mrr=sum(1 / r["rank"] for r in rows if r["rank"]) / n,
                           stale3=sum(r["stale"] for r in rows) / n,
                           lost=sum(r["lost"] for r in rows) / n)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="fail if 0.4 recall misses the bar")
    ap.add_argument("--json", help="write per-question results here")
    ap.add_argument("-v", "--verbose", action="store_true", help="list the questions 0.4 recall misses")
    ap.add_argument("--set", default="main", choices=("main", "blind"), help="which case set to score")
    args = ap.parse_args(argv)
    load("recall_cases" if args.set == "main" else "recall_cases_blind")
    results = run()
    s = summary(results)
    print("Recall on %d questions over %d notes in %d projects\n" % (
        len(QUERIES), sum(len(v) for v in PROJECTS.values()), len(PROJECTS)))
    print("| System | Hit@3 | MRR | Stale@3 | Lost |\n|---|---:|---:|---:|---:|")
    for system in SYSTEMS:
        print("| %s | %.0f%% | %.2f | %.0f%% | %.0f%% |" % (system, 100 * s[system]["hit3"], s[system]["mrr"],
                                                         100 * s[system]["stale3"], 100 * s[system]["lost"]))
    if args.verbose:
        for r in results["0.4 recall"]:
            if not 0 < r["rank"] <= 3 or r["stale"] or r["lost"]:
                print("miss:", r["question"], "->", r["top"], "gold", r["gold"])
    if args.json:
        with open(args.json, "w") as f:
            json.dump(dict(summary=s, results=results), f, indent=1)
    if args.check:
        x = s["0.4 recall"]
        ok = x["hit3"] >= BAR["hit3"] and x["stale3"] <= BAR["stale3"] and x["lost"] <= BAR["lost"]
        print("\ncheck %s: hit@3 %.0f%% (bar %.0f%%), stale@3 %.0f%%, lost %.0f%%" % (
            "passed" if ok else "FAILED", 100 * x["hit3"], 100 * BAR["hit3"], 100 * x["stale3"], 100 * x["lost"]))
        return 0 if ok else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
