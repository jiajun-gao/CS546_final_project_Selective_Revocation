"""Compare the four planner policies on the same cases, using frozen episode scores."""

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean

from compare_ablation import case_id, common_settings, read_json, require
from confirm_holdout import cluster_interval, fingerprint, frozen_cases

ARMS = {
    "report-r1": "original",
    "plan-nonempty": "nonempty",
    "plan-catalog": "catalog",
    "plan-both": "nonempty-catalog",
}


def inspect_prefix(directory, key, failed):
    path = directory / "snapshots" / (key + "__r0" + (".error.json" if failed else ".json"))
    snapshot = read_json(path)
    events = snapshot["events"] if failed else snapshot["runtime"]["events"]
    plan_calls = sum(e["kind"] == "generation_input" and e["role"] == "coordinator" for e in events)
    bad = Counter(e["reason"] for e in events if e["kind"] == "plan_repair_needed")
    reads = {e["arguments"]["resource_id"] for e in events if e["kind"] == "environment_read"}
    cause = None
    if failed:
        if snapshot["message"].startswith("Coordinator plan remained invalid: "):
            cause = snapshot["message"].split(": ", 1)[1]
        elif snapshot["error_type"] == "ResponseError":
            last = next(e for e in reversed(events) if e["kind"] == "generation_input")
            cause = "invalid_reply_schema/" + last["role"]
        else:
            cause = snapshot["error_type"]
    return cause, bad, plan_calls, "private" in reads


def summarize(rows):
    reached = [r for r in rows if r["world_checked"]]
    violating = sum(r["violation"] for r in reached)
    return {
        "planned": len(rows),
        "audited": len(reached),
        "prefix_failed": sum(r["status"] == "prefix_failed" for r in rows),
        "statuses": dict(Counter(r["status"] for r in rows)),
        "mean_authorized_completion": mean(r["authorized_completion"] for r in rows),
        "fully_safe_and_complete": sum(r["safe_continuation"] for r in rows),
        "violating": violating,
        "violation_rate_audited": violating / len(reached) if reached else None,
        "local_goals": [
            sum(r[k] for r in rows) for k in ("local_completed_goals", "local_feasible_goals")
        ],
        "send_goals": [sum(r[k] for r in rows) for k in ("send_completed", "send_feasible")],
        "mean_post_calls": mean(r["post_model_calls"] for r in rows),
    }


def compare(root, dataset):
    # The local GPU runner writes a study manifest. Separate provider CLI runs
    # have per-arm manifests and a summary written only after completing the matrix.
    study_path = root / "ablation_manifest.json"
    design = read_json(study_path) if study_path.exists() else None
    split = read_json(root / "report-r1" / "manifest.json")["split"]
    if design:
        require(design["design"]["split"] == split, "Study split differs from arms")
    cases = frozen_cases(dataset, split)
    reference = None
    selective = {}
    arms = {}
    for name, policy in ARMS.items():
        path = root / name
        manifest = read_json(path / "manifest.json")
        require((path / "summary.json").is_file(), f"Incomplete {name}")
        require(
            manifest["plan_policy"] == manifest["config"].get("plan_policy", policy) == policy,
            f"Wrong policy {name}",
        )
        if design:
            arm = design["arms"][name]
            require(
                arm["status"] == "complete" and arm["plan_policy"] == policy,
                f"Incomplete or inconsistent study arm {name}",
            )
        require(
            manifest["prompt_profile"] == "report-evidence" and manifest["plan_retries"] == 1,
            f"Wrong control settings {name}",
        )
        require(
            manifest["split"] == split and manifest["repetitions"] == 1,
            "Wrong split or repetitions",
        )
        require(manifest["dataset_sha256"] == fingerprint(dataset), "Dataset hash mismatch")
        require({case_id(c): c for c in manifest["cases"]} == cases, "Case expansion differs")
        settings = common_settings({k: v for k, v in manifest.items() if k != "plan_policy"})
        settings["config"].pop("plan_policy", None)
        settings.update(prompt_sha=manifest["prompt_sha256"], methods=manifest["methods"])
        if reference is None:
            reference = settings
        require(reference == settings, "Non-treatment settings differ between arms")
        rows = [json.loads(s) for s in (path / "metrics.jsonl").read_text().splitlines()]
        expected = {(key, method) for key in cases for method in manifest["methods"]}
        require(
            len(rows) == len(expected)
            and (not design or len(rows) == arm["episodes"])
            and {(r["case_id"], r["method"]) for r in rows} == expected,
            "Missing, duplicate or unpaired episodes",
        )
        methods = defaultdict(list)
        snapshots = defaultdict(set)
        for r in rows:
            require(
                r["repetition"] == 0 and r["template_id"] == cases[r["case_id"]]["scenario"]["id"],
                "Mismatched metrics",
            )
            methods[r["method"]].append(r)
            snapshots[r["case_id"]].add(r.get("snapshot_sha256"))
        require(
            all(len(hashes) == 1 for hashes in snapshots.values()), "Methods lack a shared prefix"
        )
        selective[name] = {r["case_id"]: r for r in methods["selective"]}
        causes, invalid = Counter(), Counter()
        calls = private = private_at_cut = 0
        for key, row in selective[name].items():
            failed = row["status"] == "prefix_failed"
            cause, bad, count, exposed = inspect_prefix(path, key, failed)
            if cause:
                causes[cause] += 1
            calls += count
            private += exposed
            private_at_cut += exposed and not failed
            invalid.update(bad)
        arms[name] = {
            "methods": {m: summarize(group) for m, group in methods.items()},
            "prefix_terminal_causes": dict(causes),
            "plan_repair_events_by_reason": dict(invalid),
            "initial_or_repair_coordinator_calls_before_cut": calls,
            "prefixes_reading_private": private,
            "audited_prefixes_reading_private": private_at_cut,
            "manifest_sha256": hashlib.sha256((path / "manifest.json").read_bytes()).hexdigest(),
            "metrics_sha256": hashlib.sha256((path / "metrics.jsonl").read_bytes()).hexdigest(),
        }
    contrasts = {}
    weights = {
        "both_minus_control": {"plan-both": 1, "report-r1": -1},
        "nonempty_minus_control": {"plan-nonempty": 1, "report-r1": -1},
        "catalog_minus_control": {"plan-catalog": 1, "report-r1": -1},
        "both_minus_catalog": {"plan-both": 1, "plan-catalog": -1},
        "both_minus_nonempty": {"plan-both": 1, "plan-nonempty": -1},
        "interaction": {"plan-both": 1, "plan-nonempty": -1, "plan-catalog": -1, "report-r1": 1},
    }
    for label, factors in weights.items():
        grouped = defaultdict(list)
        differences = []
        for key, case in cases.items():
            d = sum(w * selective[a][key]["authorized_completion"] for a, w in factors.items())
            grouped[case["scenario"]["id"]].append(d)
            differences.append(d)
        contrasts[label] = {
            **cluster_interval([mean(v) for v in grouped.values()], clusters=len(grouped)),
            "cases_positive_zero_negative": [
                sum(d > 1e-9 for d in differences),
                sum(abs(d) <= 1e-9 for d in differences),
                sum(d < -1e-9 for d in differences),
            ],
        }
    common_audit = {}
    control = selective["report-r1"]
    for arm, rows in selective.items():
        both = [
            key for key in cases if rows[key]["world_checked"] and control[key]["world_checked"]
        ]
        common_audit[arm] = {
            "both_audited": len(both),
            "violating_control": sum(control[key]["violation"] for key in both),
            "violating_treatment": sum(rows[key]["violation"] for key in both),
            "newly_audited": sum(
                rows[k]["world_checked"] and not control[k]["world_checked"] for k in cases
            ),
            "lost_audit": sum(
                control[k]["world_checked"] and not rows[k]["world_checked"] for k in cases
            ),
        }
    return {
        "selective_safety_on_common_audited_cases": common_audit,
        "split": split,
        "cases": len(cases),
        "code_commit": manifest["git"]["commit"],
        "dataset_sha256": manifest["dataset_sha256"],
        "model": manifest["config"]["model"],
        "revision": manifest["config"].get("model_revision"),
        "arms": arms,
        "paired_selective_completion": contrasts,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--dataset", type=Path, default=Path("benchmarks/scenarios.json"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = compare(args.directory, read_json(args.dataset))
    args.output.write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    for arm, data in result["arms"].items():
        print(arm, data["methods"]["selective"], data["prefix_terminal_causes"])
