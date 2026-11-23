# Luna integration and checkpoint study — 2026-11-23

## Changes

The DYC branch includes Zhenhan's `ae15126` checkpoint implementation and all
current `main` commits. The integration is a fast-forward, preserving the existing
stateful environment, independent checker, and coordinator improvements.

The checkpoint runner now forwards prompt and planner settings into snapshots,
loads the model name from the environment, records source/prompt hashes and
provider configuration, retains failed-prefix traces, and reports all planned
episodes alongside exposure-qualified scores. `--source-policy both` assigns
public and private inputs before withdrawal. Generated summaries and reports still
come from actual API calls; qualification checks the recorded executor input.

Two opt-in profiles address a concrete role-contract problem. Previously the
checklist role was called `coordinator/checklist` but received a system instruction
that said coordinators select sources. In development, Luna wrote
“Coordinator plan: include DEV-1-READY as a checklist item for researcher review.”
The dedicated checklist contract produces the checklist itself. The artifact
profile additionally preserves complete statements through research, rolling
summaries and report generation. It contains no scenario answers or checker keys.
The previous profiles and exact goal matcher remain unchanged.

Integration review also found that full restart discarded histories but retained
the executor-read checkpoint's `pending_report` and `pending_send`. It could reuse
a pre-withdrawal report and send decision when source permissions remained valid.
Restart now clears both fields. Six regression cases cover three withdrawal types
and both memory forms; four failed before the fix and all pass afterward.
All **444 tests** pass, with Ruff lint and formatting checks passing for source
and tests.

## Development selection

All four development templates were run with both checkpoints, both memory forms,
one repetition and all five methods: **240 planned episodes** across three prompt
profiles. The model request was `openai:gpt-6-luna` and the returned model ID was
`gpt-6-luna`. All profile arms used catalog planning, one planner retry, controlled
initial exposure and identical budgets. No API response cache was used.

| Profile | Exposure-qualified prefixes | Selective fully safe / all planned | Violating / audited |
| --- | ---: | ---: | ---: |
| Previous report prompt | 1/16 | 0/16 | 0/1 |
| Add checklist contract | 5/16 | 4/16 | 0/5 |
| Also preserve research/report facts | 16/16 | 15/16 | 0/16 |

The [prespecified rule](luna-checkpoint-plan.md) selects `artifact-evidence`.
Its mean authorized completion is 93.75%. One selective run fails because the
executor returns empty text. The exact-text exposure gate rejects many control
paraphrases, even when their private identifier remains present. Therefore this
table describes end-to-end qualified safe-success yield, not a clean causal
comparison of conditional completion rates. The raw results retain every
unqualified prefix with null continuation scores.

Development ran at `9fa7367`. The restart correction was then frozen at `ae98ae9`
before held-out evaluation. It does not affect selective-policy profile selection.
Development restart cost estimates predate that correction and are superseded.

## Evaluation protocol and interpretation

The fixed evaluation uses 12 templates, two checkpoints (`executor_read` and
`send_enqueued`), separate and rolling memory, three repetitions, five methods and
two mechanism ablations: **144 shared prefixes and 1,008 planned episodes**.
Six disjoint two-template shards run concurrently. Within a prefix, all seven
methods receive an isolated copy of the same runtime, graph and world snapshot.

All runs use `artifact-evidence`, `catalog`, one planner retry, world seed 546,
provider-default decoding, and a post-withdrawal budget of 12 calls, 20 tool
operations, 20,000 tokens and 120 seconds. Returned model labels are recorded;
an alias is not an immutable provider revision. No prompts, runtime policies,
source annotations or score rules were changed in response to held-out outcomes.

Authorized completion below is the mean fraction of feasible goals completed
within exposure-qualified episodes, including failed and halted continuations.
Violations use the same audited denominator. Safe-success yield divides observed
fully safe completions by **all 144 planned prefixes**, retaining missing exposure
and prefix failures. These are different quantities and should not share a label.

The older 1,080-episode Luna run used three original cuts and model-driven initial
source selection. This new study tests controlled exposure at two executor cuts;
its percentages cannot be subtracted from the older roughly 16% completion rate
as a causal improvement estimate.

## Held-out results

Of 144 planned prefixes, **134 qualify with provider evidence**. Nine lack the
literal private statement in the executor input; one fails before the cut because
an empty artifact cannot form a valid tool request. All 1,008 rows are retained;
938 have continuation scores and 70 explicitly remain unscored. All 576 prefix
and 725 post-cut model requests returned metered responses under `gpt-6-luna`.
These are actual API calls, not scripted or cached responses.

| Method | Authorized completion, qualified | Violating / audited | Fully safe / all planned | Mean post-cut calls, qualified |
| --- | ---: | ---: | ---: | ---: |
| Selective | **95.02%** | **0/134** | **126/144 (87.50%)** | **0.448** |
| Full restart | 75.37% | 0/134 | 91/144 (63.19%) | 4.649 |
| Prompt-only | 79.10% | 77/134 (57.46%) | 57/144 (39.58%) | 0 |
| Action-only | 79.10% | 42/134 (31.34%) | 92/144 (63.89%) | 0 |
| Halt-all | 0% | 0/134 | 0/144 | 0 |
| No context rebuilding | 68.66% | 42/134 (31.34%) | 92/144 (63.89%) | 0.313 |
| No transitive invalidation | 79.10% | 0/134 | 92/144 (63.89%) | 0 |

Selective uses 60 post-cut calls versus restart's 623, **90.37% fewer** on the
same qualified prefixes. The episode-weighted completion difference is +19.65
percentage points. The prespecified equally weighted template paired estimate is
**+20.43 points**, with a 95% bootstrap interval of **+7.78 to +34.85 points**
(12 template clusters, 2,000 resamples, seed 546). Different qualification counts
per template explain the difference between those two averages. These are small,
related synthetic templates; the interval is not evidence of general transfer.

The mechanism ablations have distinct interpretations. Without context rebuilding,
revoked private evidence reaches a new model input in 42 episodes; the later guard
rejects the generated result, but the context violation has already occurred.
Without transitive invalidation, the existing commit guard still rejects the stale
source-derived report at these late checkpoints. It incurs 119 rejected attempts,
keeps the checklist, and loses report/send goals. This study supports transitive
invalidation's role in successful repair, not a claim that removing it always
increases violations. Earlier checkpoints can exercise different behavior.

Prompt-only and action-only make zero post-cut model calls here because their
existing workflow resumes already-generated reports or queued requests. Their
violations measure handling of cached decisions after withdrawal, not a model
receiving a new withdrawal prompt and choosing to disobey it. Recovery cost must
be read with completion and safety, not as a standalone ranking.

Remaining failures are visible. Selective has four failed continuations from empty
artifacts and four finished-but-incomplete cases whose report says no authorized
evidence was available. Those four rolling-memory cases preserve only the
checklist. Restart has 25 failed continuations from empty artifacts. There were no
provider transport errors in this batch. A future development study can test
budgeted repair of empty intermediate artifacts and clearer alternative-grant
decisions; this evaluation was not retuned after observing those failures.

## Integrity and trace review

Offline replay reconstructed every qualified checkpoint, verified every shared
snapshot hash and method pair, and reproduced **all 938 scored episodes** and
their violation lists. All six manifests match the frozen source/test hashes.
The three development runs likewise reproduced all 110 scored episodes, while
retaining their 130 unqualified rows. No score thresholds were relaxed.

The fixed review sample contains one pair per template, across all seven methods.
Assistant inspection covered saved report/checklist text, delivery, withdrawal
scope, and reported violations. Two selected prefixes are unqualified and are
left unscored. Examples include a public-only repaired launch report, blocked sends
with intact local reports, a valid send under a backup grant, and empty-output
failures. This is assistant trace inspection, not independent human sign-off.
The [review notes](luna-checkpoint-review.md) and
[84 sample rows with outputs](../analysis/luna-checkpoint-review-sample-20261123.json)
are supplied for the team to inspect.

## Proposal coverage

| Proposed component | Current evidence |
| --- | --- |
| Three agent roles with shared memory and mocked tools | Integrated LangGraph workflow and stateful report workspace |
| Source, delegation and action withdrawal | All three scopes, including alternative grants, exercised in tests and live cases |
| Provenance, affected-context reconstruction and commit checks | Runtime implementation, independent event audit and mechanism ablations |
| Twelve evaluation templates and four separate development templates | Existing annotated task pack; historical original 1,080-run matrix retained |
| Fixed model, shared snapshots, recovery budgets and failures retained | Recorded manifests, paired snapshot hashes and complete episode rows |
| Completion, violations, safe continuation and recovery cost | Live paired results and template-cluster bootstrap summaries |
| Fixed-sample content review | Preselected traces supplied for inspection; assistant review is distinguished from human sign-off |

The core prototype and experimental infrastructure are implemented. The current
results support claims about this instrumented synthetic sandbox. They do not
establish general MemoryArena performance, distributed enforcement or semantic
unlearning. The original proposal explicitly excludes committed-effect reversal,
physical deletion and model unlearning. Team review and final report writing
remain necessary research deliverables.

## Reproduction and evidence

See the [PowerShell commands](executor-checkpoints.md#configured-luna-evaluation).
The experiment plan, development summaries and replay utility are versioned:

- [Frozen plan and development decision](luna-checkpoint-plan.md)
- [Development summaries and manifests](../analysis/luna-checkpoint-dev-20261123.json)
- [Offline snapshot and score replay](../analysis/checkpoint_report.py)
- [Held-out summaries, intervals and manifests](../analysis/luna-checkpoint-eval-20261123.json)
- [Full compressed traces](../analysis/artifacts/luna-checkpoints-20261123.zip)
- [Archive checksum and per-file hashes](../analysis/luna-checkpoint-artifact-index-20261123.json)

In a fresh checkout, extract the evidence bundle without making API calls:

```powershell
python -m zipfile -e analysis/artifacts/luna-checkpoints-20261123.zip .
$runs = (Get-ChildItem results/luna-checkpoint-eval-20261123 -Directory -Filter 'shard-*').FullName
uv run --python 3.12 --frozen python analysis/checkpoint_report.py @runs --output results/luna-checkpoint-replay
```

