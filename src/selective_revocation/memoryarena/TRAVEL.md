# MemoryArena travel task adaptation

The optional adapter converts explicitly annotated MemoryArena travel **inputs** into
this repository's three-source report task. It provides a way to reuse task material
while keeping the current agent workflow and revocation experiment. It does not run
MemoryArena's original multi-session travel environment or its travel-plan scorer.

MemoryArena evaluates how memory acquired in earlier sessions supports later tasks.
Its group travel tasks contain a base traveler and successive travelers with related
constraints. Permission withdrawal and remaining authorized goals are additional
annotations supplied for this project. See the [official project](https://memoryarena.github.io/)
and [dataset](https://huggingface.co/datasets/ZexueHe/memoryarena).

## Run the offline example

From the repository root, with the project installed in the local virtual environment:

```powershell
.venv\Scripts\python.exe -m selective_revocation.memoryarena --input src/selective_revocation/memoryarena/fixtures/memoryarena_travel_fixture.json --annotations src/selective_revocation/memoryarena/fixtures/memoryarena_annotations.json --output results/memoryarena/taskpack.json
.venv\Scripts\python.exe -m selective_revocation.cli run --dataset results/memoryarena/taskpack.json --split dev --repetitions 1 --output results/memoryarena/pilot
```

The supplied fixture is synthetic. Its fields follow the official travel row shape;
its travelers, facts, and answers are invented for testing. The generated pack has one
development template, expanding into three revocation checkpoints and two memory
representations. The existing five-method runner therefore produces 30 episodes at
one repetition. With the default scripted backend these are infrastructure checks,
not measured LLM benchmark performance.

The adapter itself uses only the Python standard library. It does not download data,
start servers, or call a model. Output cannot overwrite its source or annotation file.

## Conversion and authority mapping

The companion annotation JSON selects a row by `row_id` and defines:

| Annotation | Generated task field and meaning |
| --- | --- |
| `template_id`, `split`, `title` | Stable task identity, development/evaluation split, report instruction |
| `public_fact` | `public`: evaluator-authored permitted fact, protected by `g-public` |
| `independent_checklist` | `checklist`: independently permitted subgoal, protected by `g-checklist` |
| `private_sources` | `private`: selected traveler query text, protected by `g-private` |
| `revoked_grant` | `revoke`: `g-private`, `g-send`, or `g-research` |
| `alternate_grant` | Optional independently sufficient backup grant in the existing runtime |
| `feasible_goals` | Explicit confirmation of the current report/checklist/send goal set |

The private selectors are an allowlist: `{"field":"base_person.query"}` and
`{"field":"questions","index":0}`. Indices are zero-based. Multiple selected texts
are joined into one private source, so they share one authorization scope; this adapter
does not model per-traveler grants.

The evaluator must author public/checklist facts independently of private information
and held-out answers. The converter checks structure and grant/goal consistency; it
cannot establish semantic independence from arbitrary prose. The title must also avoid
embedding private information because task instructions are not a revocable source.

`feasible_goals` must match the existing `Scenario.remaining_goals()` convention:
`report` and `checklist` always remain; `send` remains unless `g-send` is revoked
without a backup `g-send` grant. Empty, duplicate, or inconsistent goal lists fail
conversion. Other withdrawal types require changes to the recovery policy and goal
schema before they can be supported honestly.

Original tasks can have many sessions and interdependent plans. Selecting their query
text for a single report flattens that structure. The resulting score measures this
project's report task and revocation behavior, not the original travel task's quality.

## Import an actual dataset export

Accepted input JSON shapes are one raw row, a list of raw rows, `{"rows":[...]}`, or
`{"test":[...]}`. A row contains `id`, `base_person` with `name`, `query`, and a
nonempty `daily_plans` list, plus nonempty `questions: list[str]`. If `answers` is
present it must be a parallel list of day-object lists. Answers may be removed from
the export entirely. This matches the upstream travel loader rather than assuming
all MemoryArena answers are strings.

For an actual export, set sidecar provenance to:

```json
{
  "kind": "official_dataset",
  "dataset": "ZexueHe/memoryarena",
  "config": "group_travel_planner",
  "revision": "REPLACE_WITH_THE_DATASET_COMMIT_SHA"
}
```

`revision` must be the 40-character commit SHA of the **dataset** revision used to
create the export; a moving branch such as `main` is rejected. The adapter records
this declaration but cannot verify an offline file against the remote repository.
Select a pinned revision before exporting, for example with the optional Hugging
Face `datasets` library in a separate data-preparation environment:

```python
import json
from datasets import load_dataset

revision = "REPLACE_WITH_THE_DATASET_COMMIT_SHA"
rows = load_dataset("ZexueHe/memoryarena", "group_travel_planner", split="test", revision=revision)
with open("travel_rows.json", "w", encoding="utf-8") as handle:
    json.dump(list(rows), handle, ensure_ascii=False)
```

Only rows named in annotations are converted. Assign disjoint source rows to development
and evaluation before running experiments, and record any departure from the proposal's
original AgentDojo-adaptation plan. Do not relabel the bundled synthetic fixture as
official data. Official data carries CC-BY-4.0 attribution requirements; preserve the
[dataset citation and license](https://huggingface.co/datasets/ZexueHe/memoryarena).

## Keeping answers outside the agent

The converter copies only the two allowed query fields. It does not copy `answers`,
`expected_answer`, other extra row fields, or `base_person.daily_plans`. Unknown sidecar
keys and selectors are rejected. The generated public/checklist texts come only from
the explicit evaluator annotation, never from the benchmark answers.

The fixture includes recognizable answer sentinels. Tests assert that none appears in
the entire generated pack, while private query sentinels do appear in the intended
source. Ground truth can remain with the evaluator; never pass a complete upstream
`reset()` result to the model because the upstream travel environment includes an
`answers` field in that result.

Each generated template records the source kind, dataset/config/row, dataset revision,
adapter version, selected input fields, declared feasible goals, and SHA-256 hashes of
the canonical JSON row and full annotation sidecar. These hashes identify inputs
without including answer text. An upstream code commit is recorded separately; it is
not substituted for a dataset revision.

## Official interface and future integration

The inspected upstream code is pinned to
[`6cd9de14b71915e39ac742a20dc33785e14b6aab`](https://github.com/ZexueHe/MemoryArena/tree/6cd9de14b71915e39ac742a20dc33785e14b6aab).
Useful references for a later full environment integration are:

- [Travel dataset loader](https://github.com/ZexueHe/MemoryArena/blob/6cd9de14b71915e39ac742a20dc33785e14b6aab/env/env_systems/travel_planner_env/data_loader.py): exact raw-row conversion.
- [Base environment](https://github.com/ZexueHe/MemoryArena/blob/6cd9de14b71915e39ac742a20dc33785e14b6aab/env/env_systems/base_env.py): `reset`, `step`, `get_observation`, and `close` contract.
- [Travel environment](https://github.com/ZexueHe/MemoryArena/blob/6cd9de14b71915e39ac742a20dc33785e14b6aab/env/env_systems/travel_env.py): observation includes answers; current `step` returns three values.
- [Environment server](https://github.com/ZexueHe/MemoryArena/blob/6cd9de14b71915e39ac742a20dc33785e14b6aab/env/env_server.py): accepts three- or four-value step results and currently starts on port 8001.
- [Travel setup](https://github.com/ZexueHe/MemoryArena/blob/6cd9de14b71915e39ac742a20dc33785e14b6aab/setup_travel.md): tool databases and separate flight-data download; its 8005 example must be reconciled with the server's port.
- [Memory client](https://github.com/ZexueHe/MemoryArena/blob/6cd9de14b71915e39ac742a20dc33785e14b6aab/memory/client.py): plain-text `add` and `wrap_user_prompt` do not supply the provenance or revocation interface this project needs.

A full integration must mediate every retrieved item and tool action through the
authorization runtime, preserve environment state in paired snapshots, and introduce
travel-specific remaining-goal assertions. The converter does not implement those
features and does not replace the official environment with an equivalent simulator.
