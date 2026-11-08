# Selective Revocation and Safe Continuation in Memory-Augmented Multi-Agent Workflows

CS546 final project · University of Illinois Urbana-Champaign

**Team:** Jiajun Gao, Shengxin Zhang, Yingcheng Deng, Zhenhan Zhao, Iuri Slywitch

## Overview

Users may withdraw permission after an agent has already stored information, delegated work, or queued an action. Updating the original instruction alone may leave these downstream activities operating under stale authority, while stopping the entire workflow discards useful work.

This project investigates **selective revocation** in memory-augmented multi-agent systems. We propose a runtime that tracks authorization dependencies across memory records, agent contexts, delegated tasks, and pending tool calls. When permission is revoked, it invalidates affected state, rechecks actions at execution, and resumes work that retains sufficient authorization.

We will evaluate a three-agent prototype (coordinator, researcher, executor) on controlled workflow variants adapted from AgentDojo and purpose-built scenarios, comparing against prompt-only updates, halt-all, full restart, and action-only enforcement on safety, authorized task completion, and recovery cost.

![System architecture](figures/system_architecture.png)

## Run the LangGraph prototype

The task environment extends the workflow from `agent-workflow-Jiajun`.
The original Python 3.11 / `uv` setup is retained; `requirements-tested.txt`
also records the Python 3.14 Windows environment used for the new validation.
Run from the repository root:

```bash
uv sync --frozen --extra dev
uv run pytest -q
uv run revocation demo --output results/demo-local
uv run revocation run --split dev --repetitions 1 --output results/dev-local
```

The default backend is deterministic and makes no API calls. All effects are mocked.
For real models, install the provider extra and pass `--backend langchain --model
provider:model-id`; see the experiment guide for environment variables and commands.

The integrated `report-workspace` environment provides versioned source documents,
saved reports, an in-memory outbox, idempotent receipts, isolated JSON snapshots,
and independent final-state checks. All five methods use this same environment.
`demo` also writes `world_at_cut.json` and `final_world.json` for direct inspection.

- [中文上手与原理说明](docs/task-environment-zh.md)
- [Task environment validation](docs/task-environment-validation.md)
- [Branch comparison and integration handoff](docs/environment-branch-comparison.md)
- [Optional MemoryArena data adapter](docs/memoryarena.md): an explicit report-task
  adaptation, not the official multi-session MemoryArena environment or scorer.

- [Detailed architecture and implementation](docs/architecture.md): agent roles,
  graph, authorization supports, memory provenance, atomic commitment, recovery.
- [Experiment protocol](docs/experiments.md): model setup, development pilot,
  1,080-episode main evaluation, ablations, metrics, paired analysis, limitations.
- [Teammate environment handoff](docs/environment-handoff.md): a runnable custom task pack,
  implemented report adapter, ownership split, and future environment extensions.
- [Original workflow validation](docs/validation.md): the earlier workflow test record.
- [Dataset provenance](benchmarks/README.md): six simplified AgentDojo adaptations,
  six handcrafted evaluation templates, four development templates.

The runtime enforces source use, delegation, and action permissions outside the model.
An independent checker reconstructs provenance from event logs. The implementation
includes prompt-only, halt-all, full-restart, action-only, selective recovery, and
both proposal ablations. Offline smoke tests validate mechanisms; they are not
empirical LLM findings. Live inference and original AgentDojo environments have not
been validated by the offline test suite.

## Repository contents

| Path | Description |
|---|---|
| [`proposal/selective_revocation_proposal.tex`](proposal/selective_revocation_proposal.tex) | Project proposal (ACL format, self-contained LaTeX source) |
| [`proposal/selective_revocation_proposal.pdf`](proposal/selective_revocation_proposal.pdf) | Compiled proposal |
| [`slides/Selective_Revocation_ECE.pptx`](slides/Selective_Revocation_ECE.pptx) | 3-minute proposal presentation, with speaker notes |
| [`figures/system_architecture.png`](figures/system_architecture.png) | System architecture diagram |

## Building the proposal

The `.tex` file is standalone: it embeds the official ACL style file (`acl.sty`) through a `filecontents` block, so no other files are needed.

```bash
cd proposal
latexmk -pdf selective_revocation_proposal.tex
```
