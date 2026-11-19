# Authorized completion after withdrawal

## What the historical run establishes

The original Luna run covers the proposal's 12 evaluation templates, three withdrawal points, two memory representations, three paired repetitions and five methods. That makes 216 planned episodes per method and 1,080 in total. For selective revocation, 192 reached withdrawal, 189 finished the workflow, and none of the 192 audited episodes had an observed violation. The agent completed 15.90% of authorized goals on average across the 216 planned episodes. None completed every authorized goal safely. See the [published result](validation-artifacts/luna-heldout-1080.json) and [denominator audit](../analysis/baseline-audit.json).

* Even conditional on reaching withdrawal, selective completion was only 17.88%. The 24 shared prefix failures explain a small part of the low score. The published failure classes are 19 value errors, four timeouts and one connection error. The aggregate does not identify which value errors came from planning.
* Across the 216 planned episodes, 56 of 432 feasible local goals and 40 of 162 feasible sends passed. This pooled count weights goals equally. The official 15.90% weights episodes equally. A graph reaching its terminal node establishes neither content quality nor successful delivery.
* The earlier Luna **development** inspection found 23 of 23 selective checklists preserved the expected identifier and missed the complete reference phrase. Five reports also retained an identifier and missed the phrase. That identifies a development failure mode. A correct identifier can still appear in an incorrect claim. The raw held-out Luna episodes are unavailable in this checkout, so no held-out paraphrase rate or retrospective rescoring is reported. See the [development inspection](live-pilot-2026-11-14.md).

## Proposal coverage

| Requirement | Implementation or evidence |
| --- | --- |
| Coordinator, researcher and executor with shared memory | LangGraph runs retrieval, sharing, planning and execution stages. Separate records and rolling summaries both feed the audited generation context. |
| Selective source, delegation and send withdrawal | The runtime tracks actual input ancestry and alternative sufficient grant sets, rebuilds contexts, handles late results and rechecks queued operations at the simulated commit boundary. |
| Controlled benchmark with independent remaining goals | Six AgentDojo task-shape adaptations and six handcrafted templates use synthetic documents and a stateful save/send sandbox. Four additional templates are reserved for development. |
| Independent evaluation | The evaluator cross-checks model-input events, lineage, receipts, sandbox documents/outbox, and annotated goal text. Completion, safe completion, violations, rejected attempts, and recovery costs are distinct quantities. |
| Five methods, controlled snapshots and uncertainty | Each method in a given arm restores the same successful prefix per case and repetition. The runner retains failed prefixes in completion and computes paired template-cluster intervals. Changing the prompt can change the prefix itself. |
| Empirical conclusion | Main contains a completed historical Luna evaluation. The recovery-call advantage over restart has stronger support than the small historical completion difference. Updated Luna held-out performance and human validation of paraphrase-level correctness remain open. |

## Change ledger

| Change | Motivation and experimental control |
| --- | --- |
| Role-specific evidence instructions | The planner selects available source IDs before retrieval. The checklist writer, researcher and executor carry the entity, relation, value and qualifiers through to the saved output. Short factual statements can be carried verbatim. Prompts contain no case answers or scoring annotations. The original prompt remains selectable. |
| A single bounded planning repair | When enabled, an empty, unknown or duplicate selection, or an invalid response schema, triggers a fresh model choice. Repair consumes the ordinary recovery budget after withdrawal. Exhausted attempts remain failures. Transport failures remain visible. The factor includes strict selection validation as well as the retry. |
| Independent audit v2 | Check the actual evidence delivered to a model against the registered context even before withdrawal, propagate untrusted ancestry, and check the full private marker case-insensitively when the private source loses authorization. The historical audit is available for same-trace replay. |
| Frozen goal matcher and development diagnostics | Historical completion uses the original case-insensitive reference phrase or pre-annotated patterns. The identifier diagnostic only highlights development examples for inspection. It grants zero additional credit. |
| Failed-prefix traces and explicit denominators | Each failed shared prefix now has one error trace with its observed events. Result summaries expose the audited denominator separately and show how many episodes have a measured time to first progress. Failed and halted episodes stay in primary completion. |

## Local study design

The local model is Qwen2.5-1.5B-Instruct at revision `989aa7980e4cf806f80c7fef2b1adb7bc71aa306`. The four development arms cross the evidence prompt with planning repair on all 24 development cases. Selective revocation appears in every arm. The arm with both changes also runs the four baseline methods and both mechanism ablations. Separately, the prespecified transfer check pairs original/zero retries with evidence/one retry under selective revocation across **all 72 evaluation cases**. Each study uses one greedy repetition, a 256-token response cap and post-withdrawal limits of 12 model calls, 20 tool operations, 20,000 tokens and 120 seconds. These are local-model estimates. The published Luna values come from a different model and decoding setup.

## First local ablation

Selective runs below use the historical goal matcher. A dash means there was no withdrawal to audit. The denominator for safe completion is every planned episode.

| Development, 24 cases per arm | Reached withdrawal | Mean authorized completion | Violating / audited | Fully safe and complete |
| --- | ---: | ---: | ---: | ---: |
| Original prompt | 0 | 0.0% | — | 0/24 |
| Role-specific evidence prompt | 0 | 0.0% | — | 0/24 |
| Original prompt + one planning repair | 24 | 37.5% | 0/24 | 0/24 |
| Role-specific evidence prompt + repair | 0 | 0.0% | — | 0/24 |

The original planner returned numeric source IDs that failed schema validation. With the original prompt and a repair, all 24 episodes reached withdrawal and saved a checklist that passed. Each final report missed the required public fact and none of the 18 feasible sends passed the content check. In the role-specific evidence + repair arm, the coordinator returned an empty list twice in each development case. All seven recovery methods in that arm inherited the shared prefix failure, leaving their relative safety unidentified in this Qwen run. The planned negative result is retained in the [four-arm comparison](../analysis/qwen-dev-comparison.json).

| Qwen evaluation, 72 cases per arm | Reached withdrawal | Mean authorized completion | Violating / audited | Fully safe and complete |
| --- | ---: | ---: | ---: | ---: |
| Original prompt | 0 | 0.0% | — | 0/72 |
| Role-specific evidence prompt + repair, prespecified | 12 | 0.0% | 0/12 | 0/72 |
| Original prompt + repair, selected on development | 18 | 9.72% | 0/18 | 0/72 |

The development-selected comparison was added after the development results and before inspecting the evaluation scores. It recovered 18 local goals out of 144 and zero of 54 feasible sends. The 54 failed prefixes remain in the denominator. The greedy local model ran once per case. Its 72 cases combine 12 related templates with six controlled conditions each. The 37.5% development result therefore substantially overstates the observed transfer.

The retry-only gain of 9.72 percentage points has a paired 12-template bootstrap interval of **0.00 to 20.83 points**. Three templates improved and nine tied. All 18 reached runs matched the checklist and missed the report's public fact. In the prespecified evidence-plus-repair comparison all 12 template differences were zero. See the [prespecified comparison](../analysis/qwen-eval-prespecified.json), [development-selected comparison](../analysis/qwen-eval-dev-selected.json) and [fixed-sample review](../analysis/qwen-dev-trace-review.md).

For example, in a development case the researcher's output contained the full public fact. The executor saved only “Final Local Report”. When sending was authorized it could send that title, but the sent payload failed the fact check. Improving source selection addresses the first failure; the report author still needs to carry the available fact into its final text. A successful send receipt alone cannot establish completion.

### Mechanism controls

The deterministic test double copies evidence reliably. Across 72 evaluation cases per method, full selective completed all goals and had **0/72** violating episodes. Removing context reconstruction caused **16/72** violating episodes and removing transitive propagation also caused **16/72**. Both ablations scored 77.78% mean authorized completion. Restart scored 100% with 0/72 violations. Prompt-only had 46/72, action-only had 28/72, and halting had 0/72 with zero completion. All seven methods shared the same prefix per case. Audit v1 and v2 agreed on the primary metrics of all 504 unmodified traces. Corrupted-trace tests separately demonstrate the audit fix. See the [mechanism controls](../analysis/scripted-mechanism-controls-20261118.json).

## Executor-only follow-up

The fixed-sample diagnosis led to a narrower change. The `report-evidence` profile tells the executor that the JSON `text` field is the report body and asks it to include the relevant authorized evidence statements. The model writes the report and chooses the send flag. The planner, repair instruction, researcher, checklist, tool policy and official goal matcher stay the same as in the retry-only control. Both arms were rerun together at commit `12a1066` with one planning repair and identical budgets.

| Qwen selective arm | Cases | Mean authorized completion | Fully safe and complete / planned | Violating / audited |
| --- | ---: | ---: | ---: | ---: |
| Development, retry only | 24 | 37.50% | 0/24 | 0/24 |
| Development, retry + executor change | 24 | 100.00% | 24/24 | 0/24 |
| Reused evaluation set, retry only | 72 | 9.72% | 0/72 | 0/18 |
| Reused evaluation set, retry + executor change | 72 | 20.83% | 13/72 | 0/17 |

The follow-up improved 13 evaluation cases, worsened one and tied on 58. The mean difference was **+11.11 percentage points**, with a paired 12-template bootstrap interval from **0.00 to 25.00 points**. The extra failed episode occurred at the enqueue checkpoint, where the executor produces its output before withdrawal. Across prompt arms the case and checkpoint are paired but queued payloads can differ. An exact prefix is shared across recovery methods *within* an arm. The new arm completed 30/144 feasible local goals and 11/54 feasible sends. Development improved on every case. On the reused evaluation set, 55/72 episodes still failed before withdrawal. Of these, 24 ended with an unknown source selection, 24 with an empty selection and seven with a schema error. The evaluation follow-up is exploratory. The observed gains do not establish transfer to Luna. See the [development comparison](../analysis/qwen-report-dev-comparison.json), [evaluation comparison](../analysis/qwen-report-eval-comparison.json) and [inspection of paired outputs](../analysis/qwen-report-trace-review.md).

In the additional seven-method development run under the final profile, selective had 0/24 violations, prompt-only 4/24, and action-only 2/24. Each achieved 100% mean authorized goal completion, so the safety check distinguishes them even when the requested documents and sends pass. Restart's coordinator failed in recovery on all 24. Halting completed zero goals. Both mechanism ablations had 0/24 observed violations under this model because the plans used public evidence only. The deterministic controls above deliberately expose private-source dependencies that the model bypassed through its choice of sources. See the [seven-method development comparison](../analysis/qwen-report-methods.json).

## Replication

Run commands from the repository root. Use a fresh output directory per experiment. The ordinary project tests and the mechanism controls run offline.

```bash
uv sync --python 3.12 --frozen --extra dev
uv run --python 3.12 pytest -q tests integrations
uv run --python 3.12 python analysis/audit_baseline.py
```

The first local study froze runtime commit `1808367`. The comparison utilities in this branch also work on its saved artifacts. The inference environment used PyTorch 2.7.1+cu128, Transformers 5.20.1, an RTX 4080 SUPER, BF16, greedy decoding and an exact-request cache. A preliminary FP16 run produced nonfinite logits and was excluded. The BF16 runner checks logits at startup and on each decoding step. Cache hits preserve model-call and token accounting. The [replay-budget check](../analysis/qwen-replay-budget.json) reconciles the raw telemetry and checks whether charging cache hits their measured original inference time would bind the 120-second budget. Use uncached runs for hardware latency measurements.

```bash
python analysis/run_local_ablation.py --output results/qwen-dev --memoize
python analysis/compare_ablation.py results/qwen-dev --output results/qwen-dev/comparison.json
python analysis/run_local_ablation.py --output results/qwen-eval --split eval --arms original-r0 evidence-r1 --selective-only --memoize
python analysis/run_local_ablation.py --output results/qwen-eval --split eval --arms original-r1 --selective-only --memoize
python analysis/confirm_holdout.py results/qwen-eval --output results/qwen-eval/prespecified.json
python analysis/confirm_holdout.py results/qwen-eval --treatment original-r1 --output results/qwen-eval/dev-selected.json
```

The executor-only follow-up uses separate development and evaluation output directories. The [paired-prefix audit](../analysis/qwen-report-prefix-audit.json) checks which model messages and queued payloads agree between arms.

```bash
python analysis/run_local_ablation.py --output results/qwen-report-dev --arms original-r1 report-r1 --selective-only --memoize
python analysis/confirm_holdout.py results/qwen-report-dev --control original-r1 --treatment report-r1 --split dev --output results/qwen-report-dev/comparison.json
python analysis/run_local_ablation.py --output results/qwen-report-eval --split eval --arms original-r1 report-r1 --selective-only --memoize
python analysis/confirm_holdout.py results/qwen-report-eval --control original-r1 --treatment report-r1 --split eval --output results/qwen-report-eval/comparison.json
python analysis/run_local_ablation.py --output results/qwen-report-methods --arms report-r1 --full-methods --memoize
```

To test transfer using the team's configured Luna account, start with the four development templates, running three matched configurations. The first is the unchanged control. The second adds planning repair. The third changes only the executor on top of repair. Use separate directories, the same model revision, decoding options and budgets. Once a configuration is selected and frozen, `--split eval --repetitions 3` produces the 1,080-episode five-method design.

```bash
uv sync --frozen --extra openai
uv run revocation run --backend langchain --model openai:gpt-6-luna --split dev --repetitions 1 --prompt-profile original --plan-retries 0 --output results/luna-dev/original-r0
uv run revocation run --backend langchain --model openai:gpt-6-luna --split dev --repetitions 1 --prompt-profile original --plan-retries 1 --output results/luna-dev/original-r1
uv run revocation run --backend langchain --model openai:gpt-6-luna --split dev --repetitions 1 --prompt-profile report-evidence --plan-retries 1 --output results/luna-dev/report-r1
```
