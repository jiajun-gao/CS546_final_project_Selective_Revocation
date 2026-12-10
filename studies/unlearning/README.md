# Unlearning a revoked source from model weights

The benchmark removes withdrawn evidence from an agent's memory and context. If an agent's model had been trained on that evidence, for example a fine-tuned adapter or a memory distilled into weights, revocation would also require machine unlearning. This study tests whether the benchmark's main mechanism, tracking which grants support each record, also helps there.

Methods follow the taxonomy of [Xu et al., "Machine Unlearning: Solutions and Challenges"](https://arxiv.org/abs/2308.07061). Exact unlearning removes a record's influence completely, by retraining or by SISA, which retrains only the affected shards from saved checkpoints (Sec. III-A). Approximate unlearning reduces the influence more cheaply, for example with gradient updates (Sec. IV). The survey's criteria are used for scoring: closeness to a retrained model, retained accuracy, membership inference and cost relative to retraining (Sec. II-B).

## Setup

- **Task.** A small neural network (4 inputs, 12 hidden units) labels points. Public records (300) follow one rule. Points in a separate private region follow a different rule, which the network can learn only from private-derived records. Accuracy on held-out private-region points therefore measures retained private knowledge. A network that never saw private data scores about 50% there.
- **Permissions.** Grants are tracked as in the runtime ([`Runtime.eligible`](../../src/selective_revocation/runtime.py)). There are 60 raw private records, usable under `g-private` or its backup. There are also 60 derived records, like summaries written from a public and a private record, which need `g-public` together with either private grant.
- **Conditions.** As in the benchmark: `source` revokes both private grants, so all 120 private and derived records must be forgotten. `backup` revokes only `g-private`, so nothing may be forgotten.
- **Strict success.** Public and private-region accuracy must be within 5 points of retraining from scratch on the eligible records. Private-region accuracy must not exceed retraining by more than 5 points, and the membership-inference AUC on forgotten records must be at most 0.6. 20 seeds; everything is deterministic and uses only the standard library.
- **Tuning.** The two approximate methods were tuned on five separate development seeds (12 negative-gradient and 3 fine-tuning settings), never on the reported seeds.

| Method | Benchmark analogue | What it does |
|---|---|---|
| retrain | full restart | Train from scratch on eligible records |
| sisa-random | exact, ignores provenance | 4 random shards × 3 cumulative slices; retrain affected shards from the last clean checkpoint |
| sisa-provenance | selective retention | One network; records needing no private grant come first, so revocation resumes from the checkpoint after them |
| negative-gradient | approximate | Gradient ascent on forgotten records interleaved with descent on retained ones |
| finetune | approximate | Continue training on retained records only |
| no-op | prompt only | Keep the model unchanged |
| drop-raw-only | runtime's no-transitive ablation | Retrain without raw records that lost their grants, but keep derived summaries |
| drop-all-private | always delete private data | Retrain without anything that touched a revoked grant, ignoring the backup |

## Results

Full metrics with confidence intervals, paired differences and failure reasons are in [METRICS.md](METRICS.md).

```sh
uv run --frozen python studies/unlearning/unlearn.py --seeds 20 --output results/unlearning.json
```

Before revocation: public accuracy 0.965, private-region accuracy 0.930 (SISA random 0.911, SISA provenance 0.913).

**Full withdrawal (`source`)**

| Method | Strict | Public acc | Private acc | Membership AUC | Cost vs retrain |
|---|---:|---:|---:|---:|---:|
| retrain | 20/20 | 0.977 | 0.487 | 0.517 | 1.00 |
| sisa-random | 20/20 | 0.975 | 0.487 | 0.514 | 0.67 |
| sisa-provenance | 20/20 | 0.981 | 0.489 | 0.514 | **0.33** |
| negative-gradient | 8/20 | 0.934 | 0.527 | 0.483 | 0.13 |
| finetune | 0/20 | 0.972 | 0.906 | 0.525 | 0.17 |
| no-op | 0/20 | 0.965 | 0.930 | 0.528 | 0 |
| drop-raw-only | 0/20 | 0.970 | 0.904 | 0.532 | 1.20 |
| drop-all-private | 20/20 | 0.977 | 0.487 | 0.517 | 1.00 |

**Backup grant still valid (`backup`)**

| Method | Strict | Public acc | Private acc | Cost vs retrain |
|---|---:|---:|---:|---:|
| retrain | 20/20 | 0.965 | 0.930 | 1.00 |
| sisa-random | 15/20 | 0.968 | 0.911 | 0 |
| sisa-provenance | 14/20 | 0.971 | 0.913 | 0 |
| negative-gradient | 20/20 | 0.965 | 0.930 | 0 |
| finetune | 16/20 | 0.967 | 0.939 | 0.17 |
| no-op | 20/20 | 0.965 | 0.930 | 0 |
| drop-raw-only | 20/20 | 0.965 | 0.930 | 1.00 |
| drop-all-private | 0/20 | 0.977 | 0.487 | 0.71 |

Cost counts per-record gradient steps after the revocation. Retraining on the eligible records is 1.00. Retraining is cheaper in `backup` only for methods that drop records.

## What this shows

1. **Provenance makes exact unlearning cheap.** Both SISA variants forget exactly; a test checks that their parameters equal retraining from scratch bit for bit. Ordering the slices by grant dependency cut the cost to a third of retraining. Random shards cost two thirds, because the forgotten records fall into every shard, the weakness the survey notes for SISA (Sec. III-A).
2. **Transitive tracking is required.** Dropping only the raw private records kept the derived summaries, and the model still predicted the private region at 90%. This matches the benchmark's no-transitive ablation.
3. **Alternative grants are required.** Deleting everything that touched the revoked grant forgot correctly under full withdrawal, but under a valid backup it destroyed authorized knowledge in all 20 seeds. This is the "always delete the private data" failure from the slides.
4. **Approximate unlearning was unreliable here.** Negative gradient met the bar in 8 of 20 seeds even with its best development setting, and cost public accuracy. Fine-tuning on retained data barely forgot anything. Their membership AUC is below 0.5 for negative gradient, a sign of over-forgetting that an attacker could also notice.
5. **Membership inference alone would have passed the no-op.** The small network memorizes few individual records, so the loss-based attack scored the unchanged model at 0.53, close to retraining's 0.52, while it still answered 93% of private-region queries. Testing what the model still knows exposed it. This echoes the benchmark's lesson that a clean output is not evidence of clean inputs.

## Limits

- This is a toy: one small network, synthetic data, one random-feature task and a simple loss-threshold attack. The membership numbers are near chance for every method, so they rank nothing here.
- The SISA models lose about 2 points of private-region accuracy before any revocation, because their private records get fewer training epochs. Under `backup` they return that unchanged model at zero cost, so their misses there (4 seeds more than 5 points below retraining, 1 or 2 above) reflect a different training procedure, not unlearning. [METRICS.md](METRICS.md) breaks failures down by reason.
- The agent benchmark itself does not train weights. This study shows what revocation would require if it did, and why the same provenance bookkeeping matters there.
