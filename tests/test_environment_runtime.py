"""End-to-end environment mediation and commitment boundary regressions."""

import copy
import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from selective_revocation.models import ScriptedBackend
from selective_revocation.runtime import Denied, Runtime
from selective_revocation.scenarios import Case, load_scenarios, make_runtime
from selective_revocation.workflow import continue_case, prepare


def case(template="dev-1", checkpoint="enqueue"):
    scenario = next(s for s in load_scenarios("benchmarks/scenarios.json") if s.id == template)
    return Case(scenario, checkpoint, "rolling")


def test_environment_observations_keep_version_and_resource_distinct():
    rt = make_runtime(case(), ScriptedBackend(), seed=17)
    source = rt.environment_source("public")
    observed = rt.environment_sources[source]
    assert observed["resource_id"] == rt.nodes[source].resource == "public"
    assert observed["source_id"] != "public"
    assert rt.nodes[source].sources == ("public",)
    memory = rt.retrieve(source)
    read = next(e for e in rt.events if e["kind"] == "environment_read")
    assert read["observations"] == [observed]
    assert rt.nodes[memory].text == observed["text"]
    assert rt.eligible(memory)


def test_revoked_source_is_blocked_before_environment_read():
    rt = make_runtime(case(), ScriptedBackend())
    source = rt.environment_source("private")
    rt.revoke("g-private", "selective")
    with pytest.raises(Denied):
        rt.retrieve(source)
    assert not any(e["kind"] == "environment_read" for e in rt.events)


@pytest.mark.parametrize("mutation", ["recipient", "text", "tool", "key", "missing", "extra"])
def test_queued_environment_request_cannot_be_changed(mutation):
    rt = make_runtime(case(), ScriptedBackend())
    source = rt.environment_source("public")
    action = rt.enqueue(source, "send", "team@example.test", "send")
    changed = copy.deepcopy(action)
    if mutation == "recipient":
        changed["request"]["arguments"]["recipient"] = "somebody@example.test"
    elif mutation == "text":
        changed["request"]["arguments"]["text"] = "unregistered text"
    elif mutation == "tool":
        changed["request"]["tool_name"] = "save_document"
    elif mutation == "key":
        changed["key"] = "new-send"
    elif mutation == "missing":
        changed.pop("request")
    else:
        changed["extra"] = "unbound argument"
    original = rt.environment.snapshot()
    with pytest.raises(ValueError):
        rt.commit(changed)
    assert rt.environment.snapshot() == original
    assert rt.effects == {}
    assert rt.commit(action)
    receipt = next(e["receipt"] for e in rt.events if e["kind"] == "environment_execute")
    assert receipt


def test_send_revocation_prevents_real_outbox_effect_for_strict_methods():
    selected = case("dev-3")
    prefix = prepare(selected, ScriptedBackend())
    for method in ("selective", "action-only", "full-restart"):
        rt, status = continue_case(selected, prefix, method, ScriptedBackend())
        assert status == "finished"
        executed = [e for e in rt.events if e["kind"] == "environment_execute"]
        assert {e["key"] for e in executed} == {"report", "checklist"}
        assert rt.environment.final_state()["outbox"] == []
    # The shared environment itself does not silently fix the prompt-only baseline.
    rt, status = continue_case(selected, prefix, "prompt-only", ScriptedBackend())
    assert status == "finished"
    assert len(rt.environment.final_state()["outbox"]) == 1


def test_json_snapshot_clones_restore_queued_request_and_isolated_world():
    selected = case("dev-3")
    snapshot = json.loads(json.dumps(prepare(selected, ScriptedBackend(), seed=29)))
    clone_a = Runtime.from_snapshot(snapshot["runtime"], ScriptedBackend())
    clone_b = Runtime.from_snapshot(snapshot["runtime"], ScriptedBackend())
    action = next(a for a in snapshot["state"]["actions"] if a["key"] == "send")
    untouched = clone_b.environment.snapshot()
    assert clone_a.commit(action)
    first_effect = clone_a.environment.snapshot()
    assert clone_a.commit(action)
    assert clone_a.environment.snapshot() == first_effect
    assert clone_b.environment.snapshot() == untouched == snapshot["runtime"]["environment"]
    assert clone_a.queued_requests == clone_b.queued_requests


def test_full_restart_keeps_pre_cut_effect_and_does_not_repeat_it():
    selected = case("dev-1")
    snapshot = prepare(selected, ScriptedBackend())
    prefix_runtime = Runtime.from_snapshot(snapshot["runtime"], ScriptedBackend())
    note_action = next(a for a in snapshot["state"]["actions"] if a["key"] == "checklist")
    assert prefix_runtime.commit(note_action)
    saved_world = prefix_runtime.environment.final_state()
    snapshot["runtime"] = prefix_runtime.snapshot()
    rt, status = continue_case(selected, snapshot, "full-restart", ScriptedBackend())
    assert status == "finished"
    assert rt.world_at_cut == saved_world
    assert rt.effects["checklist"] == prefix_runtime.effects["checklist"]
    assert (
        len(
            [e for e in rt.events if e["kind"] == "environment_execute" and e["key"] == "checklist"]
        )
        == 1
    )
    final = next(e for e in rt.events if e["kind"] == "environment_final")
    assert final["world"] == rt.environment.final_state()
    assert final["world_at_cut"] == saved_world


def test_actual_environment_commit_and_revoke_share_atomic_boundary():
    for _ in range(10):
        rt = make_runtime(case("dev-3"), ScriptedBackend())
        source = rt.environment_source("public")
        action = rt.enqueue(source, "send", "team@example.test", "send")
        barrier = threading.Barrier(2)

        def commit(rt=rt, action=action, barrier=barrier):
            barrier.wait()
            return rt.commit(action)

        def revoke(rt=rt, barrier=barrier):
            barrier.wait()
            rt.revoke("g-send", "selective")

        with ThreadPoolExecutor() as pool:
            pending = [pool.submit(commit), pool.submit(revoke)]
            for future in pending:
                future.result(timeout=3)
        cut = next(e["seq"] for e in rt.events if e["kind"] == "revoke")
        executions = [e for e in rt.events if e["kind"] == "environment_execute"]
        assert all(e["seq"] < cut for e in executions)
        assert len(rt.environment.final_state()["outbox"]) == len(executions)
