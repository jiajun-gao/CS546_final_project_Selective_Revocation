# Environment branch comparison and team handoff

Reviewed on 2026-11-08. The two environment efforts have limited overlap in provenance
and permission checking, and complementary main responsibilities. The shared workflow
and revocation implementation belongs to the earlier `agent-workflow-Jiajun` work;
neither environment branch should claim that shared baseline as newly implemented.

## Reviewed revisions

| Branch | Revision | Observed contents |
|---|---|---|
| `agent-workflow-Jiajun` | `fac0b0ee515b9372ed26a0ce9871d0deb933d59b` | Shared workflow, runtime and original evaluator |
| `codex/memoryarena-tool-adapter` | `fd6a85406ae20fe9bf13dbeb888806d535f8c47d` | Three added files under `integrations/` |
| `test-environment` | `f9b392f78fa0f815df4e8d560ad65f46e8955667` | Identical to `main` at review time; no additional environment code |
| `codex/task-environment-stateful` | This branch, based on `fac0b0e` | Stateful report sandbox, workflow integration, state oracle and offline input conversion |

The adapter head's author and committer timestamps are 2026-11-07 00:16:04 at UTC−06.
The old environment branch points to a commit dated 2026-10-06. These are commit
timestamps; they do not establish when a branch was created or pushed to GitHub.

## Functional comparison

| Capability | Teammate's MemoryArena adapter | This stateful environment branch |
|---|---|---|
| Actual official tool execution | Calls `RestaurantSearch.run(city=...)` and `AccommodationSearch.run(city=...)` from a pinned upstream checkout | No official tools; deterministic report tools |
| Input | Official tool code and local CSV databases, with pandas | Synthetic report corpus, or an annotated local travel-input JSON export |
| Output | A Runtime memory node ID with tool/city source scope | Saved documents, simulated outbox, receipts and independently scored episodes |
| Authority boundary | Reuses runtime checks before tool execution and before accepting results | Binds queued requests, checks current authority and commits local effects under one lock |
| State and replay | Result nodes belong to runtime; adapter is not an environment snapshot | Full world snapshots, isolated clones, idempotent effects and retained pre-cut outcomes |
| Workflow connection | Standalone read-tool bridge; original graph does not invoke it | Existing report graph connected end to end |
| Task evaluation | No full task scorer | Independent authorization audit plus report-state oracle |
| Official multi-session MemoryArena benchmark | Not implemented | Not implemented; optional data converter flattens inputs into report tasks |

The remote branch changes no existing runtime, workflow, evaluator or scenario file.
Its three added paths do not collide with this branch's changed paths. That reduces
textual merge risk; it does not establish runtime protocol compatibility.

Sources: [adapter implementation](https://github.com/jiajun-gao/CS546_final_project_Selective_Revocation/blob/fd6a85406ae20fe9bf13dbeb888806d535f8c47d/integrations/memoryarena_adapter.py),
[adapter scope and commands](https://github.com/jiajun-gao/CS546_final_project_Selective_Revocation/blob/fd6a85406ae20fe9bf13dbeb888806d535f8c47d/integrations/README.md).

## Integration work still needed

1. **Unify the read-event protocol.** The adapter emits `environment_read` with
   `tool`, `source`, and `observation`; this branch's evaluator expects `source_node`
   and `observations`. Directly passing adapter logs into the report evaluator
   currently raises `KeyError`. Use a common versioned observation/event schema.
2. **Define travel query scopes and goals independently.** The adapter uses resources
   such as `memoryarena:["RestaurantSearch","Stockton"]` and a `g-read` grant. This
   branch's task schema and oracle intentionally recognize the report task's scopes.
   Add reviewed task/permission annotations and oracle rules before running a combined
   benchmark. Do not bypass the checker or rename a private result as public evidence.
3. **Wire reads and restore correctly.** Add explicit graph calls to the bridge and
   rebind it to each cloned runtime. Pin and verify databases for future reads after
   restoration; cached result nodes alone do not freeze the external tool database.
4. **Include adapter tests in CI.** Its tests live in `integrations/`, whereas the
   existing default pytest configuration and Ruff commands cover `tests/` and `src/`.
   Add an explicit test path or move tests as part of the eventual integration.

During review, the adapter's seven boundary tests passed against this branch's runtime
using in-memory loading of the remote files. This verifies the low-level runtime API
boundary, not the combined workflow or official CSV behavior. The official CSV tools
were not rerun in this review; their recorded row counts belong to the teammate's
validation. The incompatible event-format failure was also reproduced.

## Suggested ownership and next joint milestone

The teammate can continue owning official MemoryArena tool/data loading, fixed database
versions and result normalization. This branch can own task and grant annotations,
world snapshots, action receipts, revocation checkpoints and the independent oracle.

The next useful joint milestone is one end-to-end case: query actual hotel or restaurant
data, register the observation with the shared schema, pass it through the agents,
revoke one annotated permission, finish the remaining permitted report, and audit the
result. Expand to multi-session travel only after that case works across all methods.

## Progress message for the team

> I have implemented a stateful report-task environment on top of Jiajun's workflow.
> It provides versioned source observations, simulated save/send tools, idempotent
> receipts, isolated snapshots, and an independent final-state checker. The existing
> five methods are wired through the same environment. The local suite has 240 passing
> tests, and the scripted development/evaluation matrices plus a synthetic adapted
> travel example ran 510 episodes. These validate the infrastructure, not real-LLM
> performance. Your branch connects the actual MemoryArena read tools, so the work is
> complementary. We should next align the observation/event schema and authorization
> scopes, then connect one real-tool case to the workflow and oracle before expanding
> the benchmark.
