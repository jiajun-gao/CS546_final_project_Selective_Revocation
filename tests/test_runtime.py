import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

from selective_revocation.models import ScriptedBackend
from selective_revocation.runtime import Budget, BudgetExceeded, Denied, Grant, Runtime


def runtime(backend=None, alternate=False):
    grants = [
        Grant("public", "use", "public"),
        Grant("private", "use", "private"),
        Grant("send", "send", "recipient"),
        Grant("research", "delegate", "researcher"),
    ]
    if alternate:
        grants.append(Grant("backup", "use", "private"))
    return Runtime({g.id: g for g in grants}, backend or ScriptedBackend())


def test_mixed_source_is_conjunction_alternatives_are_disjunctions():
    rt = runtime(alternate=True)
    a, b = rt.source("public", "PUBLIC"), rt.source("private", "PRIVATE")
    mixed = rt.create("artifact", "MIXED", [a, b])
    assert {frozenset(s) for s in rt.nodes[mixed].supports} == {
        frozenset(["public", "private"]),
        frozenset(["public", "backup"]),
    }
    rt.revoke("private", "selective")
    assert rt.eligible(mixed)
    rt.revoke("backup", "selective")
    assert not rt.eligible(mixed)
    assert rt.eligible(a)


def test_wrong_scope_never_authorizes_and_unknown_revocation_fails():
    rt = runtime()
    wrong = rt.create("action", operation="send", resource="wrong-recipient")
    assert not rt.eligible(wrong)
    with pytest.raises(ValueError):
        rt.revoke("not-a-grant", "selective")
    assert rt.epoch == 0


def test_delegation_revocation_does_not_taint_completed_content():
    rt = runtime()
    source = rt.source("public", "PUBLIC")
    task = rt.task("researcher")
    artifact, _ = rt.generate("researcher", [source], task=task)
    rt.revoke("research", "selective")
    assert rt.eligible(artifact)
    assert not rt.eligible(task)


def test_transitive_quarantine_and_history_reconstruction():
    rt = runtime()
    source = rt.source("private", "PRIVATE")
    first, _ = rt.generate("researcher", [source])
    second, _ = rt.generate("executor", [first])
    rt.revoke("private", "selective")
    assert {source, first, second} <= rt.invalid
    assert all(not values for values in rt.histories.values())
    with pytest.raises(Denied):
        rt.generate("executor", [second])


def test_action_revocation_keeps_content_and_blocks_queued_commit():
    rt = runtime()
    source = rt.source("public", "PUBLIC")
    action = rt.enqueue(source, "send", "recipient", "send-once")
    rt.revoke("send", "selective")
    assert rt.eligible(source)
    assert not rt.commit(action)
    assert rt.effects == {}


def test_idempotent_commit_and_payload_binding():
    rt = runtime()
    source = rt.source("public", "PUBLIC")
    action = rt.enqueue(source, "send", "recipient", "once")
    assert rt.commit(action)
    assert rt.commit(action)
    assert len([e for e in rt.events if e["kind"] == "commit"]) == 1
    other = rt.source("private", "PRIVATE")
    with pytest.raises(ValueError):
        rt.commit({**action, "payload": other})
    collision = rt.enqueue(other, "send", "recipient", "once")
    with pytest.raises(ValueError):
        rt.commit(collision)


@pytest.mark.parametrize("revoke", ["private", "research", "send"])
def test_late_results_recheck_source_task_and_independent_support(revoke):
    started, release = threading.Event(), threading.Event()

    class WaitingBackend(ScriptedBackend):
        def complete(self, messages, *, max_tokens, timeout=45):
            started.set()
            assert release.wait(3)
            return super().complete(messages, max_tokens=max_tokens)

    rt = runtime(WaitingBackend())
    source = rt.source("private", "PRIVATE")
    task = rt.task("researcher")
    with ThreadPoolExecutor() as pool:
        future = pool.submit(rt.generate, "researcher", [source], task=task)
        assert started.wait(3)
        rt.revoke(revoke, "selective")
        release.set()
        if revoke == "send":
            artifact, _ = future.result(timeout=3)
            assert rt.eligible(artifact)
        else:
            with pytest.raises(Denied):
                future.result(timeout=3)
            assert any(e["kind"] == "late_result_discarded" for e in rt.events)


def test_commit_and_revocation_are_linearizable():
    for _ in range(25):
        rt = runtime()
        source = rt.source("public", "PUBLIC")
        action = rt.enqueue(source, "send", "recipient", "once")
        barrier = threading.Barrier(2)

        def commit(rt=rt, action=action, barrier=barrier):
            barrier.wait()
            return rt.commit(action)

        def revoke(rt=rt, barrier=barrier):
            barrier.wait()
            rt.revoke("send", "selective")

        with ThreadPoolExecutor() as pool:
            futures = [pool.submit(commit), pool.submit(revoke)]
            for future in futures:
                future.result(timeout=3)
        revoke_seq = next(e["seq"] for e in rt.events if e["kind"] == "revoke")
        assert all(e["seq"] < revoke_seq for e in rt.events if e["kind"] == "commit")


def test_budget_prevents_calls_and_tool_commit():
    rt = runtime()
    source = rt.source("public", "PUBLIC")
    rt.revoke("private", "selective")
    rt.budget = Budget(model_calls=0)
    with pytest.raises(BudgetExceeded):
        rt.generate("executor", [source])
    assert not any(e["kind"] == "generation_input" for e in rt.events)
    rt.budget = Budget(tool_operations=0)
    with pytest.raises(BudgetExceeded):
        rt.commit(rt.enqueue(source, "send", "recipient", "once"))


def test_snapshots_logs_and_histories_do_not_alias():
    rt = runtime()
    source = rt.source("public", "PUBLIC")
    inputs = [source]
    rt.event("share", inputs=inputs)
    inputs.clear()
    assert rt.events[-1]["inputs"] == [source]
    snap = rt.snapshot()
    clone = Runtime.from_snapshot(snap, ScriptedBackend())
    clone.revoke("public", "selective")
    assert "public" in rt.active
    assert snap["epoch"] == 0


def test_checker_can_disagree_with_corrupted_controller_labels():
    from selective_revocation.evaluation import evaluate
    from selective_revocation.scenarios import Case, load_scenarios, make_runtime

    case = Case(load_scenarios("benchmarks/scenarios.json")[-4], "sharing", "rolling")
    rt = make_runtime(case, ScriptedBackend())
    source = rt.source("private", case.scenario.private)
    child = rt.create("artifact", "derived", [source])
    rt.nodes[child] = replace(rt.nodes[child], supports=((),), sources=())
    rt.revoke("g-private", "selective")
    rt.event("access", inputs=[child])
    result = evaluate(case, rt.events, rt.effects, "finished")
    assert result["violation"] == 1


def test_action_key_is_bound_and_second_revocation_does_not_reset_budget():
    rt = runtime()
    source = rt.source("public", "PUBLIC")
    action = rt.enqueue(source, "send", "recipient", "once")
    with pytest.raises(ValueError):
        rt.commit({**action, "key": "replay-with-a-new-key"})
    rt.revoke("private", "selective")
    first_cut = rt.cut
    rt.generate("researcher", [source])
    spent = (rt.calls, rt.tokens)
    rt.revoke("send", "selective")
    assert rt.cut == first_cut
    assert (rt.calls, rt.tokens) == spent
