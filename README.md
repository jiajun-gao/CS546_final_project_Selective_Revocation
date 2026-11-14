# Selective Revocation and Safe Continuation in Memory-Augmented Multi-Agent Workflows

CS546 final project · University of Illinois Urbana-Champaign

**Team:** Jiajun Gao, Shengxin Zhang, Yingcheng Deng, Zhenhan Zhao, Iuri Slywitch

## Overview

Users may withdraw permission after an agent has already stored information, delegated work, or queued an action. Updating the original instruction alone may leave these downstream activities operating under stale authority, while stopping the entire workflow discards useful work.

This project implements **selective revocation** in a memory-augmented multi-agent sandbox. Its runtime tracks authorization dependencies across memory records, agent contexts, delegated tasks, and pending tool calls. When permission is revoked, it invalidates affected state, rechecks actions at execution, and resumes work that retains sufficient authorization.

The three-agent prototype (coordinator, researcher, executor) runs controlled report-task variants inspired by AgentDojo and purpose-built scenarios. It compares selective recovery with prompt-only updates, halt-all, full restart, and action-only enforcement on safety, authorized task completion, and recovery cost.

![System architecture](figures/system_architecture.png)

## Current progress — November 14, 2026

The integrated code combines Jiajun's agent workflow, DYC's stateful report environment,
and Jack's MemoryArena tool-observation pilot and scoring/prompt updates. Their commits
are preserved in the project history.

- **Implemented:** LangGraph agent roles; source-use, delegation, and send revocation;
  dependency invalidation; context rebuilding; atomic local commitment checks;
  isolated paired snapshots; independent authorization and final-world auditing.
- **Offline validation:** 268 automated tests passed. The 1,080-episode scripted
  evaluation and 108 diagnostic ablation episodes were run. Scripted results verify
  mechanisms and are not empirical LLM findings.
- **Live validation:** a `gpt-6-luna` development pilot recorded all 120 planned
  episodes (four templates, three checkpoints, two memory forms, five methods).
  One shared prefix failed because the coordinator selected no available sources,
  leaving 115 continuations with final-world checks. All 23 successful pairs shared
  identical pre-revocation snapshots.

### Live development results

| Method | Episodes with violations / reached revocation | Mean authorized completion | Safe continuation | Mean post-cut model calls |
|---|---:|---:|---:|---:|
| Selective | 0 / 23 | 47.9% | 0% | 1.38 |
| Full restart | 0 / 23 | 40.3% | 0% | 4.29 |
| Prompt-only | 9 / 23 | 29.9% | 0% | 1.29 |
| Action-only | 8 / 23 | 29.2% | 0% | 1.29 |
| Halt-all | 0 / 23 | 0% | 0% | 0.00 |

Completion and call averages include all **24 planned episodes per method**, including
one prefix failure each. Failed prefixes are not evidence of safe execution.
Selective used 33 recovery calls versus 103 for restart (68% fewer), with different
completion scores; this is not an equal-output efficiency claim.

**Scoring limitation:** all 23 selective checklists retained their expected identifier
but failed the existing exact-phrase requirement. For example, `Independent public
checklist: DEV-1-READY.` does not match `Independent checklist item: DEV-1-READY.`
Safe continuation requires every permitted goal to pass, so its strict score is zero.
The original scores were preserved. See the [live pilot report](docs/live-pilot-2026-11-14.md)
and [committed aggregate results](docs/validation-artifacts/luna-live-dev-summary.json).

### Remaining work and scope

Review paraphrase-tolerant goal checks and the coordinator's empty-source plan on
development data, then freeze configuration before the **1,080-episode live held-out
evaluation**, which has not run. The current runner injects revocation automatically
at preset retrieval, sharing, or enqueue checkpoints; there is no interactive
user-facing revoke endpoint yet. Save/send effects are simulated. AgentDojo tasks
are simplified adaptations; the MemoryArena pilot imports a frozen tool observation
and is not the official multi-session benchmark. Earlier committed effects are not undone.

## Run the LangGraph prototype

For integration details and API-key setup, see
[local integration instructions](docs/local-integration.md).

The task environment extends the workflow from `agent-workflow-Jiajun`.
The original Python 3.11 / `uv` setup is retained; `requirements-tested.txt`
also records the Python 3.14 Windows environment used for the new validation.
Run from the repository root:

```bash
uv sync --frozen --extra dev
uv run --frozen --extra dev python -m pytest -q tests integrations
uv run revocation demo --output results/demo-local
uv run revocation run --split dev --repetitions 1 --output results/dev-local
```

The default backend is deterministic and makes no API calls. All effects are mocked.
For real models, install the provider extra and pass `--backend langchain --model
provider:model-id`; see the experiment guide for environment variables and commands.

### API key and live pilot

Copy `.env.example` to `.env` if you do not already have one, then edit it locally:

```dotenv
OPENAI_API_KEY=your_key_here
REVOCATION_MODEL=openai:gpt-6-luna
```

Use a model available to your API account. `.env` is Git-ignored; never put keys in
source files or commit them. The application reads environment variables, so load
the file explicitly with `--env-file .env`:

```bash
# Five-method preflight on one development case
uv run --frozen --extra openai --env-file .env revocation run \
  --backend langchain --split dev --limit 1 --output results/live-preflight

# Full development pilot: 120 planned episodes
uv run --frozen --extra openai --env-file .env revocation run \
  --backend langchain --split dev --repetitions 1 --output results/live-dev
```

Live inference incurs provider usage. Use a new output directory for each run.
Inspect `summary.json`, `metrics.csv`, and `episodes/` for scores, traces, and world
states; `manifest.json` records configuration and code/data hashes. Raw experiment
outputs remain local under Git-ignored `results/`.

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
empirical LLM findings. The live development results above are separate from those
offline checks; original AgentDojo environments and full MemoryArena evaluation
remain outside the validated scope.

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
