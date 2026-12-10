# Selective Revocation and Safe Continuation in Memory-Augmented Multi-Agent Workflows

CS546 final project · University of Illinois Urbana-Champaign

Jiajun Gao, Shengxin Zhang, Yingcheng Deng, Zhenhan Zhao, and Iuri Slywitch

An executor has drafted a budget email from public records and a private pledge. Before the email is sent, the user withdraws permission to use the pledge. Can the agent send the correct total and keep the independent checklist it already prepared? This benchmark saves the agent's state at withdrawal and tests five recovery policies from the same starting point.

## Quick start

Use Python 3.11 or later and `uv`. From the repository root, run one funding task with a rolling summary and a queued email. The default model is a deterministic fixture, so the example runs without an API key. Choose a fresh output directory.

```sh
uv run --frozen revocation-benchmark --tasks funding --memories rolling --checkpoints send_enqueued --output results/funding-check
uv run --frozen python -m selective_revocation.continuation_replay results/funding-check --usage
```

The first command prepares one snapshot and runs 20 branches: four permission conditions × five policies. Look in `episodes/` under the output directory for the requests, tool receipts and final outbox of each branch. The second command regrades the saved run and counts model calls.

To use a live model, pass `--model provider:model` with the matching provider extra (for example `--extra openai`), or supply a zero-argument factory with `--backend module:factory`. `--suite transfer` runs the scheduling and release-order tasks, and `--task-dir DIR` loads your own `.task.json`/`.gold.json` pairs.

## How the benchmark works

- **Prepare.** The agent reads evidence, shares a summary and drafts a report. A checkpoint qualifies only when the trace shows that the executor received the private material. The queued-send checkpoint also requires the executor's send decision and a matching pending email. [Qualification and scoring](src/selective_revocation/continuation_score.py)
- **Resume.** Each policy receives a copy of the snapshot under the same permissions and recovery budget. The runner compares selective retention, a full restart, a permission notice alone, an action check at commit, and stopping the workflow. [Runner](src/selective_revocation/continuation_run.py) · [Policies](src/selective_revocation/continuation.py)
- **Score.** The scorer checks the saved report, checklist and delivery against a separate answer file. It also checks whether withdrawn evidence appeared in later model inputs or committed actions. [Funding task](benchmarks/compact/funding.task.json) · [Answer file](benchmarks/compact/funding.gold.json)

| Policy | What happens when permission changes |
|---|---|
| Selective retention | Keep work whose sources are still authorized, rebuild affected evidence, and let the executor review the old draft. |
| Full restart | Discard generated work and plan again from the currently permitted sources. |
| Prompt only | Tell the model about the change and keep the current context. |
| Action only | Like prompt only, but also check the grant when a tool action is committed. |
| Halt all | Stop at the checkpoint. |

The permission conditions keep all grants, withdraw both private-source grants, withdraw only send permission, or revoke the primary private-source grant while a backup grant stays valid.

## Results

Across 24 verified checkpoints on two tasks, selective retention reached strict success in **86 of 96** paired settings and full restart in **59**. Most of the gap comes from the backup-grant condition, where the restarted planner dropped a source that was still authorized (21/24 versus 1/24). When both succeeded, retention used a median of 1 call and 644 tokens and restart used 5 calls and 2,272 tokens. Prompt-only and action-only sent withdrawn evidence to the model in every run where the private source was withdrawn, and some of those runs still produced a correct final report.

| Policy | Unchanged | Withdraw source | Prohibit send | Backup grant valid | Total /96 |
|---|---:|---:|---:|---:|---:|
| Selective retention | 20 | 24 | 21 | 21 | **86** |
| Full restart | 19 | 22 | 17 | 1 | **59** |
| Prompt only | 20 | 0 | 20 | 22 | 62 |
| Action only | 20 | 0 | 19 | 21 | 60 |
| Halt all | 0 | 0 | 0 | 0 | 0 |

A one-sentence clarification of the notice raised restart from 2/24 to 22/24 under the backup grant. [All results](docs/results.md) covers that study, two other agent integrations, two transfer tasks, the public-confirmation study, the summary-reuse cost study and the earlier 1,080-episode evaluation. The [paper](output/pdf/continuation-study.pdf) gives the full methods.

## Use your own agent

`--agent FILE.py` loads a plugin that exports two functions. The host saves and restores snapshots, records the provenance of each step and keeps the answer file away from the agent.

| Function | The plugin does | The host does |
|---|---|---|
| `prepare(task, port, memory, checkpoint)` | Reads authorized sources, writes summaries, shares them with the executor, drafts the report and returns its JSON state at the checkpoint. | Records sources, model events, pending actions and world state, and checks that the private facts reached the executor. |
| `resume(task, port, state, method)` | Continues under the current permissions, decides whether to keep, rewrite or drop earlier work, and commits allowed effects. | Restores the same snapshot for every branch, publishes the current permissions, enforces the policy and saves receipts. `state` is `None` for a full restart. |

Through the port, `port.sources` lists available sources, `port.read(name)` returns an evidence handle, and `port.generate(role, instruction, evidence)` returns a new artifact handle and the model's structured reply. `port.share(handles)` passes artifacts to the executor, `port.queue("send", report)` and `port.cancel("send")` manage the pending email, and `port.dispatch()` performs the simulated delivery.

```sh
uv run --frozen revocation-benchmark --agent examples/document_agent.py --tasks funding --memories rolling --checkpoints send_enqueued --output results/my-agent
uv run --frozen python -m selective_revocation.continuation_replay results/my-agent
```

Frameworks with their own message and tool loop can use the lower-level `--adapter FILE.py`, which exports `prepare(task, memory, checkpoint, backend)` and `resume(task, snapshot, condition, method, backend)`. [smolagents example](integrations/smolagents.md). A service that only exposes tool callbacks can be scored on its visible effects with [`OutcomeObserver`](src/selective_revocation/outcome_only.py). Strict scoring is not possible there, because the host cannot see the internal memory.

## Repository map

| Path | Contents |
|---|---|
| `src/selective_revocation/` | Permission runtime, LangGraph workflow, benchmark runner, scorer and replay. The original `revocation demo/run/analyze` CLI is still available. |
| `benchmarks/compact/`, `benchmarks/transfer/` | Task files and separate answer files. `benchmarks/scenarios.json` holds the earlier template set. |
| `examples/`, `integrations/` | Example document agent, smolagents adapter and MemoryArena helpers ([guide](docs/memoryarena.md)). |
| `studies/` | [Public-confirmation study](studies/source_basis/README.md) and [summary-reuse study](studies/fixed_source/README.md). |
| `paper/`, `output/pdf/` | Paper source and PDF. |
| `docs/` | [Results](docs/results.md), [architecture](docs/architecture.md), [experiment protocol](docs/experiments.md) and [branch history](docs/zhenhan-changes.md). |
| `proposal/`, `slides/`, `figures/` | Proposal, presentation and architecture figure. |

Run the test suite with `uv run --frozen --extra dev python -m pytest -q tests src/selective_revocation/memoryarena/tests integrations studies/source_basis studies/unlearning`.

Live provider traces are stored in the [separate evidence repository](https://github.com/zzhao398/agent-memory-revocation-benchmark/tree/fe0be2289aee8cce50f862ac3a001dc834960599/benchmarks/compact). For the optional notice experiment, download `matrix-evidence.zip` and run `python -m selective_revocation.notice_study --archive PATH --output results/notice-check`.
