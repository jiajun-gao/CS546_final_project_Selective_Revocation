# What changed on `zhenhan`

## From `main` to the paired benchmark

On [main at `2bc8b14`](https://github.com/jiajun-gao/CS546_final_project_Selective_Revocation/tree/2bc8b149afd03b26188b0c5005df27b5ba22f74d), Jiajun's planner selected sources, the executor explicitly decided whether to send, and Yingcheng's workspace recorded the delivery. The compact benchmark uses that workflow. The [runner](../src/selective_revocation/continuation_run.py) saves a checkpoint after the executor reads the shared notes or after the email enters the queue. Five policies resume from copies of that state. Each gets the same budget.

The funding task shows why the [scorer](../src/selective_revocation/continuation_score.py) checks more than the outbox. A public bulletin can confirm the same amount as a withdrawn private pledge. The email can reach its recipient with the correct total even though the old private note went back to the model. The [public-bulletin study](../studies/source_basis/README.md) checks the recorded requests for that case. A [separate experiment](../studies/fixed_source/README.md) measures what it costs to rebuild a summary when both executors receive the same authorized documents.

## What came from DYC

Yingcheng's report environment was already part of main. The [usage report](../src/selective_revocation/continuation_replay.py) also uses his later request counter. Shared preparation counts once, and recovery calls are reported per policy. DYC supplied the rule for selecting manual-review cases before scoring and the idea for the [queued-send regression test](../tests/test_continuation_score.py). When the new executor declines to send after restarting, the old queued email must stay out of the outbox. The Luna study remains on [DYC's branch](https://github.com/jiajun-gao/CS546_final_project_Selective_Revocation/tree/b36fd184f350d8081725c60521d0acd8d3a69b6d).

## What was removed

The [previous working tree at `4a2ed16`](https://github.com/jiajun-gao/CS546_final_project_Selective_Revocation/tree/4a2ed16) also carried the earlier `analysis/` runners, the `src/revocation_bench/` pilot, and a parallel set of checkpoint modules and tests. The compact tree drops those older implementations. The two executor checkpoints used by this benchmark now live in [`continuation.py`](../src/selective_revocation/continuation.py). The original travel tool commands still point to the [MemoryArena package](../src/selective_revocation/memoryarena/README.md).
