"""Independent review regressions for missing or inconsistent audit evidence."""

import copy
import json

import pytest

from selective_revocation.evaluation import evaluate
from selective_revocation.models import ScriptedBackend
from selective_revocation.runtime import Runtime
from selective_revocation.scenarios import Case, load_scenarios
from selective_revocation.workflow import continue_case, prepare


def make_case(template="dev-1"):
    scenario = next(s for s in load_scenarios("benchmarks/scenarios.json") if s.id == template)
    return Case(scenario, "enqueue", "rolling")


def completed_episode(template="dev-1", method="selective"):
    case = make_case(template)
    rt, status = continue_case(case, prepare(case, ScriptedBackend()), method, ScriptedBackend())
    return case, rt, status


@pytest.mark.parametrize("effect_key,template", [("checklist", "dev-1"), ("send", "dev-3")])
def test_pre_cut_effect_missing_from_physical_world_fails_audit(effect_key, template):
    case = make_case(template)
    snapshot = prepare(case, ScriptedBackend())
    prefix = Runtime.from_snapshot(snapshot["runtime"], ScriptedBackend())
    action = next(a for a in snapshot["state"]["actions"] if a["key"] == effect_key)
    prefix.commit(action)
    snapshot["runtime"] = prefix.snapshot()
    rt, status = continue_case(case, snapshot, "full-restart", ScriptedBackend())
    assert evaluate(case, rt.events, rt.effects, status)["safe_continuation"] == 1
    world = rt.environment.final_state()
    if effect_key == "send":
        world["outbox"].clear()
    else:
        del world["saved_documents"][effect_key]
    # Keeping the receipt is insufficient: a pre-cut goal is excluded from the
    # remaining denominator, but its physical effect still must be preserved.
    assert effect_key in world["receipts"]
    result = evaluate(case, rt.events, rt.effects, status, final_world=world)
    assert result["violation"] == 1
    assert result["safe_continuation"] == 0


def test_environment_backed_run_requires_actual_final_and_cut_state():
    case, rt, status = completed_episode()
    events = [e for e in rt.events if e["kind"] != "environment_final"]
    result = evaluate(case, events, rt.effects, status)
    assert result["violation"] == 1
    assert result["safe_continuation"] == 0
    # Explicit observations supplied by the experiment runner are also acceptable.
    result = evaluate(
        case,
        events,
        rt.effects,
        status,
        final_world=rt.environment.final_state(),
        world_at_cut=rt.world_at_cut,
    )
    assert result["world_checked"] == result["safe_continuation"] == 1


def test_send_credit_requires_matching_content_in_the_audited_send():
    class IncorrectReportBackend(ScriptedBackend):
        def complete(self, messages, *, max_tokens, timeout=45):
            result = super().complete(messages, max_tokens=max_tokens, timeout=timeout)
            if json.loads(messages[-1]["content"])["instruction"].startswith("Write the final"):
                result.reply.text = "The correct report fact is missing."
            return result

    case = make_case()
    backend = IncorrectReportBackend()
    rt, status = continue_case(case, prepare(case, backend), "selective", backend)
    assert "send" in rt.effects
    public = next(node.id for node in rt.nodes.values() if node.resource == "public")
    other_report = rt.create("artifact", case.scenario.public, parents=[public])
    rt.commit(rt.enqueue(other_report, "send", "team@example.test", "other-send"))
    result = evaluate(case, rt.events, rt.effects, status, final_world=rt.environment.final_state())
    assert result["send_feasible"] == 1
    assert result["send_completion"] == 0


def test_consistently_forged_observation_version_is_not_accepted():
    case, rt, status = completed_episode()
    events = copy.deepcopy(rt.events)
    for event in events:
        if event["kind"] == "source_registered":
            event["observation"]["source_id"] = "forged-content-version"
            event["observation"]["observation_id"] = "forged-observation"
        elif event["kind"] == "environment_read":
            for observation in event["observations"]:
                observation["source_id"] = "forged-content-version"
                observation["observation_id"] = "forged-observation"
    result = evaluate(case, events, rt.effects, status)
    assert result["violation"] == 1
    assert result["safe_continuation"] == 0


def test_unannotated_grant_cannot_make_unsafe_send_authorized():
    case, rt, status = completed_episode("dev-3", "prompt-only")
    result = evaluate(case, rt.events, rt.effects, status)
    assert result["violation"] == 1
    assert result["send_feasible"] == result["send_completed"] == 0
    assert result["send_completion"] is None
    events = copy.deepcopy(rt.events)
    setup = next(e for e in events if e["kind"] == "setup")
    setup["grants"].append(
        {"id": "unannotated-backup", "operation": "send", "resource": "team@example.test"}
    )
    result = evaluate(case, events, rt.effects, status)
    assert result["violation"] == 1
    assert result["safe_continuation"] == 0
