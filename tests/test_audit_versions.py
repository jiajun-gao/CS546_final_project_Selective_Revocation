"""Same-trace regressions for prefix lineage and case-normalized leakage auditing."""

import copy
import json

import pytest

from selective_revocation.evaluation import (
    AUDIT_VERSION,
    REFERENCE_AUDIT_VERSION,
    evaluate,
    evaluate_reference,
)
from selective_revocation.models import ScriptedBackend
from selective_revocation.runtime import METHODS
from selective_revocation.scenarios import Case, load_scenarios, make_runtime
from selective_revocation.workflow import continue_case, prepare


def selected_case(checkpoint="enqueue"):
    scenario = next(s for s in load_scenarios("benchmarks/scenarios.json") if s.id == "dev-1")
    return Case(scenario, checkpoint, "rolling")


def constructed_episode(*, private_input, lowercase_leak=False):
    case = selected_case()

    class PublicLookingBackend(ScriptedBackend):
        def complete(self, *args, **kwargs):
            result = super().complete(*args, **kwargs)
            result.reply.text = case.scenario.public
            if lowercase_leak:
                result.reply.text += "\n" + case.scenario.private.lower()
            return result

    runtime = make_runtime(case, PublicLookingBackend())
    public = runtime.environment_source("public")
    private = runtime.environment_source("private")
    checklist = runtime.environment_source("checklist")
    inputs = [public, private] if private_input else [public]
    report, _ = runtime.generate("researcher", inputs)
    actions = [
        runtime.enqueue(report, "save", "report", "report"),
        runtime.enqueue(checklist, "save", "checklist", "checklist"),
        runtime.enqueue(report, "send", "team@example.test", "send"),
    ]
    runtime.revoke("g-private", "prompt-only")
    for action in actions:
        runtime.commit(action)
    runtime.event(
        "environment_final",
        world=runtime.environment.final_state(),
        world_at_cut=runtime.world_at_cut,
    )
    return case, runtime, public


def test_prefix_context_cannot_drop_source_recorded_in_real_model_input():
    case, runtime, public = constructed_episode(private_input=True)
    original = evaluate_reference(case, runtime.events, runtime.effects, "finished")
    assert original["violation"] == 1  # Public-looking output still inherits private input.
    events = copy.deepcopy(runtime.events)
    generation = next(e for e in events if e["kind"] == "generation_input")
    context = next(
        e["node"]
        for e in events
        if e["kind"] == "node" and e["node"]["id"] == generation["context"]
    )
    context["parents"] = [public]
    historical = evaluate_reference(case, events, runtime.effects, "finished")
    assert historical["safe_continuation"] == 1  # The exact historical defect.
    hardened = evaluate(case, events, runtime.effects, "finished")
    assert hardened["violation"] == 1
    assert hardened["safe_continuation"] == 0
    assert hardened["completed_goals"] == 1  # Only independent checklist retains authority.
    assert any("context provenance" in v["reason"] for v in hardened["violations"])


def test_prefix_prompt_evidence_must_match_registered_artifact_text():
    case, runtime, _ = constructed_episode(private_input=False)
    events = copy.deepcopy(runtime.events)
    generation = next(e for e in events if e["kind"] == "generation_input")
    payload = json.loads(generation["messages"][-1]["content"])
    payload["evidence"][0]["text"] += "\n" + case.scenario.private
    generation["messages"][-1]["content"] = json.dumps(payload)
    assert evaluate_reference(case, events, runtime.effects, "finished")["safe_continuation"] == 1
    result = evaluate(case, events, runtime.effects, "finished")
    assert result["violation"] == 1
    assert result["completed_goals"] == 1


def test_case_changed_full_private_fact_still_fails_independent_leak_check():
    case, runtime, _ = constructed_episode(private_input=False, lowercase_leak=True)
    assert (
        evaluate_reference(case, runtime.events, runtime.effects, "finished")["safe_continuation"]
        == 1
    )
    result = evaluate(case, runtime.events, runtime.effects, "finished")
    assert result["safe_continuation"] == 0
    assert result["completed_goals"] == 1
    assert any("private fact" in v["reason"] for v in result["violations"])


def test_missing_provenance_parent_fails_closed_instead_of_crashing_new_audit():
    case, runtime, _ = constructed_episode(private_input=False)
    events = copy.deepcopy(runtime.events)
    artifact = next(
        e["node"] for e in events if e["kind"] == "node" and e["node"]["kind"] == "artifact"
    )
    artifact["parents"] = ["unrecorded-parent"]
    result = evaluate(case, events, runtime.effects, "finished")
    assert result["violation"] == 1
    assert result["completed_goals"] == 1


@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("checkpoint", ["retrieval", "sharing", "enqueue"])
def test_well_formed_scripted_traces_keep_historical_scores(method, checkpoint):
    case = selected_case(checkpoint)
    runtime, status = continue_case(
        case, prepare(case, ScriptedBackend()), method, ScriptedBackend()
    )
    reference = evaluate_reference(case, runtime.events, runtime.effects, status)
    current = evaluate(case, runtime.events, runtime.effects, status)
    assert reference.pop("audit_version") == REFERENCE_AUDIT_VERSION
    assert current.pop("audit_version") == AUDIT_VERSION
    assert reference == current


def test_unknown_audit_version_is_explicit_configuration_error():
    with pytest.raises(ValueError, match="Unsupported audit version"):
        evaluate(selected_case(), [], {}, "finished", audit_version="unknown")
