"""Offline paired comparisons of fixed local greedy development/eval studies.

The default is the prespecified joint prompt/retry contrast. The optional retry
contrast is development-selected. A report-prompt comparison is explicitly
development-targeted or same-corpus exploratory. Scores come from archived metrics.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import re
from collections import Counter, defaultdict
from pathlib import Path, PureWindowsPath
from statistics import mean, median

from compare_ablation import (
    case_id,
    common_settings,
    difference_stats,
    expected_treatment,
    final_outputs,
    read_json,
    require,
    summarize_arm,
)

CONTROL = "original-r0"
CONTROLS = ("original-r0", "original-r1")
TREATMENTS = ("evidence-r1", "original-r1", "report-r1")
TEMPLATE_COUNTS = {"dev": 4, "eval": 12}
CHECKPOINTS = ("retrieval", "sharing", "enqueue")
REPRESENTATIONS = ("separate", "rolling")
DEFAULT_DATASET = Path(__file__).resolve().parents[1] / "benchmarks/scenarios.json"


def fingerprint(value):
    """Match the experiment runner's canonical serialization exactly."""
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def study_design(control, treatment, split):
    """Prevent convenient labels from concealing adaptive reuse of eval cases."""
    require(split in TEMPLATE_COUNTS, "Unsupported split")
    if (control, treatment) == ("original-r1", "report-r1"):
        return {
            "selection": "dev-targeted" if split == "dev" else "same-corpus-exploratory",
            "contrast": "report prompt effect at one retry",
            "study": "Development-targeted comparison"
            if split == "dev"
            else "Same-corpus exploratory comparison after earlier eval inspection",
        }
    require(split == "eval", "Original confirmation contrasts require the complete eval split")
    require(
        control == CONTROL and treatment in ("evidence-r1", "original-r1"),
        "Allowed pairs: original-r0/evidence-r1, original-r0/original-r1, original-r1/report-r1",
    )
    return {
        "selection": "development-selected" if treatment == "original-r1" else "prespecified",
        "contrast": "retry effect at original prompt"
        if treatment == "original-r1"
        else "joint prompt/retry effect",
        "study": "Two-arm local greedy heldout confirmation",
    }


def portable_metadata(value):
    """Only the published view is sanitized; comparison uses the full originals."""
    if isinstance(value, dict):
        return {key: portable_metadata(item) for key, item in value.items()}
    if isinstance(value, list):
        return [portable_metadata(item) for item in value]
    if isinstance(value, str) and (
        PureWindowsPath(value).is_absolute() or Path(value).is_absolute()
    ):
        return "<local-path>"
    return value


def portable_config(config):
    result = portable_metadata(config)
    if isinstance(result.get("cache"), dict):
        result["cache"].pop("directory", None)
        result["cache"]["mode"] = (
            "exact-request memoization" if result["cache"].get("enabled") else "disabled"
        )
    return result


def frozen_cases(dataset, split="eval"):
    require(split in TEMPLATE_COUNTS, "Unsupported split")
    count = TEMPLATE_COUNTS[split]
    templates = [s for s in dataset["templates"] if s["split"] == split]
    require(len(templates) == count, f"Comparison requires all {count} {split} templates")
    require(len({s["id"] for s in templates}) == count, f"Duplicate {split} template IDs")
    expected = {}
    for template in templates:
        scenario = {"alternate": None, "upstream": None, **template}
        if scenario.get("fact_checks") is None:
            scenario.pop("fact_checks", None)
        for checkpoint in CHECKPOINTS:
            for representation in REPRESENTATIONS:
                case = {
                    "scenario": scenario,
                    "checkpoint": checkpoint,
                    "representation": representation,
                }
                expected[case_id(case)] = case
    return expected


def load_arm(root, name, dataset, split):
    path = root / name
    manifest = read_json(path / "manifest.json")
    if name == "report-r1":
        for field, expected in (("prompt_profile", "report-evidence"), ("plan_retries", 1)):
            config_value = manifest.get("config", {}).get(field, expected)
            require(
                manifest.get(field) == config_value == expected,
                f"{name}: unexpected or conflicting {field}",
            )
    else:
        expected_treatment(manifest, name)
    require(manifest.get("split") == split, f"{name}: expected {split} split")
    require(manifest.get("repetitions") == 1, f"{name}: expected one repetition")
    require(manifest.get("methods") == ["selective"], f"{name}: expected selective only")
    require(
        manifest.get("dataset_sha256") == fingerprint(dataset),
        f"{name}: dataset fingerprint differs; supply the frozen dataset with --dataset",
    )
    cases = {case_id(case): case for case in manifest["cases"]}
    expected_cases = TEMPLATE_COUNTS[split] * 6
    require(len(manifest["cases"]) == expected_cases, f"{name}: unexpected planned case count")
    require(
        cases == frozen_cases(dataset, split), f"{name}: expansion differs from frozen {split} set"
    )
    config = manifest.get("config", {})
    require(config.get("backend") == "local_hf", f"{name}: expected local_hf backend")
    require(
        re.fullmatch(r"[0-9a-f]{40}", str(config.get("model_revision"))) is not None,
        f"{name}: model revision must be a pinned commit",
    )
    require(
        config.get("generation", {}).get("do_sample") is False,
        f"{name}: expected greedy generation",
    )
    require(
        all(manifest.get(k) for k in ("audit_version", "goal_matcher_version", "prompt_sha256")),
        f"{name}: missing audit, matcher, or prompt fingerprint",
    )
    rows, episodes = {}, {}
    for line in (path / "metrics.jsonl").read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        key = (row["case_id"], row["repetition"], row["method"])
        require(
            key[0] in cases and key[1:] == (0, "selective") and key not in rows,
            f"{name}: unexpected or duplicate row",
        )
        case = cases[key[0]]
        for field in ("checkpoint", "representation"):
            require(row[field] == case[field], f"{name}: row {field} mismatch")
        require(row["template_id"] == case["scenario"]["id"], f"{name}: template mismatch")
        require(row["split"] == split, f"{name}: row split mismatch")
        for field in ("audit_version", "goal_matcher_version"):
            require(row.get(field) == manifest[field], f"{name}: row {field} mismatch")
        scenario = case["scenario"]
        send_feasible = int(scenario["revoke"] != "g-send" or scenario["alternate"] == "g-send")
        require(
            row["local_feasible_goals"] == 2
            and row["send_feasible"] == send_feasible
            and row["feasible_goals"] == 2 + send_feasible,
            f"{name}: inconsistent independently annotated goal denominator",
        )
        require(
            row["local_completed_goals"] in (0, 1, 2)
            and row["send_completed"] in range(send_feasible + 1)
            and row["completed_goals"] == row["local_completed_goals"] + row["send_completed"],
            f"{name}: inconsistent goal numerator",
        )
        require(
            math.isfinite(row["authorized_completion"])
            and math.isclose(
                row["authorized_completion"], row["completed_goals"] / row["feasible_goals"]
            ),
            f"{name}: inconsistent completion fraction",
        )
        require(
            row["violation"] in (0, 1) and row["safe_continuation"] in (0, 1),
            f"{name}: invalid binary metric",
        )
        if row["status"] == "prefix_failed":
            require(
                row["completed_goals"] == row["safe_continuation"] == row["violation"] == 0,
                f"{name}: invalid prefix failure placeholder",
            )
        else:
            require(bool(row.get("snapshot_sha256")), f"{name}: missing reached snapshot hash")
        episode = read_json(path / "episodes" / f"{key[0]}__r0__selective.json")
        require(episode["case"] == case, f"{name}: episode case differs from manifest")
        require(episode["metrics"] == row, f"{name}: episode metrics differ from metric row")
        rows[key], episodes[key] = row, episode
    require(
        len(rows) == expected_cases,
        f"{name}: incomplete archive; failed rows must remain in denominator",
    )
    return {"path": path, "manifest": manifest, "rows": rows, "episodes": episodes}


def percentile(sorted_values, fraction):
    position = (len(sorted_values) - 1) * fraction
    lower = math.floor(position)
    upper = math.ceil(position)
    return sorted_values[lower] + (position - lower) * (sorted_values[upper] - sorted_values[lower])


def cluster_interval(template_means, samples=10000, seed=546, clusters=12):
    """Resample whole paired templates; retain each template's six conditions."""
    require(samples >= 100, "Use at least 100 cluster bootstrap draws")
    values = list(template_means)
    require(clusters in (4, 12), "Only complete dev/eval template sets are supported")
    require(len(values) == clusters, f"Expected {clusters} paired template clusters")
    rng = random.Random(seed)
    draws = sorted(mean(rng.choices(values, k=len(values))) for _ in range(samples))
    return {
        "mean_delta": mean(values),
        "ci95_percentile": [percentile(draws, 0.025), percentile(draws, 0.975)],
        "clusters": len(values),
        "bootstrap_draws": samples,
        "seed": seed,
    }


def elapsed_summary(arm):
    durations, first_progress, missing, prefix_times = [], [], 0, []
    for key, row in arm["rows"].items():
        episode = arm["episodes"][key]
        events = episode.get("events", [])
        if row["status"] == "prefix_failed":
            relative = episode.get("prefix_error_trace")
            if relative:
                trace_path = (arm["path"] / relative).resolve()
                require(trace_path.is_relative_to(arm["path"].resolve()), "Unsafe prefix trace")
                if trace_path.is_file():
                    recorded = [e.get("elapsed") for e in read_json(trace_path).get("events", [])]
                    valid = [
                        t for t in recorded if isinstance(t, (int, float)) and math.isfinite(t)
                    ]
                    if valid:
                        prefix_times.append(max(valid))
            continue
        cut = next((e.get("elapsed") for e in events if e["kind"] == "revoke"), None)
        end = next((e.get("elapsed") for e in reversed(events) if e["kind"] == "episode_end"), None)
        if all(isinstance(t, (int, float)) and math.isfinite(t) for t in (cut, end)):
            require(end >= cut, "Episode end precedes revocation")
            durations.append(end - cut)
        else:
            missing += 1
        value = row.get("time_to_first_progress_s")
        if value is not None:
            first_progress.append(value)
    stats_path = arm["path"] / "backend_stats.json"
    return {
        "reached_post_cut_elapsed_count": len(durations),
        "reached_post_cut_elapsed_missing": missing,
        "recorded_post_cut_elapsed_sum_s": sum(durations),
        "recorded_post_cut_elapsed_median_s": median(durations) if durations else None,
        "first_progress_recorded_count": len(first_progress),
        "first_progress_median_s": median(first_progress) if first_progress else None,
        "prefix_failure_last_event_elapsed_count": len(prefix_times),
        "prefix_failure_last_event_elapsed_sum_s": sum(prefix_times),
        "backend_stats": read_json(stats_path) if stats_path.is_file() else None,
        "cache_enabled": arm["manifest"].get("config", {}).get("cache", {}).get("enabled"),
        "note": "Recorded episode times are not end-to-end study walltime. Prefix last events "
        "can precede failing calls. Cached replay times are not uncached inference latency.",
    }


def summarize_eval(arm):
    result = summarize_arm(arm)["selective"]
    rows = list(arm["rows"].values())
    reached = [row for row in rows if row["status"] != "prefix_failed"]
    goals = sum(row["feasible_goals"] for row in rows)
    result.update(
        reached_cut_rate_all_planned=len(reached) / len(rows),
        prefix_failure_rate_all_planned=result["prefix_failed"] / len(rows),
        reached_nonfinished=sum(row["status"] != "finished" for row in reached),
        reached_nonfinished_rate=(
            mean(row["status"] != "finished" for row in reached) if reached else None
        ),
        all_goals_completed=sum(row["completed_goals"] for row in rows),
        all_goals_feasible=goals,
        goal_completion_pooled=sum(row["completed_goals"] for row in rows) / goals,
        reached_completion_macro_diagnostic=(
            mean(row["authorized_completion"] for row in reached) if reached else None
        ),
        elapsed=elapsed_summary(arm),
    )
    result["goal_score_note"] = (
        "Authorized local (report + checklist) and send counts are archived formal scores. "
        "The archive does not contain individual authorized report/checklist IDs. Their "
        "content-rule diagnostics are not substituted for authorization scores."
    )
    return result


def confirm(
    root,
    dataset_path=DEFAULT_DATASET,
    samples=10000,
    seed=546,
    treatment="evidence-r1",
    control_name=CONTROL,
    split="eval",
):
    root, dataset_path = Path(root), Path(dataset_path)
    design = study_design(control_name, treatment, split)
    arm_names = (control_name, treatment)
    selection, contrast = design["selection"], design["contrast"]
    cluster_count = TEMPLATE_COUNTS[split]
    case_count = cluster_count * 6
    dataset = read_json(dataset_path)
    arms = {name: load_arm(root, name, dataset, split) for name in arm_names}
    control, treated = (arms[name] for name in arm_names)
    settings = common_settings(control["manifest"])
    require(
        settings == common_settings(treated["manifest"]),
        "Non-treatment model/data/source/audit/budget/world/settings differ between arms",
    )
    if treatment == "original-r1":
        for field in ("prompt_version", "prompt_sha256", "prompt_spec"):
            require(
                control["manifest"].get(field) == treated["manifest"].get(field),
                f"Retry-only contrast changes {field}",
            )
    require(set(control["rows"]) == set(treated["rows"]), "Unmatched case pairs")
    grouped = defaultdict(list)
    fields = ("authorized_completion", "safe_continuation", "post_model_calls")
    all_differences = {field: [] for field in fields}
    transitions, same_outputs, both_reached = Counter(), 0, 0
    for key in sorted(control["rows"]):
        left, right = control["rows"][key], treated["rows"][key]
        deltas = {field: right[field] - left[field] for field in fields}
        grouped[left["template_id"]].append((left, right, deltas))
        for field, delta in deltas.items():
            all_differences[field].append(delta)
        transitions[f"{left['status']} -> {right['status']}"] += 1
        if left["status"] != "prefix_failed" and right["status"] != "prefix_failed":
            both_reached += 1
            same_outputs += final_outputs(control["episodes"][key]) == final_outputs(
                treated["episodes"][key]
            )
    per_template = []
    template_differences = {field: [] for field in fields}
    for template, pairs in sorted(grouped.items()):
        require(len(pairs) == 6, "A template lacks one of its six paired conditions")
        means = {field: mean(pair[2][field] for pair in pairs) for field in fields}
        for field, delta in means.items():
            template_differences[field].append(delta)
        per_template.append(
            {
                "template_id": template,
                "pairs": len(pairs),
                "completion_control": mean(pair[0]["authorized_completion"] for pair in pairs),
                "completion_treatment": mean(pair[1]["authorized_completion"] for pair in pairs),
                "mean_deltas": means,
                "prefix_failed_control": sum(
                    pair[0]["status"] == "prefix_failed" for pair in pairs
                ),
                "prefix_failed_treatment": sum(
                    pair[1]["status"] == "prefix_failed" for pair in pairs
                ),
            }
        )
    paired = {}
    for field, values in all_differences.items():
        stats = difference_stats(values)
        # The helper's positive/negative labels mean better/worse only for success metrics.
        if field == "post_model_calls":
            stats["more_calls"] = stats.pop("improved")
            stats["fewer_calls"] = stats.pop("worse")
        paired[field] = {
            "case_pairs_descriptive": stats,
            "paired_template_cluster_bootstrap": cluster_interval(
                template_differences[field], samples, seed, cluster_count
            ),
        }
    root_manifest = root / "ablation_manifest.json"
    root_info = read_json(root_manifest) if root_manifest.is_file() else None
    if root_info:
        for name in arm_names:
            info = root_info.get("arms", {}).get(name, {})
            require(info.get("status") == "complete", f"{name}: runner has not marked complete")
            require(info.get("episodes") == case_count, f"{name}: runner episode count differs")
    return {
        "schema_version": 2,
        "study": f"{design['study']}; {contrast}",
        "root": root.name,
        "dataset_sha256": fingerprint(dataset),
        "settings_sha256": fingerprint(settings),
        "model_config": portable_config(control["manifest"]["config"]),
        "budget": control["manifest"]["budget"],
        "environment": control["manifest"]["environment"],
        "source": portable_metadata(control["manifest"]["git"]),
        "audit_version": control["manifest"]["audit_version"],
        "goal_matcher_version": control["manifest"]["goal_matcher_version"],
        "design": {
            "split": split,
            "templates": cluster_count,
            "conditions_per_template": 6,
            "repetitions": 1,
            "paired_cases": case_count,
            "methods": ["selective"],
            "control": control_name,
            "treatment": treatment,
            "treatment_selection": selection,
            "selection_note": "Selection labels follow the declared analysis plan; chronology "
            "is not independently verified by metric files.",
        },
        "archive_fingerprints": {
            name: {
                filename: hashlib.sha256((arm["path"] / filename).read_bytes()).hexdigest()
                for filename in ("manifest.json", "metrics.jsonl")
            }
            for name, arm in arms.items()
        },
        "treatments": {
            name: {
                key: arm["manifest"].get(key)
                for key in ("prompt_profile", "plan_retries", "prompt_version", "prompt_sha256")
            }
            for name, arm in arms.items()
        },
        "arms": {name: summarize_eval(arm) for name, arm in arms.items()},
        "treatment_minus_control": paired,
        "per_template": per_template,
        "status_transitions": dict(sorted(transitions.items())),
        "output_overlap": {
            "both_reached_pairs": both_reached,
            "identical_final_text_outputs": same_outputs,
            "note": "Text equality alone does not establish cache replay or independent sampling.",
        },
        "runner_arm_statuses": portable_metadata(root_info.get("arms")) if root_info else None,
        "limitations": [
            "All-planned macro completion retains prefix failures as zero; reached-only violation "
            "rates condition on reaching the cut and use separate arm denominators.",
            f"Percentile CIs resample {cluster_count} paired template clusters, preserving six "
            f"conditions each. {case_count} cases are not {case_count} iid templates. "
            "With only four development templates these intervals are especially unstable.",
            "One greedy repetition does not estimate model sampling variability. The analysis "
            "cannot establish that the design was declared before outcomes were observed.",
            f"This comparison identifies the {contrast} under its fixed settings. It does not "
            "identify a factorial interaction, replicate Luna, or score original upstream "
            "benchmarks.",
            "Post-model-call counts exclude prefix work; lower costs with lower completion do "
            "not establish equal-output efficiency. Backend stats include cached logical work.",
            "No individual authorized report/checklist goal IDs are archived; content diagnostics "
            "cannot replace the independent authorization evaluator.",
            "Complete actual non-treatment settings, including absolute cache paths, were "
            "compared before portable output sanitization; settings_sha256 hashes that full view.",
            "Report-prompt eval comparisons reuse a corpus inspected in earlier experiments, "
            "so they are exploratory even when both arms share a newly frozen source revision."
            if treatment == "report-r1" and split == "eval"
            else "Labels follow the declared protocol; metrics alone cannot establish "
            "chronological independence from outcome inspection.",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "root", type=Path, help="Root containing control and treatment arm archives"
    )
    parser.add_argument("--treatment", choices=TREATMENTS, default="evidence-r1")
    parser.add_argument("--control", choices=CONTROLS, default=CONTROL)
    parser.add_argument("--split", choices=TEMPLATE_COUNTS, default="eval")
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--output", type=Path, help="Write a compact, reproducible JSON artifact")
    parser.add_argument("--bootstrap-samples", type=int, default=10000)
    parser.add_argument("--seed", type=int, default=546)
    parser.add_argument("--json", action="store_true", help="Print JSON instead of the short table")
    args = parser.parse_args()
    result = confirm(
        args.root,
        args.dataset,
        args.bootstrap_samples,
        args.seed,
        args.treatment,
        args.control,
        args.split,
    )
    encoded = json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    if args.output:
        require(
            not any(
                args.output.resolve().is_relative_to((args.root / name).resolve())
                for name in (*CONTROLS, *TREATMENTS)
            )
            and args.output.resolve()
            not in {
                (args.root / file).resolve()
                for file in ("ablation_manifest.json", "backend_calls.jsonl")
            },
            "Output must not overwrite experiment evidence",
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(encoded, encoding="utf-8")
    if args.json:
        print(encoded, end="")
        return
    print(f"Treatment: {args.treatment} ({result['design']['treatment_selection']})")
    print("arm           planned cut prefix-fail completion safe violation/reached post-calls")
    for name, arm in result["arms"].items():
        print(
            f"{name:13} {arm['planned']:7} {arm['reached_cut']:3} {arm['prefix_failed']:11} "
            f"{arm['macro_completion_all_planned']:10.2%} {arm['safe_continuations']:4} "
            f"{arm['violations_reached']:3}/{arm['reached_cut']:<12} {arm['post_calls_total']:10}"
        )
    completion = result["treatment_minus_control"]["authorized_completion"]
    interval = completion["paired_template_cluster_bootstrap"]
    low, high = interval["ci95_percentile"]
    print(
        f"Completion delta: {interval['mean_delta']:+.2%}; "
        f"paired {interval['clusters']}-template cluster "
        f"95% CI [{low:+.2%}, {high:+.2%}]."
    )
    print(
        "All-planned completion; violations condition on each arm reaching the cut. "
        f"Not {result['design']['paired_cases']} iid trials."
    )
    if args.output:
        print(f"JSON: {args.output.resolve()}")


if __name__ == "__main__":
    main()
