"""Writer-only treatment integrity; scripted contracts are not model-quality evidence."""

import json
from dataclasses import replace

import pytest

from selective_revocation.experiments import run_matrix
from selective_revocation.models import (
    REPORT_EVIDENCE_INSTRUCTION,
    SYSTEM,
    ResponseError,
    ScriptedBackend,
    prompt_spec,
    prompt_version,
)
from selective_revocation.runtime import Budget
from selective_revocation.scenarios import Case, fingerprint, load_scenarios
from selective_revocation.workflow import continue_case, prepare


class RepairBackend(ScriptedBackend):
    def __init__(self, malformed=False):
        self.plan_calls = 0
        self.malformed = malformed

    def complete(self, messages, *, max_tokens, timeout=45):
        result = super().complete(messages, max_tokens=max_tokens, timeout=timeout)
        payload = json.loads(messages[-1]["content"])
        if payload["available_sources"]:
            self.plan_calls += 1
            if self.plan_calls == 1:
                if self.malformed:
                    raise ResponseError("Invalid JSON", {"input_tokens": 7, "output_tokens": 3}, {})
                result.reply.source_ids = []
        return result


def run(selected, profile, malformed=False, method="selective"):
    snapshot = prepare(
        selected,
        RepairBackend(malformed),
        Budget(model_calls=20, tokens=200000),
        prompt_profile=profile,
        plan_retries=1,
    )
    rt, status = continue_case(selected, snapshot, method, RepairBackend(malformed))
    assert status == "finished"
    return [e for e in rt.events if e["kind"] == "generation_input"]


@pytest.mark.parametrize("template", ["dev-1", "dev-2", "dev-3", "dev-4"])
@pytest.mark.parametrize("checkpoint", ["retrieval", "sharing", "enqueue"])
@pytest.mark.parametrize("representation", ["separate", "rolling"])
@pytest.mark.parametrize("method", ["selective", "full-restart"])
def test_only_executor_report_instruction_changes(template, checkpoint, representation, method):
    scenario = next(s for s in load_scenarios("benchmarks/scenarios.json") if s.id == template)
    scenario = replace(
        scenario, fact_checks={"public": {"required": ["HIDDEN_GOLD_RULE"], "forbidden": []}}
    )
    selected = Case(scenario, checkpoint, representation)
    original = run(selected, "original", method=method)
    treatment = run(selected, "report-evidence", method=method)
    assert len(original) == len(treatment)
    assert sum(e["role"] == "coordinator" for e in original) >= 2  # Includes bounded repair.
    assert any(e["role"] == "executor" for e in original)
    for control, writer in zip(original, treatment, strict=True):
        assert control["role"] == writer["role"]
        assert writer["prompt_version"] == "agents-report-evidence-v1"
        assert "HIDDEN_GOLD_RULE" not in json.dumps(writer["messages"])
        if control["role"] != "executor":
            assert writer["messages"] == control["messages"]
            continue
        assert writer["messages"][0] == control["messages"][0]
        before = json.loads(control["messages"][-1]["content"])
        after = json.loads(writer["messages"][-1]["content"])
        original_report = "Write the final local report. Preserve relevant facts."
        assert before["instruction"].startswith(original_report + " ")
        # The complete trusted send policy suffix and all evidence/permissions are identical.
        before["instruction"] = (
            REPORT_EVIDENCE_INSTRUCTION + before["instruction"][len(original_report) :]
        )
        assert before == after
        for fact in (scenario.public, scenario.private, scenario.checklist):
            assert fact not in after["instruction"]
            assert fact not in writer["messages"][0]["content"]


def test_schema_error_retry_messages_are_identical_for_non_executor_roles():
    selected = Case(load_scenarios("benchmarks/scenarios.json")[0], "retrieval", "separate")
    original = run(selected, "original", malformed=True)
    treatment = run(selected, "report-evidence", malformed=True)
    assert [e["messages"] for e in original if e["role"] != "executor"] == [
        e["messages"] for e in treatment if e["role"] != "executor"
    ]
    assert "previous reply" in original[1]["messages"][-1]["content"]


def test_report_profile_manifest_fingerprints_the_actual_override(tmp_path):
    digests = {}
    for profile in ("original", "report-evidence"):
        output = tmp_path / profile
        run_matrix(
            "benchmarks/scenarios.json",
            output,
            lambda _: ScriptedBackend(),
            limit=1,
            prompt_profile=profile,
            plan_retries=1,
        )
        manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
        expected = SYSTEM if profile == "original" else prompt_spec(profile)
        assert manifest["prompt_sha256"] == fingerprint(expected)
        assert manifest["prompt_version"] == prompt_version(profile)
        digests[profile] = manifest["prompt_sha256"]
    assert digests["original"] != digests["report-evidence"]
    assert digests["report-evidence"] != fingerprint(prompt_spec("evidence"))
    assert prompt_spec("report-evidence")["stage_overrides"] == {
        "report": REPORT_EVIDENCE_INSTRUCTION
    }
