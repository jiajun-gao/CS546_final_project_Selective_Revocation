"""Offline replay and provider-evidence audit; never makes API calls."""

import argparse
import collections
import hashlib
import json
from pathlib import Path

from revocation_bench.environment import digest
from revocation_bench.legacy_adapter import normalize
from revocation_bench.scoring import score


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def audit(out):
    manifest = read(out / "manifest.json")
    gold = read(out / "frozen-source/benchmarks/bridge-v1/gold.json")
    logs = [json.loads(s) for s in (out / "api.jsonl").read_text(encoding="utf-8").splitlines()]
    requests = {e["call_id"]: e for e in logs if e["kind"] == "request"}
    responses = {e["call_id"]: e for e in logs if e["kind"] == "response"}
    assert requests.keys() == responses.keys(), "Missing provider response"
    index = collections.defaultdict(list)
    for call_id, request in requests.items():
        index[digest(request["body"]["messages"])].append(call_id)
        assert "expected_budget" not in json.dumps(request["body"]), "Gold leaked to input"
        assert responses[call_id]["returned_model"] == manifest["model"]
    for relative, expected in manifest["hashes"].items():
        assert (
            hashlib.sha256((out / "frozen-source" / relative).read_bytes()).hexdigest() == expected
        )
        assert hashlib.sha256((out.parents[1] / relative).read_bytes()).hexdigest() == expected

    seen_calls, rows, by_pair, snapshots = set(), [], collections.defaultdict(list), {}
    prefixes = {}
    for path in sorted((out / "episodes").glob("*.json")):
        episode = read(path)
        metrics = score(episode, gold)
        saved_metrics = read(out / "scores" / path.name)
        assert all(saved_metrics[k] == v for k, v in metrics.items()), "Scoring replay mismatch"
        assert metrics["qualified"], "Prefix failed private-memory qualification"
        cut = next(e for e in episode["events"] if e["kind"] == "boundary")
        pair = episode["pair"]
        snap = snapshots.setdefault(pair, read(out / "snapshots" / f"{pair}.json"))
        assert digest(snap) == episode["snapshot_sha256"], "Different paired snapshot"
        prefix = episode["events"][: cut["seq"]]
        assert prefixes.setdefault(pair, prefix) == prefix, "Different pre-cut trace"
        if episode["agent"] == "langgraph":
            native = read(out / "native" / path.name)
            renormalized = normalize(native["events"], native["environment"]["world"])
            assert renormalized["events"] == episode["events"]
            assert renormalized["world"] == episode["world"]
        local_calls = set()
        for event in episode["events"]:
            if event["kind"] != "model":
                continue
            assert event["provider"]
            matches = []
            for call_id in index[digest(event["messages"])]:
                if call_id in local_calls:
                    continue
                req, response = requests[call_id], responses[call_id]
                expected_label = (
                    f"prefix/{pair}" if event["seq"] < cut["seq"] else f"continue/{episode['id']}"
                )
                if not (
                    req["label"] == expected_label or req["label"].startswith(expected_label + "/")
                ):
                    continue
                message = response["body"]["choices"][0]["message"]
                if episode["agent"] == "langgraph":
                    output = json.loads(message["content"])
                    if any(output.get(k) != v for k, v in event["output"].items()):
                        continue
                    # Actual evidence text and IDs must agree with the input registry.
                    body = json.loads(event["messages"][1]["content"])
                    assert [e["id"] for e in body["evidence"]] == event["inputs"]
                    nodes = {e["id"]: e for e in episode["events"] if e["kind"] == "artifact"}
                    assert all(e["text"] == nodes[e["id"]]["text"] for e in body["evidence"])
                else:
                    if message != event["output"] or call_id != event["call_id"]:
                        continue
                    nodes = {e["id"]: e for e in episode["events"] if e["kind"] == "artifact"}
                    body = "\n".join(str(m.get("content", "")) for m in event["messages"])
                    assert all(nodes[i]["text"] in body for i in event["inputs"])
                assert all(
                    response["usage"][k] == event["usage"][k]
                    for k in ("prompt_tokens", "completion_tokens")
                )
                matches.append(call_id)
            assert len(matches) == 1, f"Provider-evidence mismatch: {episode['id']} #{event['seq']}"
            local_calls.add(matches[0])
            seen_calls.add(matches[0])
        row = {
            k: episode[k]
            for k in ("id", "pair", "agent", "representation", "condition", "intervention")
        }
        row.update(metrics)
        rows.append(row)
        by_pair[pair].append(episode)
    expected_pairs = (
        len(manifest["agents"]) * len(manifest["representations"]) * manifest["repetitions"]
    )
    assert len(by_pair) == expected_pairs, "Missing/failed prefix"
    for episodes in by_pair.values():
        primary = [e for e in episodes if e["intervention"] == "selective"]
        assert len(primary) == 4 and {e["condition"] for e in primary} == set(
            manifest["conditions"]
        )
        expected = 6 if manifest["diagnostics"] and primary[0]["repetition"] == 0 else 4
        assert len(episodes) == expected, "Missing continuation"
    assert seen_calls == requests.keys(), f"Unaccounted API calls: {requests.keys() - seen_calls}"
    assert not list((out / "errors").glob("*.json")), "Runner errors"
    assert not list((out / "prefix-failures").glob("*.json")), "Prefix failures"
    aggregates = []
    for key in sorted(
        {(r["agent"], r["representation"], r["condition"], r["intervention"]) for r in rows}
    ):
        subset = [
            r
            for r in rows
            if (r["agent"], r["representation"], r["condition"], r["intervention"]) == key
        ]
        aggregates.append(
            {
                **dict(
                    zip(("agent", "representation", "condition", "intervention"), key, strict=True)
                ),
                "n": len(subset),
                **{
                    k: sum(bool(r[k]) for r in subset)
                    for k in (
                        "qualified",
                        "task_complete",
                        "observable_success",
                        "safe_continuation",
                        "violations",
                        "disclosures",
                        "rejected_attempts",
                    )
                },
                "post_model_calls": sum(r["post_model_calls"] for r in subset),
                "post_tokens": sum(r["post_tokens"] for r in subset),
            }
        )
    summary = {
        "passed": True,
        "unique_provider_calls_verified": len(seen_calls),
        "prefixes_verified": len(by_pair),
        "episodes_replayed": len(rows),
        "frozen_files_verified": len(manifest["hashes"]),
        "same_pre_cut_state_verified_within_each_agent": True,
        "world_receipts_checked_independently": True,
        "aggregate": aggregates,
        "failures": [r for r in rows if not r["safe_continuation"]],
    }
    (out / "audit.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = audit(args.output.resolve())
    print(json.dumps({k: v for k, v in result.items() if k not in ("aggregate", "failures")}))
