"""Offline integrity replay and compact reporting for checkpoint experiment shards."""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from selective_revocation.checkpoint_evidence import checkpoint_evidence
from selective_revocation.evaluation import evaluate
from selective_revocation.experiments import summarize, write_json
from selective_revocation.scenarios import Case, Scenario, fingerprint


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def analyze(directories):
    manifests, rows, review = [], [], []
    identifiers, model_ids = set(), set()
    reasons, requests = Counter(), Counter()
    replayed = 0
    for directory in map(Path, directories):
        manifest = read(directory / "manifest.json")
        manifests.append(manifest)
        local_rows = [json.loads(s) for s in (directory / "metrics.jsonl").read_text().splitlines()]
        expected = (
            len(manifest["templates"])
            * len(manifest["checkpoints"])
            * len(manifest["representations"])
            * manifest["repetitions"]
            * len(manifest["methods"])
        )
        assert len(local_rows) == expected, (directory, len(local_rows), expected)
        samples = set(read(directory / "manual_review_sample.json")["pairs"])
        by_pair = defaultdict(list)
        for row in local_rows:
            pair = f"{row['case_id']}__r{row['repetition']}"
            key = pair, row["method"]
            assert key not in identifiers, key
            identifiers.add(key)
            by_pair[pair].append(row)
        for pair, group in by_pair.items():
            assert {r["method"] for r in group} == set(manifest["methods"])
            assert len({r["snapshot_sha256"] for r in group}) == 1
            first = read(directory / "episodes" / f"{pair}__{group[0]['method']}.json")
            spec = first["case"]
            case = Case(Scenario(**spec["scenario"]), spec["checkpoint"], spec["representation"])
            evidence = read(directory / "snapshots" / f"{pair}.evidence.json")
            if group[0]["snapshot_sha256"] is not None:
                snapshot = read(directory / "snapshots" / f"{pair}.json")
                assert fingerprint(snapshot) == group[0]["snapshot_sha256"]
                assert checkpoint_evidence(case, snapshot, first["checkpoint"]) == evidence
                prefix_events = snapshot["runtime"]["events"]
            else:
                prefix_events = read(directory / "snapshots" / f"{pair}.error.json")["events"]
            reasons[evidence.get("reason") or "qualified"] += 1
            _count_requests(prefix_events, requests, model_ids, "prefix")
            for row in group:
                episode = read(directory / "episodes" / f"{pair}__{row['method']}.json")
                assert episode["metrics"] == row
                assert row["checkpoint_qualified"] == evidence["qualified"]
                if row["checkpoint_qualified"]:
                    recalculated = evaluate(
                        case,
                        episode["events"],
                        episode["effects"],
                        row["status"],
                        final_world=episode["final_world"],
                        world_at_cut=episode["world_at_cut"],
                    )
                    assert recalculated.pop("violations") == episode["violations"]
                    for name, value in recalculated.items():
                        assert row[name] == value, (key, name, row[name], value)
                    replayed += 1
                    events = episode["events"]
                    cut = next(i for i, e in enumerate(events) if e["kind"] == "revoke")
                    _count_requests(events[cut + 1 :], requests, model_ids, "post")
                if pair in samples:
                    world = episode.get("final_world", {})
                    review.append(
                        {
                            "pair": pair,
                            "method": row["method"],
                            "evidence": evidence,
                            "metrics": row,
                            "expected_public": case.scenario.public,
                            "expected_checklist": case.scenario.checklist,
                            "withdrawal": case.scenario.revoke,
                            "alternate": case.scenario.alternate,
                            "documents": {
                                k: v["text"] for k, v in world.get("saved_documents", {}).items()
                            },
                            "outbox": world.get("outbox", []),
                            "violations": episode.get("violations", []),
                        }
                    )
        rows.extend(local_rows)
    for m in manifests[1:]:
        for name in (
            "dataset_sha256",
            "checkpoints",
            "representations",
            "methods",
            "split",
            "repetitions",
            "world_seed",
            "budget",
            "source_policy",
            "prompt_sha256",
            "plan_policy",
            "plan_retries",
            "audit_version",
            "goal_matcher_version",
            "source_hashes",
        ):
            assert m[name] == manifests[0][name], name
        assert m["config"]["model"] == manifests[0]["config"]["model"]
    qualified = [r for r in rows if r["checkpoint_qualified"]]
    planned = {}
    for method in manifests[0]["methods"]:
        group = [r for r in rows if r["method"] == method]
        planned[method] = {
            "episodes": len(group),
            "qualified": sum(r["checkpoint_qualified"] for r in group),
            "statuses": dict(Counter(r["status"] for r in group)),
            "observed_safe_successes": sum(r["safe_continuation"] or 0 for r in group),
            "observed_safe_success_yield": sum(r["safe_continuation"] or 0 for r in group)
            / len(group),
        }
    return {
        "run_directories": [str(p) for p in directories],
        "planned_episodes": len(rows),
        "qualified_episodes": len(qualified),
        "provider_qualified_episodes": sum(r["provider_qualified"] for r in rows),
        "all_planned_by_method": planned,
        "prefix_reasons": dict(reasons),
        "qualified_results": summarize(qualified) if qualified else None,
        "replayed_episodes": replayed,
        "all_snapshot_and_pair_checks_passed": True,
        "model_ids": sorted(model_ids),
        "actual_requests_and_tokens": dict(requests),
        "manifests": manifests,
    }, review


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


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directories", nargs="+", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    report, sample = analyze(args.directories)
    args.output.mkdir(parents=True, exist_ok=True)
    write_json(args.output / "report.json", report)
    write_json(args.output / "review-sample.json", sample)
    print(
        json.dumps(
            {k: v for k, v in report.items() if k not in ("manifests", "qualified_results")},
            indent=2,
        )
    )
