# Executor checkpoints for report tasks

Use the native report task pack, including its private source, independent checklist,
withdrawal and goal checks, to test how the existing policies respond at two points in
the executor's work. The optional runner uses the project's LangGraph workflow,
permission runtime, environment and evaluator.

| Checkpoint | Evidence required at the cut | How execution resumes |
| --- | --- | --- |
| `executor_read` | A generated, shared memory derived from the private source carries the annotated private text into the executor's recorded model input. The executor has replied and no action has been enqueued. | Resume at the native executor-read gate. The selected policy can reuse a still-eligible report or regenerate it after withdrawal. |
| `send_enqueued` | The same exposure, an explicit send decision, and a still-pending native send request with the corresponding report body. | Resume from the native enqueue gate. The policy handles the queued action under the updated permissions. |

### Run the Stockton restaurant task

Generate the existing task pack once using the [MemoryArena pilot instructions](../integrations/README.md#用真实工具观察跑撤权-pilot).
From the repository root, point the optional runner at that same file.

```sh
uv run python -m selective_revocation.checkpoints --dataset results/memoryarena-tool/taskpack.json --templates memoryarena-stockton-restaurant --output results/stockton-executor-checkpoints
```

The default run prepares four snapshots (two checkpoints and two memory representations)
and evaluates the five native policies on copies of their respective snapshot.
Use `--methods selective` to run one policy, or `--checkpoints send_enqueued` to select
one cut. Other native task packs use the same command with their own dataset path and
template IDs.

### Read the results

`snapshots/*.evidence.json` records the executor context, the matching shared memory and,
for the send cut, the queued action ID. The private-text check ignores casing and
whitespace differences. A paraphrase that drops the literal annotated text can leave
a prefix unqualified. A missing send field cannot establish an explicit send decision.

`metrics.jsonl` includes every planned policy run. Unqualified prefixes and failed
prefixes have separate statuses and null continuation scores. `summary.json` reports
their counts alongside the native evaluator's scores for qualified runs. The snapshot
hash in each row identifies the prefix shared by its paired policies.

The default scripted backend tests the checkpoint mechanics. For live model evidence,
use the project's configured LangChain provider with `--backend langchain --model provider:model`. `provider_qualified` requires a qualifying executor call with
provider-reported usage. The restaurant tool supplies the frozen input at task-pack
creation time; report saving and delivery take place in the project's simulated workspace.

### Configured Luna evaluation

The runner accepts the same `--prompt-profile`, `--plan-policy` and `--plan-retries`
settings as the ordinary experiment runner. `--model` defaults to
`REVOCATION_MODEL`. Load the private `.env` explicitly with uv. On PowerShell,
this single-line command runs the development matrix with the selected profile:

```powershell
uv run --python 3.12 --frozen --extra openai --env-file .env python -m selective_revocation.checkpoints --backend langchain --split dev --prompt-profile artifact-evidence --plan-policy catalog --plan-retries 1 --source-policy both --output results/luna-checkpoint-dev-new
```

For the held-out five methods and two mechanism ablations, use:

```powershell
uv run --python 3.12 --frozen --extra openai --env-file .env python -m selective_revocation.checkpoints --backend langchain --split eval --repetitions 3 --prompt-profile artifact-evidence --plan-policy catalog --plan-retries 1 --source-policy both --methods selective prompt-only halt-all full-restart action-only no-context-rebuild no-transitive --output results/luna-checkpoint-eval-new
```

The full command plans 1,008 episodes on 144 shared prefixes. API calls incur
provider charges. Default post-withdrawal budgets are 12 model calls, 20 tool
operations, 20,000 input/output tokens and 120 seconds per episode. Override them
with `--model-calls`, `--tool-operations`, `--tokens` and `--timeout`.

`--source-policy both` assigns both public and private inputs before withdrawal;
it does not fabricate a coordinator decision or any generated text. This tests
recovery under controlled exposure. The default `--source-policy model` preserves
model-driven initial selection. Exposure still has to pass the independent
checkpoint evidence check. Unqualified prefixes remain in the planned denominator
with null continuation scores. `summary.json` additionally reports observed safe
successes divided by all planned episodes, so missing exposure cannot inflate
the experiment's overall yield.

Manifests record the prompt specification and hash, source/test hashes, dataset,
effective scenario definitions, packages, budgets and runtime options. Prefix
failures retain partial event traces. Replay scores and verify paired snapshots
offline with:

```powershell
uv run --python 3.12 --frozen python analysis/checkpoint_report.py results/luna-checkpoint-eval-new --output results/luna-checkpoint-eval-new/analysis
```

The report utility also accepts several disjoint shard directories before
`--output`. It rejects duplicate case/method/repetition rows and inconsistent
configurations. The [frozen experiment plan](luna-checkpoint-plan.md) records the
development decision, qualification caveats and restart correction.
