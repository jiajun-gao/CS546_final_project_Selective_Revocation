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

## Replication

Run commands from the repository root. Use a fresh output directory per experiment. The ordinary project tests and the mechanism controls run offline.

```bash
uv sync --frozen --extra dev
uv run pytest -q tests integrations
uv run python analysis/audit_baseline.py
```

To test transfer using the team's configured Luna account, start with the four development templates. Repeat the command for each combination of `original` / `evidence` and `0` / `1`, using a separate directory. Select a configuration on development, freeze it, then use `--split eval --repetitions 3` for the confirmation run. Keep the model, decoding options and budgets fixed. A new stochastic control on the same provider revision supports a stronger causal comparison than a comparison to the historical aggregate.

```bash
uv sync --frozen --extra openai
uv run revocation run --backend langchain --model openai:gpt-6-luna --split dev --repetitions 1 --prompt-profile evidence --plan-retries 1 --output results/luna-dev/evidence-r1
```
