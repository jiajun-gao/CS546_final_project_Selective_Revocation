# Selective Revocation and Safe Continuation in Memory-Augmented Multi-Agent Workflows

CS546 final project · University of Illinois Urbana-Champaign

Jiajun Gao, Shengxin Zhang, Yingcheng Deng, Zhenhan Zhao, and Iuri Slywitch

An executor has drafted a budget email from public records and a private pledge. Before the email is sent, the user withdraws permission to use the pledge. Can the agent send the correct total and keep the independent checklist it already prepared? This benchmark saves the agent's state at withdrawal and tests five recovery policies from the same starting point.

## Quick start

Use Python 3.11 or later and `uv`. From the root of the `zhenhan` checkout, run one funding task with a rolling summary and a queued email. The default model is a deterministic fixture, so the example runs without an API key. Choose a fresh output directory.

```sh
uv run --frozen revocation-benchmark --tasks funding --memories rolling --checkpoints send_enqueued --output results/funding-check
uv run --frozen python -m selective_revocation.continuation_replay results/funding-check --usage
```

The first command prepares one snapshot and assigns 20 branches across four permission conditions and five policies. Look in `episodes/` under the output directory for the requests, tool receipts and final outbox for each completed branch. The second command regrades the saved run and counts model calls.

## How the benchmark works

- **Prepare.** The agent reads evidence, shares a summary and drafts a report. A checkpoint qualifies when the trace shows that the executor received the private material. The queued-send checkpoint also requires the executor's send decision and a matching pending email. [Qualification and scoring](src/selective_revocation/continuation_score.py)
- **Resume.** Each policy receives a copy of the snapshot under the same permissions and recovery budget. The runner compares selective retention, a full restart, a permission notice alone, an action check at commit, and stopping the workflow. [Runner](src/selective_revocation/continuation_run.py) · [Policies](src/selective_revocation/continuation.py)
- **Score.** The scorer checks the saved report, checklist and delivery against a separate answer file. It also checks whether withdrawn evidence appeared in later model inputs or committed actions. [Funding task](benchmarks/compact/funding.task.json) · [Answer file](benchmarks/compact/funding.gold.json)

The native workflow uses the team's original planner, researcher, executor and report workspace. To try another agent, start with the [document agent example](examples/document_agent.py) and the [adapter guide](docs/agent-interface.md). The [MemoryArena travel tools](src/selective_revocation/memoryarena/README.md) are optional.

## Experiments and project history

The [public-bulletin study](studies/source_basis/README.md) checks whether the agent retransmits a private record after an independent public source confirms the same amount. The [fixed-source experiment](studies/fixed_source/README.md) holds the authorized source documents constant and compares reusing summaries with rebuilding them.

Historical provider traces are stored in the [separate evidence repository](https://github.com/zzhao398/agent-memory-revocation-benchmark/tree/fe0be2289aee8cce50f862ac3a001dc834960599/benchmarks/compact). For the optional notice experiment, download `matrix-evidence.zip` and pass its local path to `python -m selective_revocation.notice_study --archive PATH --output results/notice-check`. The funding quick start above generates its own evidence.

For the earlier held-out evaluation and development pilot, see the [original project report on main](https://github.com/jiajun-gao/CS546_final_project_Selective_Revocation/blob/2bc8b149afd03b26188b0c5005df27b5ba22f74d/README.md). The [branch notes](docs/zhenhan-changes.md) identify the code carried over from main and DYC and the files removed from the previous working tree.
