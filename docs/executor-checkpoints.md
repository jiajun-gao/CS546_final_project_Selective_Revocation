# Executor checkpoints for report tasks

Use the native report task pack, including its private source, independent checklist,
withdrawal and goal checks, to test how the existing policies respond at two points in
the executor's work. The optional runner uses the project's LangGraph workflow,
permission runtime, environment and evaluator.

| Checkpoint | Evidence required at the cut | How execution resumes |
| --- | --- | --- |
| `executor_read` | A generated, shared memory derived from the private source carries the annotated private text into the executor's recorded model input. The executor has replied and no action has been enqueued. | Revoke at the native pre-queue gate. The normal recovery policy receives the runtime history, including that reply, and decides the next step. |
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
use the project's configured LangChain provider with `--backend langchain --model
provider:model`. `provider_qualified` requires a qualifying executor call with
provider-reported usage. The restaurant tool supplies the frozen input at task-pack
creation time; report saving and delivery take place in the project's simulated workspace.
