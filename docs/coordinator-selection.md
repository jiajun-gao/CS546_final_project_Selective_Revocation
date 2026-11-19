# Coordinator source selection

## Experiment design

The control uses the report-evidence executor and one planning repair from the previous study. Two independent changes apply to the coordinator's initial plan and its single repair. The nonempty instruction explains why retrieval needs at least one source. The catalog instruction enumerates the IDs available on that call and asks for exact strings. Neither chooses a source for the model. The runtime validates the returned IDs before reading documents. A bad plan after repair still fails.

Before running, we fixed the primary comparison as selective with both changes versus selective with neither. The two single-change arms isolate each instruction. We also report their interaction. The four arms use the same pinned, greedy Qwen model, task fixture, seed, budgets, report instructions, audit and content matcher. Development covers four templates, three checkpoints and two memory modes (24 cases); evaluation covers 12 templates with the same six conditions (72 cases). Within an arm methods share a prefix. Across arms we pair by case because the intervention can change which documents the model reads before withdrawal.

Primary completion is the mean fraction of remaining authorized goals across all planned cases. We report the count of fully safe and complete episodes, violations per audited withdrawal, private-source exposure, prefix failure causes and recovery costs alongside it. Each case runs once. The evaluation set was used in previous rounds. These paired changes measure behavior on the reused corpus.

## Results and recommended configuration

Use `--prompt-profile report-evidence --plan-retries 1 --plan-policy catalog` to try the improved coordinator. The catalog is generated from the current call's available IDs, including when the agent replans after withdrawal. The planner still chooses the sources. The historical CLI defaults remain available for replication.

| Qwen selective, 72 evaluation cases | Average authorized completion | Fully safe and complete | Violating / audited | Terminal empty / unknown selections | Coordinator calls before withdrawal* |
| --- | ---: | ---: | ---: | ---: | ---: |
| Previous report configuration | 20.83% | 13/72 | 0/17 | 24 / 24 | 144 |
| Explain the nonempty requirement | 16.67% | 12/72 | 0/12 | 0 / 42 | 144 |
| Show the live source ID catalog | **91.67%** | **62/72** | **0/72** | **0 / 0** | **78** |
| Both instructions | 91.67% | 62/72 | 0/72 | 0 / 0 | 126 |

\* Logical coordinator requests during prefix preparation across all 72 planned cases, including retries and failed prefixes. Exact-request cache hits count as calls. There were six first-attempt empty selections with the catalog alone, and all six were repaired. Both instructions produced 54 first-attempt empty selections requiring repair. The previous configuration also had six coordinator schema failures and one executor schema failure; the nonempty-only arm had 18 coordinator schema failures. Neither catalog arm had a failed prefix.

The catalog-only gain was **70.83 percentage points** with a paired 12-template bootstrap 95% interval of **47.22 to 91.67 points**. The prespecified joint treatment had the same case-wise completion as the catalog alone. Both improved 55 cases, tied 17, and worsened none versus control. The catalog arm passed 134/144 local goals and 48/54 feasible sends. Ten episodes still missed at least one output goal after the graph finished. Those cases came from travel-hotel (four), travel-dining (two) and queued-send (four). All four selective arms scored 100% on the 24 development cases. Catalog-only used 24 development planning calls versus 48 for each other arm. [Evaluation results](../analysis/planner-eval.json) · [Development results and seven-method breakdown](../analysis/planner-dev.json)

### What the violation numbers establish

Among the 17 evaluation cases that reached withdrawal under both control and catalog, neither arm had an observed selective violation. The catalog also reached the other 55, again with zero observed violations. Qwen read a private source before withdrawal in five of the control's 17 audited cases and **zero** of the catalog's 72. The stronger completion and broader audit coverage do not establish a lower private-source leak rate.

We therefore repeated the same 72 evaluation cases with a deterministic backend that reads both public and private evidence. All 72 prefixes included a private read in each planner configuration. Both configurations gave the same violating-episode counts: selective 0/72, restart 0/72, prompt-only 46/72, action-only 28/72, no context rebuilding 16/72, and no transitive tracking 16/72. Halt-all had 0/72 violations and zero completion. The seven methods within each arm restored the same snapshot. [Original planner mechanism controls](../analysis/planner-scripted-original.json) · [Catalog mechanism controls](../analysis/planner-scripted-catalog.json)

### Reproduction

The Qwen study used commit `b0c0263`, `Qwen/Qwen2.5-1.5B-Instruct` revision `989aa7980e4cf806f80c7fef2b1adb7bc71aa306`, one greedy repetition and 256 maximum generated tokens per call. Post-withdrawal budgets were 12 model calls, 20 tool operations, 20,000 tokens and 120 seconds. There were 672 development and 288 evaluation episodes. Exact-request caching preserved logical usage. The replay audit matched all 2,161 logical requests to traces and found that charging the original computation time for each replay still stayed within the recovery budget. [Replay audit](../analysis/planner-replay-budget.json)

From the repository root, with the pinned model available to the CUDA Python environment, run the following commands using fresh output directories.

```bash
python analysis/run_local_ablation.py --output results/planner-dev --split dev --arms report-r1 plan-nonempty plan-catalog plan-both --full-methods --memoize
python analysis/run_local_ablation.py --output results/planner-eval --split eval --arms report-r1 plan-nonempty plan-catalog plan-both --selective-only --memoize
python analysis/compare_planner.py results/planner-dev --output results/planner-dev-comparison.json
python analysis/compare_planner.py results/planner-eval --output results/planner-eval-comparison.json
```

**Luna API.** The team's archived run records the requested name `openai:gpt-6-luna` and returned model `gpt-6-luna`. The following PowerShell commands run the workflow locally and send inference requests through the configured provider. Use the team's working `OPENAI_API_KEY`, `REVOCATION_MODEL` and any required endpoint setting in a local `.env` or the shell. The example uses `.env`. This branch's measured improvements are from Qwen. The original Luna aggregate is retained separately. [Archived Luna evaluation](validation-artifacts/luna-heldout-1080.json)

```powershell
$arms = [ordered]@{'report-r1'='original'; 'plan-nonempty'='nonempty'; 'plan-catalog'='catalog'; 'plan-both'='nonempty-catalog'}
foreach ($split in 'dev','eval') {
    $methods = @('selective')
    if ($split -eq 'dev') {
        $methods = @('selective','prompt-only','halt-all','full-restart','action-only','no-context-rebuild','no-transitive')
    }
    foreach ($arm in $arms.GetEnumerator()) {
        uv run --python 3.12 --frozen --extra openai --env-file .env revocation run --backend langchain --split $split --repetitions 1 --methods @methods --prompt-profile report-evidence --plan-retries 1 --plan-policy $arm.Value --output "results/luna-planner-$split/$($arm.Key)"
        if ($LASTEXITCODE) { throw "Arm failed: $($arm.Key)" }
    }
    uv run --python 3.12 --frozen --extra openai python analysis/compare_planner.py "results/luna-planner-$split" --output "results/luna-planner-$split-comparison.json"
}
```
