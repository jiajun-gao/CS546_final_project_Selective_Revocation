"""Supplemental offline prefix/cut audit for the original-r1/report-r1 studies."""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

from compare_ablation import common_settings, read_json, require
from confirm_holdout import DEFAULT_DATASET, load_arm


def prefix_signature(arm, key):
    episode = arm["episodes"][key]
    if episode["metrics"]["status"] == "prefix_failed":
        path = (arm["path"] / episode["prefix_error_trace"]).resolve()
        require(path.is_relative_to(arm["path"].resolve()), "Unsafe prefix trace path")
        events = read_json(path)["events"]
        cut_seq = None
    else:
        cut_seq = next(e["seq"] for e in episode["events"] if e["kind"] == "revoke")
        events = [e for e in episode["events"] if e["seq"] < cut_seq]
    roles = {e["context"]: e["role"] for e in events if e["kind"] == "generation_input"}
    replies = [e for e in events if e["kind"] == "generation_result"]
    return {
        "nonexecutor_inputs": [
            (e["role"], e["messages"])
            for e in events
            if e["kind"] == "generation_input" and e["role"] != "executor"
        ],
        "nonexecutor_replies": [
            (roles[e["context"]], e["reply"]) for e in replies if roles[e["context"]] != "executor"
        ],
        "source_selections": [
            e["reply"]["source_ids"] for e in replies if roles[e["context"]] == "coordinator"
        ],
        "executor_replies": [e["reply"] for e in replies if roles[e["context"]] == "executor"],
        "queued_requests": [e["request"] for e in events if e["kind"] == "enqueue"],
        "cut_seq": cut_seq,
    }


def audit(root):
    split = read_json(root / "original-r1" / "manifest.json")["split"]
    dataset = read_json(DEFAULT_DATASET)
    control = load_arm(root, "original-r1", dataset, split)
    treatment = load_arm(root, "report-r1", dataset, split)
    require(
        common_settings(control["manifest"]) == common_settings(treatment["manifest"]),
        "Non-treatment settings differ",
    )
    require(control["rows"].keys() == treatment["rows"].keys(), "Unpaired cases")
    counts, by_checkpoint, differing_reach = Counter(), defaultdict(Counter), []
    cut_boundaries = {}
    for name, arm in (("original-r1", control), ("report-r1", treatment)):
        boundary = Counter()
        for episode in arm["episodes"].values():
            if episode["metrics"]["status"] == "prefix_failed":
                continue
            cut = next(e["seq"] for e in episode["events"] if e["kind"] == "revoke")
            boundary["reached_episodes"] += 1
            for kind in ("commit", "environment_execute"):
                boundary["precut_" + kind] += sum(
                    e["kind"] == kind and e["seq"] < cut for e in episode["events"]
                )
            for field in ("saved_documents", "outbox", "receipts"):
                boundary["nonempty_at_cut_" + field] += bool(episode["world_at_cut"][field])
        cut_boundaries[name] = dict(boundary)
    for key in sorted(control["rows"]):
        left, right = (arm["rows"][key] for arm in (control, treatment))
        a, b = (prefix_signature(arm, key) for arm in (control, treatment))
        reached_a, reached_b = (r["status"] != "prefix_failed" for r in (left, right))
        for group in (counts, by_checkpoint[left["checkpoint"]]):
            group["planned_pairs"] += 1
            group["both_reached_cut"] += reached_a and reached_b
            group["both_prefix_failed"] += not reached_a and not reached_b
            group["cut_reach_discordant"] += reached_a != reached_b
            group["source_selection_reply_present_both"] += bool(a["source_selections"]) and bool(
                b["source_selections"]
            )
            for field in ("nonexecutor_inputs", "nonexecutor_replies", "source_selections"):
                group[field + "_equal"] += a[field] == b[field]
            group["precut_executor_reply_present_both"] += bool(a["executor_replies"]) and bool(
                b["executor_replies"]
            )
            group["precut_executor_reply_presence_discordant"] += bool(
                a["executor_replies"]
            ) != bool(b["executor_replies"])
            group["precut_executor_replies_differ"] += (
                a["executor_replies"] != b["executor_replies"]
            )
            group["queued_requests_differ"] += a["queued_requests"] != b["queued_requests"]
            if reached_a and reached_b:
                group["same_cut_seq_both_reached"] += a["cut_seq"] == b["cut_seq"]
                group["same_snapshot_sha_both_reached"] += (
                    left["snapshot_sha256"] == right["snapshot_sha256"]
                )
                group["same_world_at_cut_both_reached"] += (
                    control["episodes"][key]["world_at_cut"]
                    == treatment["episodes"][key]["world_at_cut"]
                )
        if reached_a != reached_b:
            failed_arm = treatment if reached_a else control
            differing_reach.append(
                {
                    "case_id": key[0],
                    "control_status": left["status"],
                    "treatment_status": right["status"],
                    "prefix_error": failed_arm["episodes"][key].get("error"),
                }
            )
    return {
        "root": root.name,
        "split": split,
        "counts": dict(counts),
        "cut_boundary_checks": cut_boundaries,
        "by_checkpoint": dict(by_checkpoint),
        "cut_reach_discordant_cases": differing_reach,
        "archive_fingerprints": {
            name: {
                file: hashlib.sha256((root / name / file).read_bytes()).hexdigest()
                for file in ("manifest.json", "metrics.jsonl")
            }
            for name in ("original-r1", "report-r1")
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("roots", type=Path, nargs="+")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = {
        "schema_version": 1,
        "studies": [audit(root) for root in args.roots],
        "interpretation": [
            "Case manifests establish the same scheduled checkpoint, not identical snapshots.",
            "Request equality compares role plus exact message bodies; reply equality compares "
            "role plus parsed reply. Elapsed time, usage/cache metadata and prompt-version tags "
            "are excluded. Actual prompt content is retained in request comparisons.",
            "Failed-prefix signatures use captured error traces. Equal empty selection lists "
            "do not establish successful planning; reply-presence counts are reported separately.",
            "At enqueue the executor already runs before revocation; changing its prompt can "
            "change queued payloads or prevent reaching the cut. This is not a pure post-cut "
            "intervention with a shared snapshot.",
        ],
    }
    args.output.write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(json.dumps({s["root"]: s["counts"] for s in result["studies"]}, indent=2))


if __name__ == "__main__":
    main()
