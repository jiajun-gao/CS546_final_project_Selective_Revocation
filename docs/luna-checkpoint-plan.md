# Luna checkpoint experiment plan

This plan freezes the experiment before the new API calls. Zhenhan's executor
checkpoint implementation is integrated at `ae15126`. The existing exact-text
goal matcher and audit v2 stay unchanged. Changes target generation rather than
scoring. Original experiment results remain intact.

## Development selection

Compare three profiles on all four development templates, both native checkpoints
(`executor_read`, `send_enqueued`), both memory representations, one repetition,
and all five policies. That is 16 paired prefixes and 80 planned episodes per
profile. Use the same dataset, world seed 546, catalog planner, one planner retry,
and budgets of 12 model calls, 20 tool operations, 20,000 tokens and 120 seconds.

| Profile | Change relative to previous profile |
| --- | --- |
| `report-evidence` | Existing report-only prompt, control |
| `checklist-evidence` | A dedicated checklist contract replaces the ambiguous coordinator role |
| `artifact-evidence` | Research and report stages preserve factual statements and rolling-summary content |

Use `--source-policy both` for every arm. This explicitly assigns public and private
sources before withdrawal, bypassing the initial source-selection call. It is a
controlled exposure experiment, not an estimate of spontaneous source selection.
Post-withdrawal planning remains model-driven. Prefixes must independently qualify
from recorded executor inputs and, at the send checkpoint, an explicit model send
decision bound to a pending request. Exposure qualification remains conservative
and literal. All failures and unqualified prefixes stay in the planned denominator.

Select the profile with the highest selective-policy observed safe-success yield
across all planned prefixes (unqualified and failed prefixes contribute zero to
this yield, not an invented continuation score). Break ties using qualified
authorized-goal completion, then exposure qualification, then the smaller change.
Keep temperature/seed provider defaults. Report the model alias and returned model
IDs; alias labels alone cannot establish provider implementation details.

## Held-out confirmation

Freeze the chosen profile before running the 12 evaluation templates. Use both
checkpoints and representations, three repetitions and all five methods plus
`no-context-rebuild` and `no-transitive`. This produces 144 paired prefixes and
1,008 planned episodes. All seven methods resume isolated copies of the same
snapshot within each pair. These are mechanism ablations on common prefixes;
development profile arms have separately generated prefixes.

Report authorized-goal completion, strict safe continuation, violation counts,
post-withdrawal model calls, qualification and failure counts. Report paired
selective-minus-restart differences and cluster uncertainty by template. The
previous 1,080-episode Luna run used different checkpoints and source selection,
so a numerical comparison with it is descriptive, not a causal improvement claim.

Review the preselected one-pair-per-template sample, without changing scores.
Exact-text matching can reject faithful paraphrases and can accept text embedded
inside a plan. Diagnose both limitations separately; no post-hoc fuzzy scoring.
These synthetic report-workspace tasks do not establish general MemoryArena
performance or a safety guarantee.
