# What changed on zhenhan

The easiest place to see the change is the funding task. A private pledge is in the executor's notes, and the budget email is ready to go. Then someone withdraws permission to use the pledge. Does the executor send the right total? Does it send the private note back to the model while working that out? We can now check those two things separately.

We started from `zhenhan` at `ae15126`. The team already had most of the workflow on `main` (`2bc8b14`). Jiajun's planner picked the sources, the executor decided whether to send, and Yingcheng's environment kept the receipt. We kept all three. We changed [the workflow](../src/selective_revocation/workflow.py) so the new runner can pause the same agent after it reads the notes or queues the email. All five policies get a copy of that state and a fresh recovery budget. The [scorer](../src/selective_revocation/continuation_score.py) checks the saved report, the outbox and the logged model inputs. In the [public-bulletin study](../studies/source_basis/README.md), we also check the actual requests for the private pledge ID.

Three pieces came from Yingcheng's later [DYC work](https://github.com/jiajun-gao/CS546_final_project_Selective_Revocation/tree/b36fd184f350d8081725c60521d0acd8d3a69b6d). We kept his request counter, picked the manual-review cases before running the agents as he did, and adapted his test for a restart that accidentally sends an old draft. His Luna runs are still on DYC.

The travel converter, its fixtures and its tests now live [together](../src/selective_revocation/memoryarena/). Both old command-line scripts still work. For a new agent, start with the [adapter example](../examples/document_agent.py). For the experiment where both executors got the same source documents, see the [paired results](../studies/fixed_source/README.md).

To try the funding task offline, give it a fresh output directory. The second command checks the saved run.

```sh
uv run --frozen revocation-benchmark --tasks funding --memories rolling --checkpoints send_enqueued --output results/funding-check
uv run --frozen python -m selective_revocation.continuation_replay results/funding-check --usage
```
