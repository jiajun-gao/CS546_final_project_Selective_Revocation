"""Check paired replay, including adapters loaded from outside the package."""

import json

import pytest

from selective_revocation.continuation_replay import verify
from selective_revocation.continuation_run import TASK_DIR, load_module, study


@pytest.fixture
def evidence(tmp_path):
    adapter_file = tmp_path / "my adapter.py"
    adapter_file.write_text(
        "from selective_revocation.continuation import prepare, resume\n", encoding="utf-8"
    )
    run = tmp_path / "evidence"
    study(
        TASK_DIR,
        run,
        ["funding"],
        memories=["rolling"],
        checkpoints=["send_enqueued"],
        conditions=["source", "backup"],
        methods=["selective", "prompt-only"],
        adapter=load_module(str(adapter_file)),
    )
    return run


def test_replay_checks_snapshot_and_keeps_every_assignment(evidence):
    # Two grant conditions and two strategies give replay four runs to account for.
    manifest = json.loads((evidence / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["planned_rows"] == 4
    assert verify(evidence) == {"assigned": 4, "rescored": 4, "without_episode": 0}


def test_replay_checks_assigned_count(evidence):
    results = evidence / "rows.jsonl"
    lines = results.read_text(encoding="utf-8").splitlines()
    results.write_text("\n".join(lines[1:]), encoding="utf-8")
    with pytest.raises(ValueError, match="number of branches"):
        verify(evidence)


def test_replay_checks_snapshot_digest(evidence):
    results = evidence / "rows.jsonl"
    lines = results.read_text(encoding="utf-8").splitlines()
    first = json.loads(lines[0])
    first["snapshot_sha256"] = "wrong"
    results.write_text("\n".join([json.dumps(first), *lines[1:]]), encoding="utf-8")
    with pytest.raises(ValueError, match="snapshot disagree"):
        verify(evidence)


@pytest.mark.parametrize("damage", ["cut", "events"])
def test_replay_detects_altered_history(evidence, damage):
    path = next((evidence / "episodes").glob("*.json"))
    episode = json.loads(path.read_text(encoding="utf-8"))
    if damage == "cut":
        episode["cut_index"] -= 1
    else:
        episode["events"][0]["kind"] = "changed"
    path.write_text(json.dumps(episode), encoding="utf-8")
    with pytest.raises(ValueError, match="Pre-withdrawal history changed"):
        verify(evidence)


def test_usage_counts_the_shared_prefix_once(evidence):
    usage = verify(evidence, include_usage=True)["request_usage"]
    with (evidence / "rows.jsonl").open(encoding="utf-8") as stream:
        rows = list(map(json.loads, stream))
    path = evidence / "snapshots" / (rows[0]["prefix"] + ".json")
    snapshot = json.loads(path.read_text(encoding="utf-8"))
    replies = [e for e in snapshot["runtime"]["events"] if e["kind"] == "generation_result"]
    prefix = usage["prefix"]
    assert (prefix["with_trace"], prefix["without_trace"]) == (1, 0)
    assert prefix["prefix_successful_calls"] == len(replies) > 0
    assert prefix["prefix_input_tokens"] == sum(e["input_tokens"] for e in replies)
    for method, counts in usage["post_by_method"].items():
        branches = [r for r in rows if r["method"] == method]
        assert (counts["with_trace"], counts["without_trace"]) == (len(branches), 0)
        assert counts["post_attempted_calls"] == sum(r["post_calls"] for r in branches)
        assert counts["post_input_tokens"] + counts["post_output_tokens"] == sum(
            r["post_tokens"] for r in branches
        )


def test_review_sample_is_fixed_before_failed_preparations(tmp_path, monkeypatch):
    seen = []

    def fail(*args):
        seen.append(json.loads((run / "manual_review_sample.json").read_text(encoding="utf-8")))
        raise RuntimeError("no snapshot")

    monkeypatch.setattr("selective_revocation.continuation.prepare", fail)
    pairs = []
    for index, tasks in enumerate([["funding", "procurement"], ["procurement", "funding"]]):
        run = tmp_path / str(index)
        seen.clear()
        methods = ["selective", "full-restart"]
        study(TASK_DIR, run, tasks, conditions=["source", "backup"], methods=methods)
        sample = json.loads((run / "manual_review_sample.json").read_text(encoding="utf-8"))
        assert seen == [sample] * 8
        assert {p.split("__")[0] for p in sample["pairs"]} == set(tasks)
        assert len(sample["pairs"]) == 2 and sample["seed"] == 546
        assert set(sample["methods"]) == set(methods)
        assert set(sample["conditions"]) == {"source", "backup"}
        pairs.append(sample["pairs"])
        usage = verify(run, include_usage=True)["request_usage"]
        assert usage["prefix"] == {"with_trace": 0, "without_trace": 8}
        assert all(
            c["without_trace"] == 16 and c["with_trace"] == 0
            for c in usage["post_by_method"].values()
        )
    assert pairs[0] == pairs[1]
