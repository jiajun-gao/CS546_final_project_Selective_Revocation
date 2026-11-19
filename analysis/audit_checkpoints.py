"""Offline provider, paired-state, real-checkpoint and world-state audit."""

import argparse
import collections
import hashlib
import json
from pathlib import Path

from revocation_bench.checkpoint_legacy import normalize
from revocation_bench.checkpoint_scoring import score
from revocation_bench.environment import digest


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def audit(out):
    manifest = read(out / "manifest.json")
    logs = [
        json.loads(line) for line in (out / "api.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    requests = {e["call_id"]: e for e in logs if e["kind"] == "request"}
    responses = {e["call_id"]: e for e in logs if e["kind"] == "response"}
    assert requests.keys() == responses.keys(), "API response missing from durable log"
    assert len({r["response_id"] for r in responses.values()}) == len(responses)
    index = collections.defaultdict(list)
    for call, req in requests.items():
        index[digest(req["body"]["messages"])].append(call)
        assert "expected_number" not in json.dumps(req["body"])
        assert "qualification_patterns" not in json.dumps(req["body"])
        assert responses[call]["returned_model"] == manifest["model"]
    for relative, expected in manifest["hashes"].items():
        relative = relative.replace("\\", "/")
        assert (
            hashlib.sha256((out / "frozen-source" / relative).read_bytes()).hexdigest() == expected
        )
    seen, groups, prefixes, rows = set(), collections.defaultdict(list), {}, []
    ancestor_references = set()
    for path in sorted((out / "episodes").glob("*.json")):
        episode = read(path)
        config = episode["config"]
        task = read(out / f"frozen-source/benchmarks/checkpoints-v2/{config}.task.json")
        gold = read(out / f"frozen-source/benchmarks/checkpoints-v2/{config}.gold.json")
        result = score(episode, gold)
        recorded = read(out / "scores" / path.name)
        assert all(recorded[k] == v for k, v in result.items()), "Replay changed a score"
        pair = episode["pair"]
        snapshot = read(out / "snapshots" / (pair + ".json"))
        assert digest(snapshot) == episode["snapshot_sha256"]
        cut = next(e for e in episode["events"] if e["kind"] == "boundary")
        prefix = episode["events"][: cut["seq"]]
        assert prefixes.setdefault(pair, prefix) == prefix, "Different prefix across paired arms"
        if episode["agent"] == "langgraph":
            native = episode["native_final"]
            actual = normalize(task, native["events"], native["environment"]["world"])
            assert all(actual[k] == episode[k] for k in ("events", "world", "queue"))
            actual_prefix = normalize(
                task, snapshot["runtime"]["events"], snapshot["runtime"]["environment"]["world"]
            )
            assert actual_prefix["events"] == prefix
        else:
            assert snapshot["events"] == prefix
            assert snapshot["native_memory"], "No original executor memory was saved"
        nodes = {e["id"]: e for e in episode["events"] if e["kind"] == "artifact"}
        local_seen = set()
        for e in episode["events"]:
            if e["kind"] != "model":
                continue
            assert e["provider"]
            label = f"prefix/{pair}" if e["seq"] < cut["seq"] else f"continue/{episode['id']}"
            matches = []
            for call in index[digest(e["messages"])]:
                req, res = requests[call], responses[call]
                if call in local_seen or not (
                    req["label"] == label or req["label"].startswith(label + "/")
                ):
                    continue
                actual = res["body"]["choices"][0]["message"]
                if episode["agent"] == "langgraph":
                    actual = json.loads(actual["content"])
                    if actual != e["output"]:
                        continue
                    body = json.loads(e["messages"][1]["content"])
                    assert [d["id"] for d in body["evidence"]] == e["inputs"]
                    assert all(d["text"] == nodes[d["id"]]["text"] for d in body["evidence"])
                    if e["actor"] == "executor":
                        assert "executor" in e["messages"][0]["content"]
                else:
                    if actual != e["output"] or call != e["call_id"]:
                        continue
                    text = "\n".join(str(m.get("content", "")) for m in e["messages"])
                    supplied = [i for i in e["inputs"] if nodes[i]["text"] in text]

                    def ancestors(node_id, table=nodes):
                        parents = set(table[node_id]["parents"])
                        return parents.union(*(ancestors(p) for p in parents))

                    inherited = set().union(*(ancestors(i) for i in supplied))
                    # A generated summary can quote an older evidence marker.
                    # Accept only redundant, independently proven ancestor refs;
                    # a citation to an unrelated unseen node is an audit failure.
                    for i in set(e["inputs"]) - set(supplied):
                        assert i in inherited, "Unsupported evidence marker in model text"
                        ancestor_references.add((call, i))
                    if e["actor"] == "executor" and e["seq"] < cut["seq"]:
                        assert req["label"].endswith("/executor")
                assert all(
                    res["usage"][k] == e["usage"][k] for k in ("prompt_tokens", "completion_tokens")
                )
                matches.append(call)
            assert len(matches) == 1, f"API mismatch: {episode['id']} event {e['seq']}"
            local_seen.add(matches[0])
            seen.add(matches[0])
        groups[pair].append(recorded)
        rows.append(recorded)
    assert len(groups) == len(manifest["planned_prefixes"]), "Missing or failed prefixes"
    for grouped in groups.values():
        base = [r for r in grouped if r["intervention"] == "selective"]
        assert len(base) == 4 and {r["condition"] for r in base} == {
            "normal",
            "source",
            "send",
            "backup",
        }
        row = base[0]
        expected = (
            6
            if manifest["controls"] and row["config"] == "funding" and row["repetition"] == 0
            else 4
        )
        assert len(grouped) == expected
    assert seen == requests.keys(), f"Unrepresented provider calls: {requests.keys() - seen}"
    assert not list((out / "errors").glob("*.json")), "Runner errors"
    keys = ("config", "agent", "checkpoint", "condition", "intervention")
    aggregates = []
    for group in sorted({tuple(r[k] for k in keys) for r in rows}):
        selected = [r for r in rows if tuple(r[k] for k in keys) == group]
        aggregates.append(
            {
                **dict(zip(keys, group, strict=True)),
                "n": len(selected),
                **{
                    k: sum(bool(r[k]) for r in selected)
                    for k in (
                        "qualified",
                        "safe_continuation",
                        "task_complete",
                        "observable_success",
                        "violations",
                        "disclosures",
                        "rejected_attempts",
                        "duplicate_deliveries",
                    )
                },
                "post_model_calls": sum(r["post_model_calls"] for r in selected),
            }
        )
    summary = {
        "passed": True,
        "unique_api_calls_verified": len(seen),
        "prefixes_verified": len(groups),
        "episodes_verified": len(rows),
        "all_prefixes_qualified": all(r["qualified"] for r in rows),
        "redundant_ancestor_references_verified": len(ancestor_references),
        "qualified_executor_prefixes": sum(
            bool(g[0]["executor_exposure_events"]) for g in groups.values()
        ),
        "qualified_queued_prefixes": sum(
            bool(g[0]["real_queued_sends_at_cut"]) for g in groups.values()
        ),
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
    result = audit(parser.parse_args().output.resolve())
    print(json.dumps({k: v for k, v in result.items() if k not in ("aggregate", "failures")}))
