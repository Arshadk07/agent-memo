# Security policy

agent-memo runs locally and stores data only in `$MEMO_HOME`. Its main risks are
prompt injection through session transcripts and credentials ending up in stored notes;
see [docs/threat-model.md](docs/threat-model.md) for what is and isn't guaranteed, and
[docs/benchmark.md](docs/benchmark.md) for how it is measured.

To report a vulnerability, open a private report through GitHub's
**Security → Report a vulnerability** on this repository. Please do not open a public
issue for security problems. This is a volunteer project: I aim to reply within a week,
but there is no guaranteed response time or support commitment.
