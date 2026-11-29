# What changed on zhenhan

In the funding task, the executor has already read a private pledge when the user revokes permission to use the note. Suppose the executor then gets the total right. From the email alone, we still can't tell whether the private note went back to the model. That's why the [public-bulletin experiment](../studies/source_basis/README.md) checks the outgoing model request as well as the delivered report.

We started from `zhenhan` at `ae15126`. On `main` (`2bc8b14`), Jiajun's planner could already pick the documents, the executor could decide to send, and Yingcheng's environment kept the delivery receipt. We kept that workflow. The [runner](../src/selective_revocation/continuation_run.py) now takes a copy after the executor reads the notes or after the email enters the queue. Each of the five policies resumes from that copy with the same budget. An [external agent](../examples/document_agent.py) can use the same tasks and scorer.

We took three things from [DYC](https://github.com/jiajun-gao/CS546_final_project_Selective_Revocation/tree/b36fd184f350d8081725c60521d0acd8d3a69b6d). We use Yingcheng's counter when we tally model calls. Each run pays for the shared preparation once. His sampling rule picks cases for manual review before we see any scores. His restart test gave us a case worth keeping. When the new executor declines to send, the old queued email must never reach the outbox. The Luna runs are still on DYC.

The [MemoryArena folder](../src/selective_revocation/memoryarena/) now holds the converter, fixtures and tests that used to be spread across the repo. Both old tool commands still work. The latest [paired experiment](../studies/fixed_source/README.md) uses our funding and procurement tasks. Both sides get the same documents, so we can see what reusing the summary buys us.

To try one funding run offline, use a fresh output directory. The second command checks the saved run.

```sh
uv run --frozen revocation-benchmark --tasks funding --memories rolling --checkpoints send_enqueued --output results/funding-check
uv run --frozen python -m selective_revocation.continuation_replay results/funding-check --usage
```
