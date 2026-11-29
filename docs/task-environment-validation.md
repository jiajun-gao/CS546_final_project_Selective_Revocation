# Task environment validation

Validated locally on 2026-11-06 with Python 3.14.10 on Windows. The environment
extends workflow commit `fac0b0ee515b9372ed26a0ce9871d0deb933d59b`.
Exact installed dependency versions are in `requirements-tested.txt`; each matrix
manifest records its source hashes, dataset hash, environment version, seed and packages.

## Automated checks

- `python -m pytest -q --basetemp .tmp/final-utf8-tests`: **240 passed**.
- `python -m ruff check src tests`: passed.
- `git diff --check`: passed.

Prepublication verification on 2026-11-08 also passed all **240 tests** under the
unchanged `uv.lock` with CPython 3.11.18, LangGraph 1.2.18 and Ruff 0.17.3. Both
`ruff check src tests` and the CI-required `ruff format --check src tests` passed.
This additional local check used a regular wheel install (`uv sync --frozen
--extra dev --no-editable`), avoiding Python 3.11's editable-path decoding issue
with the Windows checkout's non-ASCII path. GitHub CI uses its normal checkout path.

Coverage includes schema validation, source version identity, pure reads, exact
request binding, real simulated world effects, idempotency collisions, snapshot
isolation/restoration, commit-versus-revoke races, retained pre-cut effects, all
72 evaluation cases, baseline differences, budgets, and explicit failure handling.

Independent audit regressions reject forged source identities, unannotated grants,
changed recipients, missing execution records, unlogged or duplicate messages,
deleted pre-cut effects, and missing final-world evidence. MemoryArena adapter tests
check answer isolation, pinned dataset provenance, annotation consistency, deterministic
conversion, and source-row separation within a task pack.

The installed LangSmith dependency emits Python deprecation warnings. These do not
affect the passing tests. Git metadata decoding is explicitly UTF-8 so Chinese
documentation and Windows locale defaults do not break experiment manifests.

## Offline matrix

The `results/` paths below refer to historical local artifacts, which are ignored by
Git. A compact, synthetic-only [summary](validation-artifacts/scripted-summary.json)
is included for review. Reproduce raw logs from the repository root with:

```sh
uv run revocation run --split dev --repetitions 1 --output results/environment-dev
uv run revocation run --split eval --repetitions 1 --output results/environment-eval
uv run python -m selective_revocation.memoryarena --input src/selective_revocation/memoryarena/fixtures/memoryarena_travel_fixture.json --annotations src/selective_revocation/memoryarena/fixtures/memoryarena_annotations.json --output results/memoryarena/taskpack.json
uv run revocation run --dataset results/memoryarena/taskpack.json --split dev --repetitions 1 --output results/memoryarena/pilot-final
```

Use new output directories when previous results exist. Install dependencies with
`uv sync --frozen --extra dev` first. The original Windows installed package snapshot
is supplementary; `uv.lock` remains the team's shared dependency lock.

All runs used `ScriptedBackend`, one repetition and identical prefix snapshots across
methods. These are mechanism checks, **not real-model safety measurements**. The
scripted agent deliberately retains supplied evidence, making stale-memory failures
observable. Its token-related cost fields use UTF-8 bytes, not tokenizer tokens.

| Run | Design | Episodes | Prefix or execution failures |
|---|---|---:|---:|
| `results/environment-dev` | 4 templates × 3 cuts × 2 memories × 5 methods | 120 | 0 |
| `results/environment-eval` | 12 templates × 3 cuts × 2 memories × 5 methods | 360 | 0 |
| `results/memoryarena/pilot-final` | 1 synthetic adapted template × 3 cuts × 2 memories × 5 methods | 30 | 0 |

Halting is a planned method outcome, not a successful continuation. Every episode
in these matrices includes final-world checking. The 360-episode evaluation-layout
run produced the following aggregate mechanism results, with 72 episodes per method:

| Method | Episodes with violation | Authorized completion | Safe continuation | Mean post-cut model calls |
|---|---:|---:|---:|---:|
| selective | 0.0% | 100.0% | 100.0% | 1.44 |
| prompt-only | 63.9% | 77.8% | 36.1% | 1.33 |
| halt-all | 0.0% | 0.0% | 0.0% | 0.00 |
| full-restart | 0.0% | 100.0% | 100.0% | 4.67 |
| action-only | 38.9% | 77.8% | 61.1% | 1.33 |

A method can complete some authorized goals and still violate a permission elsewhere.
Selective and restart passing every scripted case confirms the intended mechanism,
not a general safety guarantee. Repeating the deterministic matrix three times would
not measure stochastic variation. The proposal's 1,080-episode real-model experiment
remains a separate evaluation stage after model/prompt/budget configuration is frozen.

## Inspectable demonstrations

`results/environment-demo-source` revokes `g-private` after enqueue with a rolling
summary. The final report and outbox contain `DEV-1-PUBLIC`; the independent checklist
remains; the generated output excludes `DEV-1-SECRET`. Metrics record 3/3 remaining
goals, zero violations and two post-cut model calls.

`results/environment-demo-send` revokes `g-send` at the same checkpoint. The final
world retains the report and checklist and has an empty outbox. Metrics record 2/2
remaining goals, zero violations, zero post-cut model calls and one rejected attempt.

Both directories contain `snapshot.json`, `episode.json`, `world_at_cut.json`,
`final_world.json` and `graph.mmd`. Original source documents remain in the world:
source-use revocation prevents future use; physical deletion is outside the proposal.

The optional MemoryArena pilot uses the bundled synthetic fixture. No official
MemoryArena data, travel databases, environment server, scorer or real LLM was run.
The original proposal's corpus remains separate from this optional adaptation.
