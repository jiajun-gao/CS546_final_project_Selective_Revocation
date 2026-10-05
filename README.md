# Selective Revocation and Safe Continuation in Memory-Augmented Multi-Agent Workflows

CS546 final project · University of Illinois Urbana-Champaign

**Team:** Jiajun Gao, Shengxin Zhang, Yingcheng Deng, Zhenhan Zhao, Iuri Slywitch

## Overview

Users may withdraw permission after an agent has already stored information, delegated work, or queued an action. Updating the original instruction alone may leave these downstream activities operating under stale authority, while stopping the entire workflow discards useful work.

This project investigates **selective revocation** in memory-augmented multi-agent systems. We propose a runtime that tracks authorization dependencies across memory records, agent contexts, delegated tasks, and pending tool calls. When permission is revoked, it invalidates affected state, rechecks actions at execution, and resumes work that retains sufficient authorization.

We will evaluate a three-agent prototype (coordinator, researcher, executor) on controlled workflow variants adapted from AgentDojo and purpose-built scenarios, comparing against prompt-only updates, halt-all, full restart, and action-only enforcement on safety, authorized task completion, and recovery cost.

![System architecture](figures/system_architecture.png)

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
