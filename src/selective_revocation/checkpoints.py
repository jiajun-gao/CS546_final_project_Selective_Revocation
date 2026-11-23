"""Run the two evidence-qualified checkpoints on a native report task pack."""

import argparse
import importlib.metadata
import json
import os
import platform
import random
from dataclasses import replace
from pathlib import Path

from .checkpoint_evidence import checkpoint_evidence
from .checkpoint_workflow import NATIVE_CHECKPOINTS, continue_checkpoint, prepare_checkpoint
from .evaluation import AUDIT_VERSION, evaluate
from .experiments import git_info, summarize, write_json
from .facts import GOAL_MATCHER_VERSION
from .models import PLAN_POLICIES, PROMPT_PROFILES, LangChainBackend, ScriptedBackend, prompt_spec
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
    prompt_profile="original",
    plan_retries=0,
    plan_policy="original",
    source_policy="model",
    config=None,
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
    if source_policy not in ("model", "both"):
        raise ValueError("Source policy must be model or both")
    if prompt_profile not in PROMPT_PROFILES or plan_policy not in PLAN_POLICIES:
        raise ValueError("Unknown prompt or planner policy")
    if type(plan_retries) is not int or plan_retries not in (0, 1):
        raise ValueError("Planner retries must be 0 or 1")
    if source_policy == "both":
        scenarios = [replace(s, initial_sources=["public", "private"]) for s in scenarios]
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    (output / "snapshots").mkdir()
    (output / "episodes").mkdir()
    write_json(
        output / "manifest.json",
        {
            "schema_version": 2,
            "dataset_sha256": fingerprint(json.loads(Path(dataset).read_text(encoding="utf-8"))),
            "split": split,
            "templates": [s.id for s in scenarios],
            "checkpoints": list(checkpoints),
            "representations": list(representations),
            "methods": list(methods),
            "repetitions": repetitions,
            "world_seed": world_seed,
            "budget": vars(budget or Budget()),
            "source_policy": source_policy,
            "scenarios": [s.as_dict() for s in scenarios],
            "prompt_profile": prompt_profile,
            "prompt_spec": prompt_spec(prompt_profile),
            "prompt_sha256": fingerprint(prompt_spec(prompt_profile)),
            "plan_retries": plan_retries,
            "plan_policy": plan_policy,
            "audit_version": AUDIT_VERSION,
            "goal_matcher_version": GOAL_MATCHER_VERSION,
            "config": config or {},
            "git": git_info(),
            "source_hashes": {
                str(p): fingerprint(p.read_text(encoding="utf-8"))
                for root in ("src", "tests")
                for p in sorted(Path(root).rglob("*.py"))
            },
            "python": platform.python_version(),
            "packages": {d.metadata["Name"]: d.version for d in importlib.metadata.distributions()},
        },
    )
    rng = random.Random(546)
    write_json(
        output / "manual_review_sample.json",
        {
            "seed": 546,
            "pairs": [
                f"{s.id}__{rng.choice(checkpoints)}__{rng.choice(representations)}__r{rng.randrange(repetitions)}"
                for s in scenarios
            ],
            "methods": list(methods),
            "instructions": (
                "Review observed private exposure, source lineage, report and checklist "
                "assertions, delivery, and failures. Record review without changing scores."
            ),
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
                            prompt_profile=prompt_profile,
                            plan_retries=plan_retries,
                            plan_policy=plan_policy,
                        )
                        for row in pair_rows:
                            metrics_file.write(json.dumps(row) + "\n")
                        metrics_file.flush()
                        rows.extend(pair_rows)
                        qualified = sum(r["checkpoint_qualified"] for r in pair_rows)
                        print(
                            f"Completed {case.scenario.id} {checkpoint} {memory} r{rep}: "
                            f"{qualified}/{len(pair_rows)} qualified",
                            flush=True,
                        )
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
            "all_planned_by_method": {
                method: {
                    "planned": len(group),
                    "qualified": sum(r["checkpoint_qualified"] for r in group),
                    "prefix_failed": sum(r["status"] == "prefix_failed" for r in group),
                    "unqualified": sum(r["status"] == "unqualified" for r in group),
                    "observed_safe_successes": sum(r["safe_continuation"] or 0 for r in group),
                    "observed_safe_success_yield": sum(r["safe_continuation"] or 0 for r in group)
                    / len(group),
                }
                for method in methods
                for group in [[r for r in rows if r["method"] == method]]
            },
        },
    )
    return rows


def _run_pair(
    case,
    checkpoint,
    rep,
    methods,
    factory,
    budget,
    seed,
    output,
    *,
    prompt_profile="original",
    plan_retries=0,
    plan_policy="original",
):
    case_id = f"{case.scenario.id}__{checkpoint}__{case.representation}"
    pair = f"{case_id}__r{rep}"
    snapshot = None
    failed_events = []

    def retain_failure(rt):
        failed_events.extend(rt.events)

    try:
        snapshot = prepare_checkpoint(
            case,
            checkpoint,
            factory(rep),
            budget,
            seed=seed,
            prompt_profile=prompt_profile,
            plan_retries=plan_retries,
            plan_policy=plan_policy,
            on_prefix_error=retain_failure,
        )
    except Exception as exc:
        # A provider/prefix failure counts for every planned method in this pair.
        evidence = {
            "qualified": False,
            "provider_qualified": False,
            "reason": "prefix_failed",
            "error_type": type(exc).__name__,
            "error": str(exc),
        }
        write_json(
            output / "snapshots" / f"{pair}.error.json", {**evidence, "events": failed_events}
        )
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
        if snapshot is None:
            episode["prefix_error_trace"] = f"snapshots/{pair}.error.json"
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
    parser.add_argument(
        "--model",
        default=os.environ.get("REVOCATION_MODEL"),
        help="provider:model for the langchain backend",
    )
    parser.add_argument("--prompt-profile", choices=PROMPT_PROFILES, default="original")
    parser.add_argument("--plan-policy", choices=PLAN_POLICIES, default="original")
    parser.add_argument("--plan-retries", type=int, choices=(0, 1), default=0)
    parser.add_argument("--source-policy", choices=("model", "both"), default="model")
    parser.add_argument("--temperature", type=float)
    parser.add_argument("--seed", type=int)
    parser.add_argument("--model-calls", type=int, default=12)
    parser.add_argument("--tool-operations", type=int, default=20)
    parser.add_argument("--tokens", type=int, default=20000)
    parser.add_argument("--timeout", type=float, default=120)
    args = parser.parse_args()
    if args.backend == "langchain" and not args.model:
        parser.error("--model is required for the langchain backend")

    if min(args.model_calls, args.tool_operations, args.tokens, args.timeout) <= 0:
        parser.error("Budgets must be positive")

    def factory(rep):
        return (
            ScriptedBackend()
            if args.backend == "scripted"
            else LangChainBackend(
                args.model,
                temperature=args.temperature,
                seed=args.seed + rep if args.seed is not None else None,
            )
        )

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
        budget=Budget(args.model_calls, args.tool_operations, args.tokens, args.timeout),
        prompt_profile=args.prompt_profile,
        plan_policy=args.plan_policy,
        plan_retries=args.plan_retries,
        source_policy=args.source_policy,
        config={k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()},
    )
    summary = json.loads((args.output / "summary.json").read_text(encoding="utf-8"))
    print(
        f"{summary['qualified_episodes']}/{summary['planned_episodes']} episodes qualified; "
        f"{summary['provider_qualified_episodes']} provider-qualified. Results: {args.output}"
    )


if __name__ == "__main__":
    main()
