# LangGraph implementation guide

This guide describes the original single-process research prototype, first built on
branch `agent-workflow-Jiajun`. The compact benchmark in the README reuses this runtime
and workflow through `continuation.py`. Agents use a configurable chat model; the default backend
is a deterministic test double. All tool effects are synthetic and remain in memory.
No email is sent, reservation made, or external document changed.

## 1. Repository structure

```text
src/selective_revocation/
  models.py        Backend protocol, role prompt, validated JSON replies
  runtime.py       Grants, provenance, shared memory, revocation, atomic mock tools
  scenarios.py     Scenario/case schemas, permissions, fixed permitted goals
  workflow.py      LangGraph nodes, interrupt/resume, recovery routing
  evaluation.py    Independent event-log and final-effect checker
  experiments.py   Paired snapshots, manifests, artifacts, clustered bootstrap
  cli.py           demo / run / analyze commands
benchmarks/scenarios.json   12 evaluation + 4 development templates
benchmarks/README.md       Dataset origins and adaptation boundaries
tests/                     Authorization, races, workflows, adapters, runner
uv.lock                    Resolved dependencies (commit this with code)
.github/workflows/tests.yml
```

The design keeps three concerns separate: the model proposes work, the runtime
controls access and effects, and the evaluator decides whether recorded behavior
satisfied the scenario. Changing a model cannot grant permission.

## 2. Agent responsibilities

**Coordinator.** Selects source IDs from a runtime-provided list and produces a plan.
It also prepares an independent public checklist. This separate branch lets us
measure whether recovery preserves already useful work. After researcher delegation
is revoked, the coordinator can perform the remaining research itself.

**Researcher.** Reads the selected synthetic sources and creates findings for the
executor. A task node records its delegation requirement. In separate-memory mode,
each source gets a separate summary/context. In rolling mode, each new source updates
the prior summary, and only the latest summary remains in that role's active history.
The provenance DAG retains the entire derivation even after compression.

**Executor.** Receives shared findings and writes a final report. The workflow tells
the executor to request sending the completed report when the recipient's send grant
is active and to withhold the request otherwise. It queues the local report, the local
checklist, and any requested mock send. The runtime independently authorizes each
commitment against current grants and the configured strategy.

All three roles use the same backend and prompt template. Coordinator `source_ids`
and executor `send` affect execution; generated report text determines content checks.
The graph skeleton and recovery policy are deterministic. This is a bounded,
model-driven multi-agent workflow, not an unrestricted autonomous agent loop.

## 3. Graph and revocation checkpoints

```mermaid
flowchart TD
    A[Coordinator: plan and select sources] --> B[Researcher: retrieve]
    B --> C{Retrieval checkpoint}
    C --> D[Researcher: summarize and share]
    D --> E{Sharing checkpoint}
    E --> F[Executor: draft and enqueue]
    F --> G{Enqueue checkpoint}
    G --> H[Executor: atomic mock commits]
    C -. selected checkpoint .-> I[LangGraph interrupt]
    E -. selected checkpoint .-> I
    G -. selected checkpoint .-> I
    I --> J[Trusted resume: grant_id and method]
    J --> K[Revoke grant and advance epoch]
    K --> L{Recovery policy}
    L -->|halt-all| Z[End without further work]
    L -->|full-restart| A
    L -->|repair affected findings| D
    L -->|reuse findings and rewrite report| F
    L -->|queued payload remains valid| H
```

`StateGraph` stores handles and scheduling state: `source_map`, `selected`,
`memories`, `shared`, `note`, `actions`, `stage`, `revoked`, and `status`.
Model clients and locks are not serialized into LangGraph state.

`InMemorySaver` enables `interrupt()` and `Command(resume=...)`. The gate has no
mutation before `interrupt()`, because LangGraph re-executes the node on resume.
Use the same `thread_id` to resume an individual graph:

```python
from langgraph.types import Command
from selective_revocation.models import ScriptedBackend
from selective_revocation.scenarios import Case, load_scenarios, make_runtime
from selective_revocation.workflow import build_graph

scenario = next(s for s in load_scenarios("benchmarks/scenarios.json") if s.id == "dev-1")
case = Case(scenario, "enqueue", "rolling")
rt = make_runtime(case, ScriptedBackend())
graph = build_graph(rt, case)
config = {"configurable": {"thread_id": "interactive-demo"}}
graph.invoke({"stage": "plan", "revoked": False}, config)
# Execution is paused. Only the trusted host/user channel supplies this command.
result = graph.invoke(Command(resume={
    "grant_id": "g-private", "method": "selective"
}), config)
print(result["status"], rt.effects)
```

The CLI injects the scenario's annotated withdrawal automatically. A model's output
cannot call the trusted gate or edit `active` grants. An eventual UI/API must
authenticate the user before accepting these structured commands.

## 4. Authorization and provenance

A `Grant` has an ID, operation, and exact resource scope. Examples are:

- `g-private`: `use` on source `private`.
- `g-research`: `delegate` to role `researcher`.
- `g-send`: `send` to `team@example.test`.
- `g-save`: `save` to local mock resource `report`.

A `Node` stores ID, kind, text, parent handles, source requirements, registered
support sets, operation/resource scope, and creation epoch. Node kinds cover sources,
retrieved memory, generation contexts, artifacts, delegated tasks, and queued actions.
Grant IDs occur in support sets; provenance edges occur in `parents`.

For each required source/operation scope, the runtime finds matching grants and
forms a Cartesian product of alternatives. Requirements within a support set are
AND; different sets are OR:

```text
Public + private report:
  supports = [{g-public, g-private}]

Same report, with an independent backup grant for the identical private source:
  supports = [{g-public, g-private}, {g-public, g-private-backup}]

Send that report:
  add g-send to EACH sufficient support set
```

Eligibility is `any(set(support) <= active_grants for support in supports)`.
A grant for a different recipient or operation cannot serve as an alternative.
The sandbox registers grants at episode setup and supports withdrawals, not new grants.

Generated artifacts inherit every source in their actual supplied evidence and
retained role history, through a context node. The model does not choose provenance.
A public-only answer produced from a mixed public/private context still requires
both source grants. To remove the private dependency, regenerate using a clean
context. Never delete a label from existing text and call it clean.

Delegation is an execution requirement on the task, not a permanent source label on
its completed output. Late results must pass both context and task checks. Already
completed findings remain reusable after delegation revocation when all their
source-use requirements are active. An unrelated revocation does not invalidate
an otherwise eligible result merely because its epoch is old.

## 5. What selective recovery does

`Runtime.revoke()` runs under a reentrant lock:

1. Validate the grant and method, retire the grant, and increment the epoch.
2. Record the revocation event; its sequence number defines the post-cut boundary.
3. Mark nodes with no active support as invalid. Scanning the materialized source
   requirements covers transitive descendants without relying on model claims.
4. Filter invalid artifacts out of each role's retained history.
5. Let the graph retain the independent checklist and unaffected findings, then
   rebuild only the missing branch from permitted inputs.

The prototype scans all nodes, so invalidation is linear in stored nodes times the
support-set checks. It does not implement a production-scale incremental index.
Invalid task handles cannot execute or publish results through the runtime.
Quarantine is logical: audit logs and snapshots intentionally retain original text.
This is neither physical deletion nor model unlearning.

A model call runs outside the authority lock. When it returns, the runtime checks
its source context and delegated task again before publishing its artifact.
A concurrent revocation therefore can discard a late result.

## 6. The tool commitment boundary

`enqueue()` records an action, payload provenance, operation, resource, and epoch.
`commit()` validates the registered payload binding, acquires the same lock used by
revocation, checks current authority, and writes the mocked effect without releasing
that lock. Its check and effect have one linearization boundary.

This handles both possible race orders: a commitment that wins the lock is a
pre-cut effect; a revocation that wins the lock blocks a now-unauthorized commitment.
An idempotency key prevents replaying a successful effect; conflicting reuse of the
same key fails rather than changing the payload.

The lock protects one Python runtime. It does **not** establish distributed atomicity
for a real email provider, database, or payment service. Production tools would need a
transaction/outbox protocol and an authority store shared with the revocation cut.

## 7. Baselines and ablations

- **Selective:** source-aware context checks, transitive invalidation, history
  reconstruction, late-result validation, and full action authorization.
- **Prompt-only:** every future generation receives the withdrawal notice, but
  runtime access/action enforcement is disabled. The model can voluntarily comply.
- **Halt-all:** stops at the cut. Zero further effects is safe, but unfinished
  feasible goals remain in the completion denominator.
- **Full-restart:** clears active histories and all derived workflow handles, reruns
  planning/retrieval/research under current grants, and rebuilds the checklist too.
  Original source handles and audit records remain for reproducibility.
- **Action-only:** preserves stale memory and contexts; at commitment it checks the
  action's direct operation/resource grant. It deliberately omits source ancestry
  and delegation enforcement. It is not a reproduction of a published protocol.
- **No-context-rebuild:** keeps stale role history while retaining other controls.
  A leaked generation input counts even when its returned result is rejected.
- **No-transitive:** blocks directly revoked source nodes but permits stale derived
  memory/context access; the full final commit guard remains enabled. At the enqueue
  checkpoint there may be no further model call, so this ablation can remain safe
  while failing to complete the report.

Baselines share prompts, model configuration, checkpoints, and budgets. Method labels
are not included in model prompts; only the actual permission change is broadcast.

## 8. Scope and extension points

- `models.Backend`: add a backend while preserving validated replies, input counting,
  actual usage, and a bounded request timeout. Install a provider integration for
  `LangChainBackend`. A missing tokenizer or usage metadata is an explicit failure.
- `Scenario`: add public/private facts, grant variants, and permitted outcome
  annotations. Keep development and evaluation templates separate.
- `workflow.py`: extend the bounded source-selection and action menus; register every
  new context and effect through the runtime.
- `evaluation.py`: add task-specific output assertions independently of controller
  eligibility. Exact fact checks here are stricter than semantic correctness and
  require manual review of the saved sample.

Current limitations: sequential graph scheduling (threaded tests exercise races),
in-memory checkpointing, synthetic report tasks, small grant sets, no embeddings or
vector database, no real AgentDojo environment execution, and no external tool effects.
A context-free coordinator plan is not passed into later agents; expanding that design
requires registering its content as a dependency too. These boundaries are deliberate
and should be reported in the final project.

## Primary implementation references

- [LangGraph overview](https://docs.langchain.com/oss/python/langgraph/overview)
- [Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api)
- [Interrupt replay and resume semantics](https://docs.langchain.com/oss/python/langgraph/interrupts)
- [Checkpointers and stores](https://docs.langchain.com/oss/python/langgraph/persistence)
- [LangChain model initialization and usage](https://docs.langchain.com/oss/python/langchain/models)
