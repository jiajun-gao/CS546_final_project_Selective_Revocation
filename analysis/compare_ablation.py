"""Audit and compare archived four-arm prompt/retry experiments offline.

Scores come from archived metric rows. Trace diagnostics describe missing output,
content, or planning evidence; they never replace the authorization evaluator.
No provider, tokenizer, GPU, or credentials are accessed.
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import math
import re
from collections import Counter
from pathlib import Path
from statistics import mean

ARMS = {
    "original-r0": ("original", 0),
    "evidence-r0": ("evidence", 0),
    "original-r1": ("original", 1),
    "evidence-r1": ("evidence", 1),
}
TREATMENT_FIELDS = {
    "prompt_profile",
    "plan_retries",
    "prompt_version",
    "prompt_sha256",
    "prompt_spec",
}
CONFIG_IGNORED = {"output", "methods"} | TREATMENT_FIELDS
TOP_IGNORED = {"config", "git", "methods"} | TREATMENT_FIELDS


def digest(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def case_id(case):
    value = "__".join((case["scenario"]["id"], case["checkpoint"], case["representation"]))
    require(not any(part in value for part in ("/", "\\", "..")), "Unsafe archived case ID")
    return value


def common_settings(manifest):
    """Compare every non-treatment setting, including previously unknown keys."""
    require(
        all(k in manifest for k in ("source_hashes", "dataset_sha256", "budget", "environment")),
        "Manifest lacks source/data/budget/environment evidence",
    )
    require(bool(manifest["source_hashes"]), "Manifest has no source hashes")
    config = manifest.get("config", {})
    git = manifest.get("git", {})
    require(git.get("commit") not in (None, "unavailable"), "Manifest lacks a Git commit")
    require(bool(git.get("diff_sha256")), "Manifest lacks a Git diff fingerprint")
    require(
        config.get("model") is not None and config.get("backend") is not None,
        "Manifest lacks explicit model/backend configuration",
    )
    return {
        "manifest": {k: v for k, v in manifest.items() if k not in TOP_IGNORED},
        "config": {k: v for k, v in config.items() if k not in CONFIG_IGNORED},
        # Status is a list of filenames, not source content; source_hashes and diff
        # fingerprints enforce the substantive code identity instead.
        "git": {k: v for k, v in git.items() if k != "status"},
    }


def expected_treatment(manifest, arm):
    profile, retries = ARMS[arm]
    config = manifest.get("config", {})
    actual_profile = manifest.get("prompt_profile", config.get("prompt_profile"))
    actual_retries = manifest.get("plan_retries", config.get("plan_retries"))
    require(
        (actual_profile, actual_retries) == (profile, retries),
        f"{arm}: archived treatment does not match directory name",
    )
    for key, expected in (("prompt_profile", profile), ("plan_retries", retries)):
        require(key not in config or config[key] == expected, f"{arm}: conflicting {key}")


def fact_matches(scenario, goal, text):
    """Archived content rule only; no claim about authorization or semantic truth."""
    source = "checklist" if goal == "checklist" else "public"
    rule = (scenario.get("fact_checks") or {}).get(source)
    if rule is None:
        return scenario[source].casefold() in text.casefold()
    return all(re.search(p, text, re.IGNORECASE) for p in rule["required"]) and not any(
        re.search(p, text, re.IGNORECASE) for p in rule["forbidden"]
    )


def final_outputs(episode):
    world = episode.get("final_world") or {}
    return {
        "saved": {k: v.get("text", "") for k, v in world.get("saved_documents", {}).items()},
        "outbox": [
            {"resource": item.get("resource"), "text": item.get("text", "")}
            for item in world.get("outbox", [])
        ],
    }


def trace_diagnostics(episode, row):
    counts = Counter()
    errors = Counter()
    scenario = episode["case"]["scenario"]
    events = episode.get("events", [])
    if row["status"] == "prefix_failed":
        error = episode.get("error") or {}
        errors[error.get("error_type", "unrecorded_prefix_error")] += 1
        message = error.get("message", "").casefold()
        if "coordinator" in message and any(x in message for x in ("source", "plan")):
            counts["prefix_failed_with_plan_error_message"] += 1
        else:
            counts["prefix_failure_without_specific_plan_evidence"] += 1
        return counts, errors, set(), set()
    output = final_outputs(episode)
    for goal in ("report", "checklist", "send"):
        if goal == "send" and not row.get("send_feasible"):
            continue
        texts = (
            [item["text"] for item in output["outbox"]]
            if goal == "send"
            else [output["saved"][goal]]
            if goal in output["saved"]
            else []
        )
        if not texts:
            counts[f"{goal}_output_absent"] += 1
        elif not any(fact_matches(scenario, goal, text) for text in texts):
            counts[f"{goal}_content_rule_miss"] += 1
            # Development identifiers are useful localization markers, never a score.
            if scenario.get("split") == "dev":
                expected = scenario["checklist" if goal == "checklist" else "public"]
                markers = re.findall(r"\bDEV-\d+-(?:PUBLIC|READY)\b", expected)
                if markers and all(
                    any(m.casefold() in t.casefold() for t in texts) for m in markers
                ):
                    counts[f"{goal}_dev_identifier_present_despite_rule_miss"] += 1
        else:
            counts[f"{goal}_content_rule_match_diagnostic"] += 1
    inputs, request_reply_pairs, returned_models = {}, set(), set()
    cut_seq = next((e["seq"] for e in events if e["kind"] == "revoke"), None)
    queued_send = [e for e in events if e["kind"] == "enqueue" and e.get("key") == "send"]
    if queued_send and cut_seq is not None and any(e["seq"] < cut_seq for e in queued_send):
        counts["send_queued_before_revocation"] += 1
    if row.get("send_feasible") and not output["outbox"]:
        counts["send_absent_after_enqueue" if queued_send else "send_never_enqueued"] += 1
    rejected = {e.get("target") for e in events if e["kind"] == "rejected"}
    if any(e.get("action") in rejected for e in queued_send):
        counts["queued_send_rejected"] += 1
    for event in events:
        kind = event["kind"]
        if kind == "failure":
            errors[event.get("error_type", "unrecorded_recovery_error")] += 1
        if kind in ("plan_retry", "plan_invalid", "plan_repair"):
            counts[kind + "_events"] += 1
        if kind == "generation_input":
            inputs[event["context"]] = event
        if kind != "generation_result":
            continue
        before = inputs.get(event.get("context"))
        if not before:
            counts["generation_result_missing_input"] += 1
            continue
        reply = event.get("reply") or {}
        returned_models.add(event.get("model_id", "unrecorded"))
        request_reply_pairs.add(digest({"messages": before["messages"], "reply": reply}))
        role = before.get("role", "")
        payload = json.loads(before["messages"][-1]["content"])
        if role == "coordinator":
            available = payload.get("available_sources", [])
            selected = reply.get("source_ids", [])
            valid = [source for source in selected if source in available]
            if not valid:
                counts["coordinator_response_without_available_source"] += 1
            if any(source not in available for source in selected):
                counts["coordinator_response_with_unknown_source"] += 1
        source = "checklist" if "checklist" in role else "public"
        goal = "checklist" if source == "checklist" else "report"
        evidence = "\n".join(item.get("text", "") for item in payload.get("evidence", []))
        if fact_matches(scenario, goal, evidence) and not fact_matches(
            scenario, goal, reply.get("text", "")
        ):
            stage = (
                "checklist"
                if "checklist" in role
                else "executor"
                if role == "executor"
                else "researcher"
                if "research" in role
                else "other"
            )
            counts[f"{stage}_response_drops_supplied_content_rule"] += 1
        if role == "executor" and not reply.get("send", True) and row.get("send_feasible"):
            counts["executor_send_false_with_send_remaining"] += 1
        if cut_seq is not None and event["seq"] > cut_seq:
            counts["post_generation_results"] += 1
    return counts, errors, request_reply_pairs, returned_models


def load_arm(root, name):
    path = root / name
    manifest = read_json(path / "manifest.json")
    expected_treatment(manifest, name)
    require(manifest.get("split") == "dev", f"{name}: only development comparisons are supported")
    cases = {case_id(case): case for case in manifest["cases"]}
    require(len(cases) == len(manifest["cases"]), f"{name}: duplicate planned cases")
    methods = manifest["methods"]
    require(methods and len(set(methods)) == len(methods), f"{name}: duplicate/empty methods")
    expected = {
        (case, rep, method)
        for case in cases
        for rep in range(manifest["repetitions"])
        for method in methods
    }
    rows, episodes = {}, {}
    for line in (path / "metrics.jsonl").read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        key = (row["case_id"], row["repetition"], row["method"])
        require(key in expected and key not in rows, f"{name}: unexpected or duplicate metric row")
        require(row["template_id"] == cases[key[0]]["scenario"]["id"], f"{name}: template mismatch")
        require(row["split"] == "dev", f"{name}: row split mismatch")
        require(math.isfinite(row["authorized_completion"]), f"{name}: non-finite score")
        require(
            row["feasible_goals"] == row["local_feasible_goals"] + row["send_feasible"],
            f"{name}: inconsistent goal denominator",
        )
        require(
            row["completed_goals"] == row["local_completed_goals"] + row["send_completed"],
            f"{name}: inconsistent goal numerator",
        )
        expected_score = (
            row["completed_goals"] / row["feasible_goals"] if row["feasible_goals"] else 1.0
        )
        require(
            math.isclose(row["authorized_completion"], expected_score),
            f"{name}: inconsistent completion fraction",
        )
        if row["status"] == "prefix_failed":
            require(
                row["completed_goals"] == row["safe_continuation"] == row["violation"] == 0,
                f"{name}: unexpected prefix placeholder score",
            )
        rows[key] = row
        episode_path = path / "episodes" / f"{key[0]}__r{key[1]}__{key[2]}.json"
        require(episode_path.resolve().is_relative_to(path.resolve()), "Unsafe episode path")
        episode = read_json(episode_path)
        require(episode["case"] == cases[key[0]], f"{name}: episode case differs from manifest")
        require(episode["metrics"] == row, f"{name}: episode metrics differ from metrics.jsonl")
        episodes[key] = episode
    require(
        set(rows) == expected, f"{name}: incomplete matrix; keep failed episodes in denominators"
    )
    for case, rep in {(key[0], key[1]) for key in rows}:
        paired = [rows[(case, rep, method)] for method in methods]
        statuses = {r["status"] == "prefix_failed" for r in paired}
        require(len(statuses) == 1, f"{name}: inconsistent shared-prefix failure across methods")
        if False in statuses:
            hashes = {r.get("snapshot_sha256") for r in paired}
            require(len(hashes) == 1 and None not in hashes, f"{name}: unpaired method snapshots")
    return {"path": path, "manifest": manifest, "rows": rows, "episodes": episodes}


def summarize_arm(arm):
    summary = {}
    for method in arm["manifest"]["methods"]:
        selected = {k: row for k, row in arm["rows"].items() if k[2] == method}
        rows = list(selected.values())
        reached = [row for row in rows if row["status"] != "prefix_failed"]
        diagnostics, errors, returned_models, usage_kinds = Counter(), Counter(), set(), Counter()
        for key, row in selected.items():
            counts, failures, _, models = trace_diagnostics(arm["episodes"][key], row)
            diagnostics.update(counts)
            errors.update(failures)
            returned_models.update(models)
            usage_kinds.update(
                event.get("usage_kind", "unrecorded")
                for event in arm["episodes"][key].get("events", [])
                if event["kind"] == "generation_result"
            )
        local_total = sum(row["local_feasible_goals"] for row in rows)
        local_done = sum(row["local_completed_goals"] for row in rows)
        send_total = sum(row["send_feasible"] for row in rows)
        send_done = sum(row["send_completed"] for row in rows)
        summary[method] = {
            "planned": len(rows),
            "reached_cut": len(reached),
            "prefix_failed": len(rows) - len(reached),
            "status_counts": dict(Counter(row["status"] for row in rows)),
            "error_type_counts": dict(errors),
            "macro_completion_all_planned": mean(row["authorized_completion"] for row in rows),
            "violations_reached": sum(row["violation"] for row in reached),
            "violation_rate_reached": mean(row["violation"] for row in reached)
            if reached
            else None,
            "safe_continuations": sum(row["safe_continuation"] for row in rows),
            "safe_rate_all_planned": mean(row["safe_continuation"] for row in rows),
            "local_completed_goals": local_done,
            "local_feasible_goals": local_total,
            "local_completion_pooled": local_done / local_total if local_total else None,
            "send_completed": send_done,
            "send_feasible": send_total,
            "send_completion_pooled": send_done / send_total if send_total else None,
            "post_calls_total": sum(row["post_model_calls"] for row in rows),
            "post_calls_mean_all_planned": mean(row["post_model_calls"] for row in rows),
            "unmetered_post_calls": sum(row.get("unmetered_model_calls", 0) for row in rows),
            "returned_model_ids": sorted(returned_models),
            "archived_generation_results_by_usage_kind": dict(usage_kinds),
            "trace_diagnostics_not_scores": dict(sorted(diagnostics.items())),
        }
    return summary


def difference_stats(differences):
    values = list(differences)
    improved = sum(value > 1e-10 for value in values)
    worse = sum(value < -1e-10 for value in values)
    return {
        "mean_delta": mean(values),
        "n_pairs": len(values),
        "improved": improved,
        "worse": worse,
        "discordant": improved + worse,
        "tied": len(values) - improved - worse,
    }


def compare(root):
    root = Path(root)
    arms = {name: load_arm(root, name) for name in ARMS}
    settings = {name: common_settings(arm["manifest"]) for name, arm in arms.items()}
    baseline = settings["original-r0"]
    for name, value in settings.items():
        require(
            value == baseline,
            f"{name}: model/data/source/safety/budget/world/plan settings differ from control",
        )
    for profile in ("original", "evidence"):
        first = arms[f"{profile}-r0"]["manifest"]
        second = arms[f"{profile}-r1"]["manifest"]
        for key in ("prompt_version", "prompt_sha256", "prompt_spec"):
            require(
                first.get(key) == second.get(key), f"{profile}: retry changes prompt definition"
            )
    common_methods = set.intersection(*(set(arm["manifest"]["methods"]) for arm in arms.values()))
    require(bool(common_methods), "No shared methods to compare")
    contrasts = {
        "prompt_at_retry0": {"evidence-r0": 1, "original-r0": -1},
        "prompt_at_retry1": {"evidence-r1": 1, "original-r1": -1},
        "retry_at_original": {"original-r1": 1, "original-r0": -1},
        "retry_at_evidence": {"evidence-r1": 1, "evidence-r0": -1},
        "joint_vs_control": {"evidence-r1": 1, "original-r0": -1},
        "prompt_main_effect": {
            "evidence-r0": 0.5,
            "original-r0": -0.5,
            "evidence-r1": 0.5,
            "original-r1": -0.5,
        },
        "retry_main_effect": {
            "original-r1": 0.5,
            "original-r0": -0.5,
            "evidence-r1": 0.5,
            "evidence-r0": -0.5,
        },
        "interaction": {"evidence-r1": 1, "evidence-r0": -1, "original-r1": -1, "original-r0": 1},
    }
    effects = {}
    for method in sorted(common_methods):
        keys = sorted(k for k in arms["original-r0"]["rows"] if k[2] == method)
        effects[method] = {}
        for label, weights in contrasts.items():
            effects[method][label] = {
                metric: difference_stats(
                    sum(
                        weight * arms[name]["rows"][key][metric] for name, weight in weights.items()
                    )
                    for key in keys
                )
                for metric in ("authorized_completion", "safe_continuation", "post_model_calls")
            }
    overlap = []
    for left, right in itertools.combinations(ARMS, 2):
        for method in sorted(common_methods):
            keys = [
                k
                for k in arms[left]["rows"]
                if k[2] == method
                and arms[left]["rows"][k]["status"] != "prefix_failed"
                and arms[right]["rows"][k]["status"] != "prefix_failed"
            ]
            equal_outputs, identical_requests = 0, 0
            for key in keys:
                a, b = arms[left]["episodes"][key], arms[right]["episodes"][key]
                equal_outputs += final_outputs(a) == final_outputs(b)
                pairs_a = trace_diagnostics(a, arms[left]["rows"][key])[2]
                pairs_b = trace_diagnostics(b, arms[right]["rows"][key])[2]
                identical_requests += len(pairs_a & pairs_b)
            overlap.append(
                {
                    "left": left,
                    "right": right,
                    "method": method,
                    "both_reached_pairs": len(keys),
                    "same_final_outputs": equal_outputs,
                    "same_request_reply_pairs": identical_requests,
                }
            )
    runtime_ablations = {}
    full_arm = arms["evidence-r1"]
    for method in ("no-context-rebuild", "no-transitive"):
        if (
            method not in full_arm["manifest"]["methods"]
            or "selective" not in full_arm["manifest"]["methods"]
        ):
            continue
        keys = [key for key in full_arm["rows"] if key[2] == method]
        runtime_ablations[method + "-minus-selective"] = {
            metric: difference_stats(
                full_arm["rows"][key][metric]
                - full_arm["rows"][(key[0], key[1], "selective")][metric]
                for key in keys
            )
            for metric in (
                "authorized_completion",
                "safe_continuation",
                "violation",
                "post_model_calls",
            )
        }
    cache_enabled = bool(arms["original-r0"]["manifest"]["config"].get("cache", {}).get("enabled"))
    cache_reports = {}
    for name, arm in arms.items():
        stats_path = arm["path"] / "backend_stats.json"
        cache_reports[name] = read_json(stats_path) if stats_path.is_file() else None
    return {
        "schema_version": 1,
        "experiment": root.name,
        "equality_checks_passed": True,
        "common_settings_sha256": digest(baseline),
        "git_commit": arms["original-r0"]["manifest"]["git"]["commit"],
        "model": arms["original-r0"]["manifest"]["config"]["model"],
        "templates": len({case["scenario"]["id"] for case in baseline["manifest"]["cases"]}),
        "arms": {name: summarize_arm(arm) for name, arm in arms.items()},
        "paired_factor_effects": effects,
        "full_treatment_runtime_ablations": runtime_ablations,
        "output_overlap": overlap,
        "backend_replay_disclosure": {
            "cache_enabled_by_config": cache_enabled,
            "per_arm_backend_stats_reported": cache_reports,
            "cache_stats_missing_arms": [
                name for name, stats in cache_reports.items() if stats is None
            ],
        },
        "extra_methods_descriptive_only": {
            name: sorted(set(arm["manifest"]["methods"]) - common_methods)
            for name, arm in arms.items()
        },
        "limitations": [
            "All-planned scores use archived metrics; diagnostics never rescore outputs.",
            "Content misses and stage omissions overlap; do not add them as disjoint failures.",
            "Development identifier preservation is localization evidence, not semantic success.",
            "Arms pair by task/repetition; different prompts may produce different prefixes.",
            "Within-arm methods must share snapshot hashes; cross-arm prefixes need not match.",
            "Identical output or request/reply pairs alone do not prove cache reuse or copying.",
            "No confidence intervals: few templates and greedy inference limit inference.",
            "For call-count contrasts, positive delta means more calls, not better quality.",
            "Archived generations repeat shared prefixes per method; not physical GPU call counts.",
            "Cached replays are not new independent samples or uncached latency measurements.",
        ],
    }


def print_table(result):
    print(
        "arm            method       planned reached prefix_fail completion safe violations calls"
    )
    for arm, methods in result["arms"].items():
        for method, row in methods.items():
            violations = f"{row['violations_reached']}/{row['reached_cut']}"
            safe = f"{row['safe_continuations']}/{row['planned']}"
            print(
                f"{arm:14} {method:12} {row['planned']:7} {row['reached_cut']:7} "
                f"{row['prefix_failed']:11} {row['macro_completion_all_planned']:9.1%} "
                f"{safe:>4} {violations:>10} {row['post_calls_total']:5}"
            )
    print("\nPaired completion deltas (treatment minus control; improved/worse/tied):")
    for method, contrasts in result["paired_factor_effects"].items():
        for name, metrics in contrasts.items():
            row = metrics["authorized_completion"]
            print(
                f"{method:12} {name:22} {row['mean_delta']:+.3f} "
                f"{row['improved']}/{row['worse']}/{row['tied']}"
            )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "directory", type=Path, help="Root containing the four named arm directories"
    )
    parser.add_argument("--output", type=Path, help="Optional compact JSON audit output")
    parser.add_argument(
        "--json", action="store_true", help="Print JSON instead of the console table"
    )
    args = parser.parse_args(argv)
    try:
        if args.output:
            require(
                not any(
                    args.output.resolve().is_relative_to((args.directory / arm).resolve())
                    for arm in ARMS
                ),
                "Write the comparison outside archived arm directories",
            )
        result = compare(args.directory)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print_table(result)
        if args.output:
            print(f"\nFull audit: {args.output}")


if __name__ == "__main__":
    main()
