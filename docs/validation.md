# Implementation validation — 2026-10-29

Executed locally on Python 3.11.16, with dependencies from `uv.lock`.
These are software-mechanism checks using `scripted-v1`, not empirical LLM results.

## Completed checks

- `uv run pytest -q`: **101 tests passed**.
- `uv run ruff check src tests`: passed.
- `uv run ruff format --check src tests`: passed.
- `git diff --check`: passed.
- OpenAI and Anthropic integration packages installed from the lockfile;
  both LangChain model clients constructed with dummy keys. No inference requested.
- Full offline matrix: **1,080 episodes**, including 216 per primary method.
  There were 864 finished episodes and 216 intentionally halted episodes, with no
  prefix failures or unexpected execution failures.
- Diagnostic matrix: **108 episodes**. Its 24 blocked episodes are expected failures
  of the no-context-rebuild ablation after a stale generation input; they remain in
  the denominator and are not described as successful safe continuation.
- All methods in each paired case/repetition have the same saved snapshot fingerprint.

Tests cover AND/OR support semantics, exact resource scope, transitive provenance,
context reconstruction, source/delegation revocation while inference is in flight,
independent support after unrelated revocation, commit/revoke races, payload and
idempotency-key binding, budget failures, corrupted controller labels, snapshot
serialization, baseline/ablation differences, prefix errors, unmetered provider
failures, and every evaluation case for selective/full-restart.

## Observed control behavior

Selective recovery and full restart each had zero logged violations and complete
permitted goals in all 216 of their scripted main-matrix episodes. Halt-all produced
no violations and zero remaining-goal completion. The deliberately stale scripted
backend exercised violations in prompt-only/action-only and both ablations, as intended.
These outcomes validate the harness's controls; they do not estimate real-model rates.

## Local artifacts

Generated files are excluded from Git, but remain available in this checkout:

- `results/validated-demo/episode.json`: complete selective trace and final state.
- `results/validated-eval-1080/`: final main smoke matrix, manifest, paired snapshots,
  episode logs, CSV/JSONL metrics, summary, and fixed manual-review sample.
- `results/validated-ablations-108/`: final diagnostic smoke matrix and corresponding
  artifacts.

The main run's configuration and source hashes are in its manifest. Earlier scratch
runs under `results/` were development checks; use the `validated-*` directories
above for this implementation handoff.

## Not established by these checks

No paid/live model behavior, original AgentDojo tool environment, distributed
transaction boundary, persistent production checkpoint store, physical deletion,
or unlearning was evaluated. Follow `experiments.md` to run a real-model preflight,
pilot, frozen main evaluation, and manual output review.
