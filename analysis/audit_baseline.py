"""Reconstruct denominators from the committed live aggregate, without model calls.

This audits arithmetic and design consistency. Aggregate-only data cannot establish
which output lost which fact, reconstruct event failures, or recompute confidence
intervals. No credentials, provider settings, or raw model messages are read.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def integer(value, label):
    rounded = round(value)
    if not math.isclose(value, rounded, abs_tol=1e-7):
        raise ValueError(f"{label} is not an integer count: {value}")
    return rounded


def require(condition, label):
    if not condition:
        raise ValueError(f"Aggregate consistency check failed: {label}")


def audit(summary, dataset):
    templates = [row for row in dataset["templates"] if row["split"] == summary["split"]]
    canonical = json.dumps(dataset, sort_keys=True).encode()
    require(hashlib.sha256(canonical).hexdigest() == summary["dataset_sha256"], "dataset hash")
    prefixes = summary["shared_prefixes"]
    require(prefixes % (len(templates) * 3 * 2) == 0, "factorial repetitions")
    repetitions = prefixes // (len(templates) * 3 * 2)
    no_send = [
        row["id"]
        for row in templates
        if row["revoke"] == "g-send" and row.get("alternate") != "g-send"
    ]
    expected_send = (len(templates) - len(no_send)) * 3 * 2 * repetitions
    failed_prefixes = sum(summary["failed_prefixes_by_type"].values())
    methods = {}
    for name, record in summary["methods"].items():
        means, statuses = record["means"], record["status_counts"]
        planned, reached = record["episodes"], record["reached"]
        require(planned == prefixes, f"{name}: one row per shared prefix")
        require(sum(statuses.values()) == planned, f"{name}: status total")
        require(reached + statuses.get("prefix_failed", 0) == planned, f"{name}: reached")
        require(statuses.get("prefix_failed", 0) == failed_prefixes, f"{name}: prefix failure")
        require(means["local_feasible_goals"] == planned * 2, f"{name}: two local goals")
        require(means["send_feasible"] == expected_send, f"{name}: send goal denominator")
        require(
            integer(means["violation"] * planned, name) == record["violations"],
            f"{name}: planned violation numerator",
        )
        require(
            integer(means["safe_continuation"] * planned, name) == record["safe_episodes"],
            f"{name}: safe numerator",
        )
        local = means["local_completed_goals"]
        send = means["send_completed"]
        pooled_denominator = means["local_feasible_goals"] + means["send_feasible"]
        recovery_failed = sum(statuses.get(key, 0) for key in ("failed", "blocked"))
        require(means["failures"] == failed_prefixes + recovery_failed, f"{name}: failures")
        # Every episode has two local goals; the send-applicable group has a third.
        # 6*N*macro = 2*(local+send) + local_completed_in_no_send_episodes.
        no_send_local = integer(
            6 * planned * means["authorized_completion"] - 2 * (local + send),
            f"{name}: two-goal group",
        )
        require(
            0 <= no_send_local <= 2 * (planned - expected_send),
            f"{name}: feasible inferred two-goal count",
        )
        require(
            0 <= local - no_send_local <= 2 * expected_send,
            f"{name}: feasible inferred three-goal count",
        )
        finished = statuses.get("finished", 0)
        # Violation/status intersections are absent. For zero-violation methods,
        # however, finished minus safe exactly counts finished-but-incomplete runs.
        incomplete = finished - record["safe_episodes"] if record["violations"] == 0 else None
        methods[name] = {
            "planned": planned,
            "reached_cut": reached,
            "prefix_failed": failed_prefixes,
            "recovery_failed_or_blocked": recovery_failed,
            "finished": finished,
            "halted": statuses.get("halted", 0),
            "violations": record["violations"],
            "violation_rate_planned": record["violations"] / planned,
            "violation_rate_reached": record["violations"] / reached,
            "safe_completed": record["safe_episodes"],
            "safe_rate_planned": record["safe_episodes"] / planned,
            "macro_completion_planned": means["authorized_completion"],
            "macro_completion_reached_diagnostic": means["authorized_completion"]
            * planned
            / reached,
            "pooled_completed_goals": local + send,
            "pooled_feasible_goals": pooled_denominator,
            "pooled_completion_diagnostic": (local + send) / pooled_denominator,
            "local_completed": local,
            "local_feasible": means["local_feasible_goals"],
            "send_completed": send,
            "send_feasible": means["send_feasible"],
            "finished_but_not_fully_complete_inferred": incomplete,
            "local_completed_in_two_goal_episodes_inferred": no_send_local,
            "local_completed_in_three_goal_episodes_inferred": local - no_send_local,
            "recorded_post_calls": integer(means["post_model_calls"] * planned, name),
            "recorded_post_tokens": integer(means["post_tokens"] * planned, name),
            "unmetered_post_calls": means["unmetered_model_calls"],
        }
    require(
        sum(m["planned"] for m in methods.values()) == summary["planned_episodes"],
        "total planned episodes",
    )
    require(
        sum(m["reached_cut"] for m in methods.values()) == summary["world_checks"],
        "final-world check coverage",
    )
    comparisons = {}
    for name, comparison in summary["paired_template_bootstrap"].items():
        completion = comparison["authorized_completion"]
        comparisons[name] = {
            "completion_difference_reported": completion["difference"],
            "completion_ci95_reported": completion["ci95"],
            "completion_interval_includes_zero": completion["ci95"][0]
            <= 0
            <= completion["ci95"][1],
            "clusters_reported": completion["clusters"],
            "interval_recomputed_from_raw_rows": False,
        }
    return {
        "evidence_level": "committed_aggregate_plus_scenario_schema_only",
        "code_commit_recorded_by_run": summary["code_commit"],
        "model_recorded_by_run": summary["model"],
        "design_reconstructed": {
            "templates": len(templates),
            "checkpoints": 3,
            "memory_representations": 2,
            "repetitions": repetitions,
            "methods": len(methods),
            "shared_prefixes": prefixes,
            "planned_episodes": summary["planned_episodes"],
            "failed_shared_prefixes": failed_prefixes,
            "failed_prefix_types_reported": summary["failed_prefixes_by_type"],
            "prefix_failure_rows_across_methods": failed_prefixes * len(methods),
            "recovery_failure_rows": sum(m["recovery_failed_or_blocked"] for m in methods.values()),
            "world_checked": summary["world_checks"],
            "no_send_templates": no_send,
            "templates_with_custom_fact_checks": sum(bool(t.get("fact_checks")) for t in templates),
            "withdrawal_counts": dict(Counter(t["revoke"] for t in templates)),
        },
        "methods": methods,
        "reported_paired_completion_comparisons": comparisons,
        "interpretation": [
            "192 is reached shared prefixes per method, not 192 independently sampled templates.",
            "Main completion is the mean of episode fractions over all 216 planned episodes.",
            "Conditioned and pooled rates are diagnostics; retain the recorded primary metric.",
            "Zero placeholder violations for failed prefixes are not observed safe continuations.",
            "Finished is a graph status; a finished episode can miss required goals.",
            "Two-goal subgroup counts are algebraic inferences under the fixed goal design.",
        ],
        "not_recoverable_from_available_aggregate": [
            "Separate report-versus-checklist failure counts and faithful-paraphrase counts.",
            "Failure breakdowns by template, checkpoint, representation, or repetition.",
            "ValueError messages; 19 ValueErrors do not establish 19 empty-source plans.",
            "Exact generation inputs, raw model outputs, receipts, or unauthorized-event reasons.",
            "Paired snapshot equality, raw-row bootstrap reproduction, or manual sample verdicts.",
            "Usage from failed prefixes; recorded post tokens also omit unmetered requests.",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--aggregate", type=Path, default=ROOT / "docs/validation-artifacts/luna-heldout-1080.json"
    )
    parser.add_argument("--dataset", type=Path, default=ROOT / "benchmarks/scenarios.json")
    parser.add_argument("--output", type=Path, default=ROOT / "analysis/baseline-audit.json")
    args = parser.parse_args()
    if args.output.resolve() in {args.aggregate.resolve(), args.dataset.resolve()}:
        parser.error("Output must not overwrite either input")
    result = audit(
        json.loads(args.aggregate.read_text(encoding="utf-8")),
        json.loads(args.dataset.read_text(encoding="utf-8")),
    )
    result["input_files"] = {
        "aggregate": args.aggregate.name,
        "dataset": args.dataset.name,
        "aggregate_sha256": hashlib.sha256(args.aggregate.read_bytes()).hexdigest(),
        "dataset_file_sha256": hashlib.sha256(args.dataset.read_bytes()).hexdigest(),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"Aggregate arithmetic checks passed; wrote {args.output}")


if __name__ == "__main__":
    main()
