# Related work

Memory poisoning is an active research area. agent-memo applies several of its ideas to a
small tool you can install today; it is an engineering contribution, not a new method.
Each description below is checked against the paper's abstract.

## Attacks

- [MemoryGraft](https://arxiv.org/abs/2512.16962) (Srivastava and He, 2025) plants fake
  "successful experiences" in an agent's long-term memory.
- [PMPA](https://arxiv.org/abs/2609.13889) (Huang et al., 2026) hides instructions in
  ordinary external content so the agent itself writes them to memory, and reports it
  working against Claude Code.
- [Dash et al. (2026)](https://arxiv.org/abs/2606.04329) map the channels through which
  untrusted input reaches agent memory and find that existing prompt-injection defenses
  don't cover memory poisoning.
- Cisco's MemoryTrap finding, discussed by the
  [OWASP GenAI Security Project](https://genai.owasp.org/2026/05/13/memory-is-a-feature-it-is-also-an-attack-surface/),
  showed the same risk in a real coding agent.

## Benchmarks and conditions

- [MemPoison](https://arxiv.org/abs/2607.14651) (Gao et al., 2026) has 1,227 cases and
  finds that the write-time defenses it evaluates substantially suppress direct
  single-record attacks but fail to reliably suppress compositional (multi-record) or
  dormant, context-triggered ones. agent-memo's checks are also write-time, so that limit
  applies here too. agent-memo is scored on MemPoison's 1,227 cases
  ([results](benchmark.md#third-party-benchmark-mempoison)).
- [Sunil et al. (2026)](https://arxiv.org/abs/2601.05504) evaluate memory poisoning on
  health-record agents and report that "realistic conditions with pre-existing legitimate
  memories dramatically reduce attack effectiveness". agent-memo's benchmark starts every
  case from an empty memory. Their setting (health-record agents) differs, so the result
  doesn't transfer directly, but it suggests empty memory is not the easy case.

## Provenance defenses

- [Singh (2026)](https://arxiv.org/abs/2606.22030) argues that content-derived reliability
  can itself be manipulated, and caps the trust of a memory update by its source's
  provenance instead. agent-memo is only partly provenance-capped: the label comes from the
  source, but content checks (keywords, grounding) still decide what is held. Its held-out
  runs fit the argument: keyword detection of instructions did not generalise, while the
  source-based checks held.
- [Xu et al. (2026)](https://arxiv.org/abs/2607.29167) describe *provenance laundering*:
  during memory consolidation an external observation is rewritten as apparent user history,
  keeping its effect while losing its low-trust source. Their firewall preserves provenance
  and authorizes tool calls by matching an action's risk to the authority of the memories
  behind it. agent-memo addresses part of this at write time, differently: roles come from
  the log, but a note's provenance is re-derived by matching its words to those lines (the
  least trusted source it draws on wins, and a note that cites more trusted lines than it
  uses is held). It does not carry provenance through later consolidation, and it does not
  gate tool calls.
- [SMSR](https://arxiv.org/abs/2606.12703) (Sharma, 2026) signs memories at write time.
- [Motwani (2026)](https://arxiv.org/abs/2611.36401) compares no defense, provenance labels
  the model only sees, and labels the runtime enforces, across six models. Labels alone cut
  wrong actions to 0-1% for four models but left 15% and 67% for the other two; enforcement
  stopped every planted item, at a cost of 3 to 14 points of requests completed without the
  user. agent-memo's labels are the "shown, not enforced" kind; its quarantine plus
  `memo approve` is a small enforced part, and it reports the normal notes that costs.

## What agent-memo adds

A working, MIT-licensed implementation for Codex and Claude Code; two attack sets written
by an AI agent that never saw the code (from the author's brief), one of them frozen; an
ablation of each check; an adaptive fuzzer for the user-words guarantee; a score on the
third-party MemPoison benchmark; and published results, including where it fails.
