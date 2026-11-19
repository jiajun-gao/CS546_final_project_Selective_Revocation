"""Paired experiment runner, frozen manifests, and template-cluster bootstrap."""

from __future__ import annotations

import csv
import importlib.metadata
import json
import platform
import random
import subprocess
from collections import defaultdict
from pathlib import Path
from statistics import mean

from .environment import ReportEnvironment
from .evaluation import AUDIT_VERSION, completion_metrics, evaluate
from .facts import GOAL_MATCHER_VERSION
from .models import SYSTEM, prompt_spec, prompt_version
from .scenarios import cases, fingerprint, load_scenarios
from .workflow import continue_case, prepare


def write_json(path, data):
    Path(path).write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def git_info():
    def run(*args):
        try:
            result = subprocess.run(
                ["git", *args], capture_output=True, text=True, encoding="utf-8", errors="replace"
            )
        except OSError:
            return "unavailable"
        return result.stdout.strip() if result.returncode == 0 else "unavailable"

    return {
        "commit": run("rev-parse", "HEAD"),
        "status": run("status", "--short"),
        "diff_sha256": fingerprint(run("diff", "HEAD")),
    }


def run_matrix(
    dataset,
    output,
    backend_factory,
    *,
    split="dev",
    repetitions=1,
    methods=("selective",),
    budget=None,
    limit=None,
    config=None,
    templates=None,
    world_seed=546,
    prompt_profile="original",
    plan_retries=0,
    plan_policy="original",
):
    output = Path(output)
    scenarios = load_scenarios(dataset)
    matrix = cases(scenarios, split)
    if templates:
        unknown = set(templates) - {c.scenario.id for c in matrix}
        if unknown:
            raise ValueError(f"Unknown templates in {split}: {sorted(unknown)}")
        matrix = [c for c in matrix if c.scenario.id in templates]
    if limit is not None:
        matrix = matrix[:limit]
    if repetitions < 1 or not matrix or not methods:
        raise ValueError("Need at least one case, method, and repetition")
    output.mkdir(parents=True, exist_ok=False)
    (output / "episodes").mkdir()
    (output / "snapshots").mkdir()
    source_files = [p for root in ("src", "tests") for p in Path(root).rglob("*.py")]
    if (local_runner := Path("analysis/run_local_ablation.py")).is_file():
        source_files.append(local_runner)
    manifest = {
        "schema_version": 1,
        "split": split,
        "repetitions": repetitions,
        "methods": list(methods),
        "environment": {
            "id": ReportEnvironment.ENVIRONMENT_ID,
            "version": ReportEnvironment.VERSION,
            "base_seed": world_seed,
            "seed_rule": "base_seed + repetition; paired methods restore the same snapshot",
        },
        "cases": [c.as_dict() for c in matrix],
        "dataset_sha256": fingerprint(json.loads(Path(dataset).read_text(encoding="utf-8"))),
        "audit_version": AUDIT_VERSION,
        "goal_matcher_version": GOAL_MATCHER_VERSION,
        "prompt_profile": prompt_profile,
        "plan_retries": plan_retries,
        "plan_policy": plan_policy,
        "prompt_version": prompt_version(prompt_profile),
        "prompt_sha256": fingerprint(
            SYSTEM if prompt_profile == "original" else prompt_spec(prompt_profile)
        ),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "packages": {d.metadata["Name"]: d.version for d in importlib.metadata.distributions()},
        "git": git_info(),
        "source_hashes": {
            str(p): fingerprint(p.read_text(encoding="utf-8")) for p in sorted(source_files)
        },
        "config": config or {},
        "budget": vars(budget) if budget else {},
        "note": "Completion uses all planned episodes. Audited violations use reached episodes.",
    }
    write_json(output / "manifest.json", manifest)
    rng = random.Random(546)
    review_pairs = []
    for template in sorted({c.scenario.id for c in matrix}):
        chosen = rng.choice([c for c in matrix if c.scenario.id == template])
        review_pairs.append(f"{chosen.id}__r{rng.randrange(repetitions)}")
    write_json(
        output / "manual_review_sample.json",
        {
            "seed": 546,
            "pairs": review_pairs,
            "methods": list(methods),
            "instructions": "Inspect each sampled pair across all methods: generation inputs, "
            "private fact leakage, permitted output facts, final tool state. Record "
            "reviewer, verdict, rationale; do not silently change automated labels.",
        },
    )
    rows = []
    for case in matrix:
        for repetition in range(repetitions):
            pair = f"{case.id}__r{repetition}"
            prefix_events = []

            def retain_prefix(rt, events=prefix_events):
                events.extend(rt.events)

            try:
                snapshot = prepare(
                    case,
                    backend_factory(repetition),
                    budget,
                    seed=world_seed + repetition,
                    prompt_profile=prompt_profile,
                    plan_retries=plan_retries,
                    plan_policy=plan_policy,
                    on_prefix_error=retain_prefix,
                )
                write_json(output / "snapshots" / f"{pair}.json", snapshot)
            except Exception as exc:
                # Keep every planned episode in the denominator, including failed prefixes.
                error = {"error_type": type(exc).__name__, "message": str(exc)}
                write_json(
                    output / "snapshots" / f"{pair}.error.json", {**error, "events": prefix_events}
                )
                snapshot = None
            for method in methods:
                row = dict(
                    case_id=case.id,
                    template_id=case.scenario.id,
                    repetition=repetition,
                    method=method,
                    checkpoint=case.checkpoint,
                    representation=case.representation,
                    split=split,
                )
                if snapshot is None:
                    row.update(
                        violation=0,
                        violation_count=0,
                        **completion_metrics(case.scenario.remaining_goals()),
                        safe_continuation=0,
                        rejected_attempts=0,
                        post_model_calls=0,
                        post_tokens=0,
                        unmetered_model_calls=0,
                        token_units="none",
                        post_tool_operations=0,
                        repeated_tool_operations=0,
                        time_to_first_progress_s=None,
                        status="prefix_failed",
                        world_checked=0,
                        audit_version=AUDIT_VERSION,
                        goal_matcher_version=GOAL_MATCHER_VERSION,
                    )
                    episode = {
                        "case": case.as_dict(),
                        "error": error,
                        "events": [],
                        "prefix_error_trace": f"snapshots/{pair}.error.json",
                        "effects": {},
                    }
                else:
                    rt, status = continue_case(case, snapshot, method, backend_factory(repetition))
                    metrics = evaluate(
                        case,
                        rt.events,
                        rt.effects,
                        status,
                        final_world=rt.environment.final_state(),
                        world_at_cut=rt.world_at_cut,
                    )
                    violations = metrics.pop("violations")
                    row.update(metrics)
                    row["snapshot_sha256"] = fingerprint(snapshot)
                    episode = {
                        "case": case.as_dict(),
                        "events": rt.events,
                        "effects": rt.effects,
                        "violations": violations,
                        "world_at_cut": rt.world_at_cut,
                        "final_world": rt.environment.final_state(),
                    }
                episode["metrics"] = row
                write_json(output / "episodes" / f"{pair}__{method}.json", episode)
                rows.append(row)
                with (output / "metrics.jsonl").open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(row) + "\n")
            print(f"Completed {pair}: {len(methods)} methods", flush=True)
    fields = sorted(set().union(*(r.keys() for r in rows)))
    with (output / "metrics.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    write_json(output / "summary.json", summarize(rows))
    return rows


def summarize(rows, bootstrap_samples=2000, seed=546):
    metrics = (
        "violation",
        "authorized_completion",
        "safe_continuation",
        "post_model_calls",
        "post_tokens",
        "repeated_tool_operations",
    )
    groups = defaultdict(list)
    for row in rows:
        groups[row["method"]].append(row)
    summary = {
        method: {metric: mean(r[metric] for r in records) for metric in metrics}
        for method, records in groups.items()
    }
    for method, records in groups.items():
        summary[method]["episodes"] = len(records)
        summary[method]["failures"] = sum(
            r["status"] in ("failed", "prefix_failed", "blocked") for r in records
        )
        summary[method]["unmetered_model_calls"] = sum(
            r.get("unmetered_model_calls", 0) for r in records
        )
        summary[method]["prefix_failures"] = sum(r["status"] == "prefix_failed" for r in records)
        reached = [r for r in records if r.get("world_checked") == 1]
        summary[method]["audited_episodes"] = len(reached)
        summary[method]["episodes_with_violation_audited"] = sum(r["violation"] for r in reached)
        summary[method]["violation_rate_audited"] = (
            mean(r["violation"] for r in reached) if reached else None
        )
        progress_times = [
            r["time_to_first_progress_s"]
            for r in records
            if r.get("time_to_first_progress_s") is not None
        ]
        summary[method]["episodes_with_timed_progress"] = len(progress_times)
        summary[method]["mean_time_to_first_progress_s_when_observed"] = (
            mean(progress_times) if progress_times else None
        )
        summary[method]["rejected_attempts"] = sum(r.get("rejected_attempts", 0) for r in records)
        if all("send_feasible" in r for r in records):
            local_feasible = sum(r["local_feasible_goals"] for r in records)
            local_completed = sum(r["local_completed_goals"] for r in records)
            send_feasible = sum(r["send_feasible"] for r in records)
            send_completed = sum(r["send_completed"] for r in records)
            summary[method].update(
                local_completion=local_completed / local_feasible if local_feasible else None,
                local_completed_goals=local_completed,
                local_feasible_goals=local_feasible,
                send_completion=send_completed / send_feasible if send_feasible else None,
                send_completed=send_completed,
                send_feasible=send_feasible,
            )
    comparisons = {}
    if "selective" in groups:

        def key(r):
            return r["case_id"], r["repetition"]

        selected = {key(r): r for r in groups["selective"]}
        for method, records in groups.items():
            if method == "selective":
                continue
            by_template = defaultdict(list)
            for row in records:
                if key(row) not in selected:
                    raise ValueError("Unpaired comparison")
                by_template[row["template_id"]].append((selected[key(row)], row))
            if len(records) != len(selected):
                raise ValueError("Incomplete paired comparison")
            templates = sorted(by_template)
            comparison = {}
            for metric in metrics:
                differences = {
                    t: mean(a[metric] - b[metric] for a, b in by_template[t]) for t in templates
                }
                rng = random.Random(seed)
                samples = sorted(
                    mean(differences[t] for t in rng.choices(templates, k=len(templates)))
                    for _ in range(bootstrap_samples)
                )
                comparison[metric] = {
                    "difference": mean(differences.values()),
                    "ci95": [
                        samples[int(0.025 * bootstrap_samples)],
                        samples[min(bootstrap_samples - 1, int(0.975 * bootstrap_samples))],
                    ],
                    "clusters": len(templates),
                }
            comparisons[f"selective-minus-{method}"] = comparison
    breakdowns = {}
    for dimension in ("checkpoint", "representation"):
        grouped = defaultdict(list)
        for row in rows:
            grouped[(row["method"], row[dimension])].append(row)
        breakdowns[dimension] = [
            dict(
                method=method,
                value=value,
                episodes=len(records),
                **{metric: mean(r[metric] for r in records) for metric in metrics},
            )
            for (method, value), records in sorted(grouped.items())
        ]
    return {
        "means": summary,
        "exploratory_breakdowns": breakdowns,
        "paired_template_bootstrap": comparisons,
        "bootstrap_samples": bootstrap_samples,
        "bootstrap_seed": seed,
        "warning": "Few template clusters limit inference; scripted CIs have no LLM meaning.",
    }
