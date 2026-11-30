# MemoryArena travel inputs

The MemoryArena code is optional. It lives in [`src/selective_revocation/memoryarena/`](../src/selective_revocation/memoryarena/) and has two entry points:

- **Annotated travel rows.** `travel_rows.py` turns travel data rows and their permission annotations into a report task pack. The schema, annotations and an offline example are in the [conversion guide](../src/selective_revocation/memoryarena/TRAVEL.md). The bundled travel fixture is synthetic and does not need an upstream checkout.
- **Official read tools.** `read_tools.py` queries a pinned MemoryArena checkout for one city through the official `RestaurantSearch` or `AccommodationSearch` tool. `pilot.py` connects one such observation to the team's revocation workflow.

## Read one official tool observation

The adapter grants one synchronous read per tool name and city. The whole returned table shares that grant. The script reads the tool, prints the record ID, source and row count, then withdraws the read permission and checks that a second read is blocked. It builds a `Runtime` with `ScriptedBackend` and makes no model calls. Replace `/path/to/MemoryArena` with your checkout.

```sh
uv run --with pandas==3.1.1 python -m selective_revocation.memoryarena.read_tools --memoryarena-root /path/to/MemoryArena
uv run --with pandas==3.1.1 python -m selective_revocation.memoryarena.read_tools --memoryarena-root /path/to/MemoryArena --tool AccommodationSearch
uv run --extra dev pytest -q src/selective_revocation/memoryarena/tests
```

The tests also check that the record can enter `Runtime.generate`, that a withdrawal during a call discards the late result, and that the weaker baselines keep their documented semantics.

In Python, the returned record ID can be passed to the existing runtime like any other evidence handle:

```python
tools, versions = load_official_tools(memoryarena_checkout)
resource = scope_for("RestaurantSearch", "Stockton")
runtime = Runtime({"read": Grant("read", "use", resource)}, backend)
bridge = MemoryArenaAdapter(runtime, tools, versions)
record_id = bridge.read("RestaurantSearch", {"city": "Stockton"})
```

## Run the Stockton development pilot

The version check reads the upstream checkout's `HEAD`, and the output records the hash of each CSV file that was read. Use a clean checkout at the pinned commit.

```sh
git clone https://github.com/ZexueHe/MemoryArena.git ../MemoryArena
git -C ../MemoryArena checkout 6cd9de14b71915e39ac742a20dc33785e14b6aab
uv sync --frozen --extra dev
uv run --with pandas==3.1.1 python -m selective_revocation.memoryarena.pilot --memoryarena-root ../MemoryArena --output results/memoryarena-tool/taskpack.json
uv run revocation demo --dataset results/memoryarena-tool/taskpack.json --template memoryarena-stockton-restaurant --checkpoint enqueue --memory rolling --output results/memoryarena-tool/demo
```

`episode.json` in the demo directory shows the withdrawal, the model inputs and the simulated commits. These commands use the scripted model, so they test the mechanism, not model quality. The task, grants, simulated sending and scoring all belong to the report sandbox. This is not the official multi-session MemoryArena benchmark.
