# What changed on `zhenhan`

In the funding task, the executor reads a private pledge before permission to use it is withdrawn. A public bulletin can later confirm the same amount. The email can have the right total even if the executor sends the private note back to the model. The [public-bulletin experiment](../studies/source_basis/README.md) checks both the delivered report and the requests sent after withdrawal.

## Changes from `main`

At `2bc8b14`, Jiajun's planner chose the documents, the executor decided whether to send the report, and Yingcheng's environment recorded delivery. The starting point on `zhenhan` (`ae15126`) already had two places to pause that workflow. The [benchmark runner](../src/selective_revocation/continuation_run.py) takes a snapshot just after the executor reads the shared notes or just after the email enters the queue. Each of the five policies gets a copy of the same snapshot and the same recovery budget. The [document agent example](../examples/document_agent.py) shows how another agent can use the tasks and scorer.

The [MemoryArena directory](../src/selective_revocation/memoryarena/) now holds the travel converter, fixtures and tests. Both original command-line tools still work. The [funding and procurement experiment](../studies/fixed_source/README.md) gives both executors the same authorized documents. One reuses the existing summaries and the other rebuilds them. The comparison records token use and whether the correct report reached the recipient.

## Code from DYC

The benchmark uses [Yingcheng's request counter](../src/selective_revocation/continuation_replay.py). Shared preparation counts once, and each policy gets its own total for recovery calls. DYC also supplied the rule for picking manual-review cases before scores are available. The [restart test](../tests/test_continuation_score.py) covers an email already in the queue. If the executor declines to send after restarting, that email must stay out of the outbox. The Luna runs remain on the [DYC branch](https://github.com/jiajun-gao/CS546_final_project_Selective_Revocation/tree/b36fd184f350d8081725c60521d0acd8d3a69b6d).

## Offline example

To run the funding task offline, choose a fresh output directory. The second command regrades the saved run and reports model usage.

```sh
uv run --frozen revocation-benchmark --tasks funding --memories rolling --checkpoints send_enqueued --output results/funding-check
uv run --frozen python -m selective_revocation.continuation_replay results/funding-check --usage
```
