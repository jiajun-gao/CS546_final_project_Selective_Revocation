"""Replay saved branches and verify their scores offline."""

import argparse
import json
from collections import Counter
from itertools import product
from operator import itemgetter
from pathlib import Path

from .continuation_run import summary
from .continuation_score import qualify, score
from .scenarios import fingerprint


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def require(value, message):
    if not value:
        raise ValueError(message)


# Yingcheng Deng, analysis/checkpoint_report.py (ae98ae9). Kept verbatim.
def _count_requests(events, counts, model_ids, phase):
    for e in events:
        if e["kind"] == "generation_input":
            counts[f"{phase}_attempted_calls"] += 1
        if e["kind"] == "generation_result":
            model_ids.add(e["model_id"])
            counts[f"{phase}_successful_calls"] += 1
            counts[f"{phase}_input_tokens"] += e["input_tokens"]
            counts[f"{phase}_output_tokens"] += e["output_tokens"]
        if e["kind"] == "generation_error":
            counts[f"{phase}_metered_errors"] += 1
            counts[f"{phase}_input_tokens"] += e["usage"]["input_tokens"]
            counts[f"{phase}_output_tokens"] += e["usage"]["output_tokens"]


def _checked_snapshot(directory, prefix, task, checkpoint, gold):
    qualification = read(directory / f"{prefix}.qualification.json")
    path = directory / f"{prefix}.json"
    snapshot = read(path) if path.exists() else None
    if snapshot is None:
        require(not qualification["qualified"], f"Missing qualified snapshot: {prefix}")
        return None, None, qualification
    require(
        qualify(task, snapshot, checkpoint, gold) == qualification,
        f"Qualification changed: {prefix}",
    )
    return snapshot["runtime"]["events"], fingerprint(snapshot), qualification


# Replay reads an existing study directory and checks allocation, eligibility, and scores without
# calling the model.
def verify(directory, *, include_usage=False):
    root = Path(directory)
    manifest = read(root / "manifest.json")
    with (root / "rows.jsonl").open(encoding="utf-8") as stream:
        rows = list(map(json.loads, stream))
    # Reconstruct the expected combinations from the manifest to catch missing and duplicate rows.
    branch = itemgetter("task", "memory", "checkpoint", "condition", "method")
    axes = [manifest[k] for k in ("tasks", "memories", "checkpoints", "conditions", "methods")]
    assignments = set(product(*axes))
    require(len(rows) == len(assignments) == manifest["planned_rows"], "Wrong number of branches")
    require(set(map(branch, rows)) == assignments, "Missing or duplicate branch")
    for axis in axes:
        require(
            all(
                s
                and s not in (".", "..")
                and Path(s).name == s
                and "/" not in s
                and "\\" not in s
                and ":" not in s
                for s in axis
            ),
            "Invalid case identifier",
        )

    # Check separate fingerprints for the task and answer key so replay uses the original scoring
    # criteria.
    inputs, prefixes = {}, {}
    for name, hashes in manifest["tasks"].items():
        task, gold = [read(root / "tasks" / f"{name}.{kind}.json") for kind in ("task", "gold")]
        require(fingerprint(task) == hashes["task_sha256"], f"Public task changed: {name}")
        require(fingerprint(gold) == hashes["gold_sha256"], f"Answer key changed: {name}")
        inputs[name] = task, gold

    rescored = 0
    prefix_usage, model_ids = Counter(), set()
    post_usage = {m: Counter(with_trace=0, without_trace=0) for m in manifest["methods"]}
    for row in rows:
        name, memory, checkpoint, condition, method = branch(row)
        prefix = f"{name}__{memory}__{checkpoint}"
        require(row["prefix"] == prefix, f"Wrong prefix: {prefix}")
        task, gold = inputs[name]
        # Check each starting snapshot once, then match every branch to that snapshot.
        if prefix not in prefixes:
            prefixes[prefix] = _checked_snapshot(root / "snapshots", prefix, task, checkpoint, gold)
            events = prefixes[prefix][0]
            if include_usage and events is not None:
                _count_requests(events, prefix_usage, model_ids, "prefix")
        before, digest, qualification = prefixes[prefix]
        require(
            row.get("snapshot_sha256") == digest and row["qualified"] == qualification["qualified"],
            f"Branch and snapshot disagree: {prefix}",
        )
        # Keep preparation, qualification, and recovery failures in the allocation count with no
        # success credit.
        if "episode" not in row:
            if row["qualified"]:
                expected = "adapter_error"
            elif before is None:
                expected = "prefix_failed"
            else:
                expected = "prefix_unqualified"
            require(
                row["status"] == expected
                and not row["strict_success"]
                and not row["observable_success"],
                f"Failed assignment credited: {prefix}/{condition}/{method}",
            )
            if include_usage:
                post_usage[method]["without_trace"] += 1
            continue
        relative = f"episodes/{prefix}__{condition}__{method}.json"
        require(row["qualified"] and row["episode"] == relative, f"Unexpected episode: {relative}")
        episode = read(root / relative)
        # Verify the entire pre-checkpoint prefix before rescoring recovery with the original
        # condition and answer key.
        require(
            episode["events"][: len(before)] == before and episode["cut_index"] == len(before),
            f"Pre-withdrawal history changed: {relative}",
        )
        result = score(task, gold, episode, condition)
        require(
            row["status"] == episode["status"] and all(row[k] == v for k, v in result.items()),
            f"Score or terminal state changed: {relative}",
        )
        rescored += 1
        if include_usage:
            post_usage[method]["with_trace"] += 1
            _count_requests(episode["events"][len(before) :], post_usage[method], model_ids, "post")
    # Recompute the summary denominator, including branches that never produced a run record.
    require(summary(rows) == read(root / "summary.json"), "Summary changed")
    report = {"assigned": len(rows), "rescored": rescored, "without_episode": len(rows) - rescored}
    if include_usage:
        traced = sum(events is not None for events, _, _ in prefixes.values())
        report["request_usage"] = {
            "prefix": {
                "with_trace": traced,
                "without_trace": len(prefixes) - traced,
                **prefix_usage,
            },
            "post_by_method": post_usage,
            "model_ids": sorted(model_ids),
        }
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--usage", action="store_true", help="Count model events in saved traces.")
    args = parser.parse_args()
    print(json.dumps(verify(args.directory, include_usage=args.usage), indent=2))
