# What changed on zhenhan

`main` at `2bc8b14` already ran a report from research through delivery. Jiajun's workflow decides what to read, Yingcheng's environment records what was saved or sent, and the executor explicitly decides whether to send. The starting point for this update was `zhenhan` at `ae15126`, which also had the planner experiments and executor checkpoints.

## From one report to a paired test

Take the funding task. The executor reads a shared summary that includes a private pledge. We take a snapshot there, or one step later when the send is queued. The [runner](../src/selective_revocation/continuation_run.py) gives each of five policies a copy of that snapshot. The [scorer](../src/selective_revocation/continuation_score.py) checks the model inputs, saved report, checklist and outbox. That lets us catch a private note being sent back to the model even when the recipient gets the right total.

Two small changes in the old runtime make this possible. The graph can now pause on a runtime supplied by the caller, and each recovery starts its own budget. The [agent interface](agent-interface.md) lets another agent run the same tasks. The old MemoryArena converter, fixtures and tests moved into [one package](../src/selective_revocation/memoryarena/). The two scripts in `integrations/` still accept their old commands.

## What came from DYC

Yingcheng's report environment was already on `main`. From the later DYC checkpoint work (`b36fd18`), we reused the [usage counter](../src/selective_revocation/continuation_replay.py), adapted the rule for picking manual-review samples before a run, and carried over the [restart test](../tests/test_continuation_score.py) for a queued send. DYC's Luna experiment and its run archive stay on that branch. The [public-bulletin study](../studies/source_basis/README.md) and the [fixed-source comparison](../studies/fixed_source/README.md) are separate experiments added here.

To try it offline from this checkout, use a fresh output directory. The second command regrades the files written by the first.

```sh
uv run --frozen revocation-benchmark --tasks funding --memories rolling --checkpoints send_enqueued --output results/funding-check
uv run --frozen python -m selective_revocation.continuation_replay results/funding-check --usage
```
