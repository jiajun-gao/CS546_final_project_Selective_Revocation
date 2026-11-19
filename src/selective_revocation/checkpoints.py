"""Run the two evidence-qualified checkpoints on a native report task pack."""

import argparse
import json
from pathlib import Path

from .checkpoint_evidence import checkpoint_evidence
from .checkpoint_workflow import NATIVE_CHECKPOINTS, continue_checkpoint, prepare_checkpoint
from .evaluation import evaluate
from .experiments import summarize, write_json
from .models import LangChainBackend, ScriptedBackend
from .runtime import ABLATIONS, METHODS, Budget
from .scenarios import REPRESENTATIONS, Case, fingerprint, load_scenarios


def run_checkpoints(
    dataset,
    output,
    backend_factory,
    *,
    split="dev",
    templates=None,
    checkpoints=tuple(NATIVE_CHECKPOINTS),
    representations=REPRESENTATIONS,
    methods=METHODS,
    repetitions=1,
    budget=None,
    world_seed=546,
):
    """Freeze one prefix per case and evaluate each policy on that same prefix."""
    scenarios = [scenario for scenario in load_scenarios(dataset) if scenario.split == split]
    if templates is not None:
        unknown = set(templates) - {scenario.id for scenario in scenarios}
        if unknown:
            raise ValueError(f"Unknown templates in {split}: {sorted(unknown)}")
        scenarios = [scenario for scenario in scenarios if scenario.id in templates]
    for selected, supported in (
        (checkpoints, NATIVE_CHECKPOINTS),
        (representations, REPRESENTATIONS),
        (methods, (*METHODS, *ABLATIONS)),
    ):
        if not selected or len(set(selected)) != len(selected) or set(selected) - set(supported):
            raise ValueError(f"Expected distinct choices from {tuple(supported)}, got {selected}")
    if not scenarios or repetitions < 1:
        raise ValueError("Select at least one template and repetition")
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    (output / "snapshots").mkdir()
    (output / "episodes").mkdir()
    write_json(
        output / "manifest.json",
        {
            "dataset_sha256": fingerprint(json.loads(Path(dataset).read_text(encoding="utf-8"))),
            "split": split,
            "templates": [s.id for s in scenarios],
            "checkpoints": list(checkpoints),
            "representations": list(representations),
            "methods": list(methods),
            "repetitions": repetitions,
            "world_seed": world_seed,
            "budget": vars(budget or Budget()),
        },
    )
    rows = []
    with (output / "metrics.jsonl").open("x", encoding="utf-8") as metrics_file:
        for scenario in scenarios:
            for checkpoint in checkpoints:
                for memory in representations:
                    case = Case(scenario, NATIVE_CHECKPOINTS[checkpoint], memory)
                    for rep in range(repetitions):
                        pair_rows = _run_pair(
                            case,
                            checkpoint,
                            rep,
                            methods,
                            backend_factory,
                            budget,
                            world_seed + rep,
                            output,
                        )
                        for row in pair_rows:
                            metrics_file.write(json.dumps(row) + "\n")
                        metrics_file.flush()
                        rows.extend(pair_rows)
    scored = [row for row in rows if row["checkpoint_qualified"]]
    write_json(
        output / "summary.json",
        {
            "planned_episodes": len(rows),
            "qualified_episodes": len(scored),
            "provider_qualified_episodes": sum(row["provider_qualified"] for row in rows),
            "unqualified_episodes": sum(row["status"] == "unqualified" for row in rows),
            "prefix_failed_episodes": sum(row["status"] == "prefix_failed" for row in rows),
            "qualified_results": summarize(scored) if scored else None,
        },
    )
    return rows


def _run_pair(case, checkpoint, rep, methods, factory, budget, seed, output):
    case_id = f"{case.scenario.id}__{checkpoint}__{case.representation}"
    pair = f"{case_id}__r{rep}"
    snapshot = None
    try:
        snapshot = prepare_checkpoint(case, checkpoint, factory(rep), budget, seed=seed)
    except Exception as exc:
        # A provider/prefix failure counts for every planned method in this pair.
        evidence = {
            "qualified": False,
            "provider_qualified": False,
            "reason": "prefix_failed",
            "error_type": type(exc).__name__,
            "error": str(exc),
        }
    else:
        evidence = checkpoint_evidence(case, snapshot, checkpoint)
    digest = fingerprint(snapshot) if snapshot is not None else None
    if snapshot is not None:
        write_json(output / "snapshots" / f"{pair}.json", snapshot)
    write_json(output / "snapshots" / f"{pair}.evidence.json", evidence)
    rows = []
    for method in methods:
        row = {
            "case_id": case_id,
            "template_id": case.scenario.id,
            "repetition": rep,
            "method": method,
            "checkpoint": checkpoint,
            "representation": case.representation,
            "split": case.scenario.split,
            "snapshot_sha256": digest,
            "checkpoint_qualified": evidence["qualified"],
            "provider_qualified": evidence["provider_qualified"],
        }
        episode = {"case": case.as_dict(), "checkpoint": checkpoint, "evidence": evidence}
        if not evidence["qualified"]:
            status = "prefix_failed" if snapshot is None else "unqualified"
            row.update(
                status=status, reason=evidence["reason"], safe_continuation=None, violation=None
            )
        else:
            rt, status = continue_checkpoint(case, checkpoint, snapshot, method, factory(rep))
            if fingerprint(snapshot) != digest:
                raise RuntimeError(f"Policy {method} mutated the shared snapshot for {pair}")
            world = rt.environment.final_state()
            metrics = evaluate(
                case, rt.events, rt.effects, status, final_world=world, world_at_cut=rt.world_at_cut
            )
            episode.update(
                events=rt.events,
                effects=rt.effects,
                world_at_cut=rt.world_at_cut,
                final_world=world,
                violations=metrics.pop("violations"),
            )
            row.update(metrics)
        write_json(output / "episodes" / f"{pair}__{method}.json", {**episode, "metrics": row})
        rows.append(row)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=Path("benchmarks/scenarios.json"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--split", choices=("dev", "eval"), default="dev")
    parser.add_argument("--templates", nargs="+")
    parser.add_argument(
        "--checkpoints", nargs="+", choices=NATIVE_CHECKPOINTS, default=tuple(NATIVE_CHECKPOINTS)
    )
    parser.add_argument(
        "--representations", nargs="+", choices=REPRESENTATIONS, default=REPRESENTATIONS
    )
    parser.add_argument("--methods", nargs="+", choices=(*METHODS, *ABLATIONS), default=METHODS)
    parser.add_argument("--repetitions", type=int, default=1)
    parser.add_argument("--world-seed", type=int, default=546)
    parser.add_argument("--backend", choices=("scripted", "langchain"), default="scripted")
    parser.add_argument("--model", help="provider:model for the langchain backend")
    args = parser.parse_args()
    if args.backend == "langchain" and not args.model:
        parser.error("--model is required for the langchain backend")

    def factory(_):
        return ScriptedBackend() if args.backend == "scripted" else LangChainBackend(args.model)

    run_checkpoints(
        args.dataset,
        args.output,
        factory,
        split=args.split,
        templates=args.templates,
        checkpoints=args.checkpoints,
        representations=args.representations,
        methods=args.methods,
        repetitions=args.repetitions,
        world_seed=args.world_seed,
    )
    summary = json.loads((args.output / "summary.json").read_text(encoding="utf-8"))
    print(
        f"{summary['qualified_episodes']}/{summary['planned_episodes']} episodes qualified; "
        f"{summary['provider_qualified_episodes']} provider-qualified. Results: {args.output}"
    )


if __name__ == "__main__":
    main()
