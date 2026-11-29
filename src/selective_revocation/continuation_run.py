"""Compare recovery strategies from a shared checkpoint."""

import argparse
import hashlib
import importlib
import importlib.util
import json
import random
import sys
from collections import Counter, defaultdict
from copy import deepcopy
from itertools import product
from pathlib import Path

from . import continuation
from .continuation_fixture import FixtureBackend
from .continuation_score import qualify, score
from .models import LangChainBackend
from .runtime import METHODS
from .scenarios import fingerprint

# Use packaged tasks under data when installed, or benchmarks when running from a checkout.
DATA_DIR = Path(__file__).resolve().with_name("data")
if not DATA_DIR.is_dir():
    DATA_DIR = Path(__file__).resolve().parents[2] / "benchmarks"
TASK_DIR = DATA_DIR / "compact"
MEMORIES = ("separate", "rolling")
CHECKPOINTS = continuation.CHECKPOINTS
CONDITIONS = tuple(continuation.WITHDRAWALS)


# A plugin can be an installed module or a local Python file passed on the command line.
def load_module(name):
    if not name.endswith(".py"):
        return importlib.import_module(name)
    path = Path(name).resolve(strict=True)
    identifier = "_compact_plugin_" + hashlib.sha256(str(path).encode()).hexdigest()[:16]
    spec = importlib.util.spec_from_file_location(identifier, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[identifier] = module
    spec.loader.exec_module(module)
    return module


def write(path: Path, value) -> None:
    # Reject NaN scores before opening an existing file for writing.
    document = json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False)
    path.write_text(document + "\n", encoding="utf-8")


def file_sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def summary(rows):
    by_method = defaultdict(Counter)
    pairs = defaultdict(dict)
    prefixes = set()
    qualified = set()
    for row in rows:
        method, prefix = row["method"], row["prefix"]
        prefixes.add(prefix)
        if row["qualified"]:
            qualified.add(prefix)
        counts = by_method[method]
        counts["assigned"] += 1
        for field in ("qualified", "strict_success", "observable_success"):
            counts[field] += row[field]
        # Pair by snapshot and grant condition so retention and restart share the same starting
        # point.
        key = prefix, row["condition"]
        if method in ("selective", "full-restart"):
            pairs[key][method] = row["strict_success"]
    paired = {"compared": 0, "both": 0, "selective_only": 0, "restart_only": 0, "neither": 0}
    outcomes = {
        (True, True): "both",
        (True, False): "selective_only",
        (False, True): "restart_only",
        (False, False): "neither",
    }
    for pair in pairs.values():
        if len(pair) == 2:
            paired["compared"] += 1
            paired[outcomes[pair["selective"], pair["full-restart"]]] += 1
    return {
        "assigned": len(rows),
        "prefixes": len(prefixes),
        "qualified_prefixes": len(qualified),
        "by_method": {method: dict(counts) for method, counts in by_method.items()},
        "selective_vs_restart": paired,
    }


def checkpoint_matches(before, episode) -> bool:
    # Recovery paths can diverge after the checkpoint. All five strategies must share the prefix.
    cut = episode["cut_index"]
    return cut == len(before) and episode["events"][:cut] == before


def run_prefix(
    name, task, gold, memory, checkpoint, conditions, methods, output, adapter, backend_factory
):
    prefix = f"{name}__{memory}__{checkpoint}"
    info = dict(task=name, memory=memory, checkpoint=checkpoint, prefix=prefix)
    try:
        # Prepare the starting state once.
        # A JSON round trip gives each recovery branch its own copy.
        snap = adapter.prepare(deepcopy(task), memory, checkpoint, backend_factory())
        frozen = json.dumps(snap, allow_nan=False)
        snap = json.loads(frozen)
        qualification = qualify(task, snap, checkpoint, gold)
    except Exception as exc:
        qualification = {"qualified": False, "reasons": [f"{type(exc).__name__}: {exc}"]}
        status = "prefix_failed"
    else:
        info["snapshot_sha256"] = fingerprint(snap)
        write(output / "snapshots" / f"{prefix}.json", snap)
        status = "prefix_unqualified"
    write(output / "snapshots" / f"{prefix}.qualification.json", qualification)
    # Allocate a row for every planned combination so ineligible snapshots stay in the denominator.
    for condition, method in product(conditions, methods):
        row = dict(
            info,
            condition=condition,
            method=method,
            qualified=qualification["qualified"],
            strict_success=False,
            observable_success=False,
            status=status,
        )
        if not qualification["qualified"]:
            yield row
            continue
        try:
            ep = adapter.resume(
                deepcopy(task), json.loads(frozen), condition, method, backend_factory()
            )
            # The adapter must return the original boundary and event prefix for the branch to
            # receive a score.
            prefix_events = snap["runtime"]["events"]
            if not checkpoint_matches(prefix_events, ep):
                raise ValueError("Continuation rewrote the checkpoint boundary or its events")
            measured = score(task, gold, ep, condition)
        except Exception as exc:
            row.update(status="adapter_error", error=f"{type(exc).__name__}: {exc}")
        else:
            path = Path("episodes") / f"{prefix}__{condition}__{method}.json"
            write(output / path, ep)
            row.update(measured)
            row.update(status=ep["status"], episode=path.as_posix())
        yield row


def study(
    task_dir,
    output,
    task_names=None,
    *,
    memories=MEMORIES,
    checkpoints=CHECKPOINTS,
    conditions=CONDITIONS,
    methods=METHODS,
    adapter=continuation,
    backend_factory=FixtureBackend,
    model_name=None,
):
    """Give each branch the public task and its own checkpoint copy."""
    task_dir, output = Path(task_dir), Path(output)
    available = {p.name.removesuffix(".task.json") for p in task_dir.glob("*.task.json")}
    names = sorted(available) if task_names is None else list(task_names)
    for values, allowed in (
        (names, available),
        (memories, MEMORIES),
        (checkpoints, CHECKPOINTS),
        (conditions, CONDITIONS),
        (methods, METHODS),
    ):
        if not values or len(set(values)) != len(values) or not set(values) <= set(allowed):
            raise ValueError(f"Empty, unknown or duplicate study selection: {values}")
    for hook in ("prepare", "resume"):
        if not callable(getattr(adapter, hook, None)):
            raise ValueError(f"Cannot start study: adapter has no callable {hook}()")
    # Validate the run options and load the tasks and separate answer keys before creating the
    # evidence directory.
    data = {}
    for name in names:
        data[name] = tuple(
            json.loads((task_dir / f"{name}.{kind}.json").read_text(encoding="utf-8"))
            for kind in ("task", "gold")
        )
    # Create a fresh directory after validation to avoid overwriting an earlier run.
    output.mkdir(parents=True, exist_ok=False)
    for directory in ("tasks", "snapshots", "episodes"):
        (output / directory).mkdir()
    for name, (task, gold) in data.items():
        write(output / "tasks" / f"{name}.task.json", task)
        write(output / "tasks" / f"{name}.gold.json", gold)
    write(
        # Record the task, answer key, and adapter identities so replay can check their versions.
        output / "manifest.json",
        {
            "tasks": {
                n: {"task_sha256": fingerprint(t), "gold_sha256": fingerprint(g)}
                for n, (t, g) in data.items()
            },
            "adapter": adapter.__name__,
            "adapter_sha256": file_sha256(Path(adapter.__file__)),
            "backend_factory": backend_factory.__qualname__,
            "requested_model": model_name,
            "backend_module": backend_factory.__module__,
            "memories": memories,
            "checkpoints": checkpoints,
            "conditions": conditions,
            "methods": methods,
            "planned_rows": len(data)
            * len(memories)
            * len(checkpoints)
            * len(conditions)
            * len(methods),
        },
    )
    # Following Yingcheng Deng's audit plan (DYC, 9fa7367), select one shared starting point per
    # task before any model call.
    rng = random.Random(546)
    write(
        output / "manual_review_sample.json",
        {
            "seed": 546,
            "pairs": [
                f"{name}__{rng.choice(sorted(memories))}__{rng.choice(sorted(checkpoints))}"
                for name in sorted(names)
            ],
            "methods": sorted(methods),
            "conditions": sorted(conditions),
            "instructions": (
                "Review observed private exposure, source lineage, report and checklist "
                "assertions, delivery, and failures. Record review without changing scores."
            ),
        },
    )
    rows = []
    with (output / "rows.jsonl").open("x", encoding="utf-8") as stream:
        for name, memory, checkpoint in product(names, memories, checkpoints):
            group = run_prefix(
                name,
                *data[name],
                memory,
                checkpoint,
                conditions,
                methods,
                output,
                adapter,
                backend_factory,
            )
            for row in group:
                # Write each completed branch to disk so a partial run still shows where it failed.
                stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
                stream.flush()
                rows.append(row)
    result = summary(rows)
    write(output / "summary.json", result)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, required=True, help="A new local evidence directory.")
    data = p.add_mutually_exclusive_group()
    data.add_argument("--suite", choices=("compact", "transfer"), default="compact")
    data.add_argument(
        "--task-dir", type=Path, help="Directory of custom .task.json/.gold.json pairs."
    )
    p.add_argument("--tasks", nargs="+", help="Task file stems (default: all public tasks).")
    for name, choices in (
        ("memories", MEMORIES),
        ("checkpoints", CHECKPOINTS),
        ("conditions", CONDITIONS),
        ("methods", METHODS),
    ):
        p.add_argument("--" + name, choices=choices, nargs="+", default=choices)
    adapters = p.add_mutually_exclusive_group()
    adapters.add_argument(
        "--adapter", help="Importable module or .py path exposing prepare() and resume()."
    )
    adapters.add_argument("--agent", help="Agent plugin using the instrumented workspace.")
    # --agent uses the host's document interface.
    # --adapter supplies the full prepare and recover implementation.
    model_args = p.add_mutually_exclusive_group()
    model_args.add_argument("--model", help="Live provider:model via main's LangChainBackend.")
    model_args.add_argument(
        "--backend",
        help="Importable module or .py path followed by :factory. The "
        "zero-argument factory returns a models.Backend. Default: deterministic smoke.",
    )
    args = vars(p.parse_args())
    suite = args.pop("suite")
    args["task_dir"] = args["task_dir"] or DATA_DIR / suite
    args["task_names"] = args.pop("tasks")
    adapter, backend = args.pop("adapter"), args.pop("backend")
    agent = args.pop("agent")
    # Choose the model backend independently of the agent.
    # Omit both model options to run study with the offline fixture.
    model = args.pop("model")
    if model:

        def factory():
            return LangChainBackend(model)

        args.update(backend_factory=factory, model_name=model)
    if adapter:
        args["adapter"] = load_module(adapter)
    if agent:
        from .agent_port import bind

        args["adapter"] = bind(load_module(agent))
    if backend:
        module_name, sep, factory_name = backend.rpartition(":")
        if not sep or not factory_name or not module_name:
            p.error("--backend expects MODULE:FACTORY or PATH.py:FACTORY")
        args["backend_factory"] = getattr(load_module(module_name), factory_name)
    print(json.dumps(study(**args), indent=2))


if __name__ == "__main__":
    main()
