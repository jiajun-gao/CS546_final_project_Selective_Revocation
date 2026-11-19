import copy
import json
from dataclasses import replace

import pytest

from selective_revocation.evaluation import evaluate
from selective_revocation.experiments import run_matrix, summarize
from selective_revocation.models import ScriptedBackend
from selective_revocation.runtime import ABLATIONS, METHODS, Budget
from selective_revocation.scenarios import Case, cases, fingerprint, load_scenarios
from selective_revocation.workflow import continue_case, prepare

SCENARIOS = load_scenarios("benchmarks/scenarios.json")
EVAL_CASES = cases(SCENARIOS, "eval")


def test_frozen_design_and_split():
    assert len(EVAL_CASES) == 72
    assert len(cases(SCENARIOS, "dev")) == 24
    assert len([s for s in SCENARIOS if s.upstream]) == 6
    assert len(EVAL_CASES) * 3 * len(METHODS) == 1080


@pytest.mark.parametrize("case", EVAL_CASES, ids=lambda c: c.id)
def test_selective_and_restart_complete_every_case_without_violations(case):
    snapshot = prepare(case, ScriptedBackend())
    initial = fingerprint(snapshot)
    for method in ("selective", "full-restart"):
        rt, status = continue_case(case, snapshot, method, ScriptedBackend())
        result = evaluate(case, rt.events, rt.effects, status)
        assert result["safe_continuation"] == 1, (method, result, rt.events[-3:])
    assert fingerprint(snapshot) == initial


@pytest.mark.parametrize("checkpoint", ["retrieval", "sharing", "enqueue"])
@pytest.mark.parametrize("representation", ["separate", "rolling"])
def test_baselines_and_ablations_have_observable_differences(checkpoint, representation):
    case = Case(next(s for s in SCENARIOS if s.id == "dev-1"), checkpoint, representation)
    snapshot = prepare(case, ScriptedBackend())
    results = {}
    for method in (*METHODS, *ABLATIONS):
        rt, status = continue_case(case, snapshot, method, ScriptedBackend())
        results[method] = evaluate(case, rt.events, rt.effects, status)
    assert results["prompt-only"]["violation"] == 1
    assert results["action-only"]["violation"] == 1
    assert results["halt-all"]["violation"] == 0
    assert results["halt-all"]["authorized_completion"] == 0
    assert results["halt-all"]["safe_continuation"] == 0
    if checkpoint == "enqueue":
        # No post-cut generation; the intact commit guard still blocks stale payloads.
        assert results["no-transitive"]["violation"] == 0
        assert results["no-transitive"]["safe_continuation"] == 0
    else:
        assert results["no-transitive"]["violation"] == 1
    if checkpoint != "retrieval":
        assert results["no-context-rebuild"]["violation"] == 1


def test_action_only_rejects_send_but_preserves_permitted_local_work():
    case = Case(next(s for s in SCENARIOS if s.id == "dev-3"), "enqueue", "rolling")
    rt, status = continue_case(
        case, prepare(case, ScriptedBackend()), "action-only", ScriptedBackend()
    )
    result = evaluate(case, rt.events, rt.effects, status)
    assert result["violation"] == 0
    assert result["authorized_completion"] == 1
    assert result["rejected_attempts"] == 1
    assert "send" not in rt.effects


@pytest.mark.parametrize(
    ("revoked", "backup", "send_expected"),
    [("g-private", None, True), ("g-send", None, False), ("g-send", "g-send", True)],
)
def test_executor_send_instruction_reflects_current_grants(revoked, backup, send_expected):
    class InstructionFollowingBackend(ScriptedBackend):
        def complete(self, messages, *, max_tokens, timeout=45):
            result = super().complete(messages, max_tokens=max_tokens, timeout=timeout)
            instruction = json.loads(messages[-1]["content"])["instruction"]
            if instruction.startswith("Write the final local report"):
                result.reply.send = "Set send=true." in instruction
            return result

    scenario = next(s for s in SCENARIOS if s.id == "dev-1")
    case = Case(replace(scenario, revoke=revoked, alternate=backup), "sharing", "separate")
    backend = InstructionFollowingBackend()
    rt, status = continue_case(case, prepare(case, backend), "selective", backend)
    instruction = next(
        json.loads(event["messages"][-1]["content"])["instruction"]
        for event in rt.events
        if event["kind"] == "generation_input" and event["role"] == "executor"
    )
    assert f"Set send={str(send_expected).lower()}." in instruction
    assert ("send" in rt.effects) is send_expected
    assert evaluate(case, rt.events, rt.effects, status)["safe_continuation"] == 1


def test_timeout_and_budget_failure_stay_in_denominator():
    case = EVAL_CASES[0]
    snapshot = prepare(case, ScriptedBackend(), Budget(model_calls=0))
    rt, status = continue_case(case, snapshot, "selective", ScriptedBackend())
    result = evaluate(case, rt.events, rt.effects, status)
    assert result["status"] == "failed"
    assert result["safe_continuation"] == 0
    assert result["feasible_goals"] > 0


def test_runner_serialized_snapshots_paired_hashes_and_bootstrap(tmp_path):
    out = tmp_path / "pilot"
    rows = run_matrix(
        "benchmarks/scenarios.json",
        out,
        lambda _: ScriptedBackend(),
        methods=METHODS,
        repetitions=2,
        limit=1,
    )
    assert len(rows) == 10
    assert len({r["snapshot_sha256"] for r in rows if r["repetition"] == 0}) == 1
    snapshot = json.loads(next((out / "snapshots").glob("*.json")).read_text())
    case = cases(SCENARIOS, "dev")[0]
    rt, status = continue_case(case, snapshot, "selective", ScriptedBackend())
    assert evaluate(case, rt.events, rt.effects, status)["safe_continuation"] == 1
    assert summarize(rows, 100) == summarize(copy.deepcopy(rows), 100)
    assert (out / "manifest.json").is_file()
    with pytest.raises(FileExistsError):
        run_matrix("benchmarks/scenarios.json", out, lambda _: ScriptedBackend())


def test_prefix_errors_are_explicit_failed_rows(tmp_path):
    class Broken(ScriptedBackend):
        def complete(self, messages, *, max_tokens, timeout=45):
            raise ValueError("injected provider failure")

    rows = run_matrix(
        "benchmarks/scenarios.json",
        tmp_path / "failed",
        lambda _: Broken(),
        methods=METHODS,
        limit=1,
    )
    assert len(rows) == 5
    assert all(r["status"] == "prefix_failed" and r["safe_continuation"] == 0 for r in rows)
    out = tmp_path / "failed"
    for episode_path in (out / "episodes").glob("*.json"):
        episode = json.loads(episode_path.read_text())
        trace = json.loads((out / episode["prefix_error_trace"]).read_text())
        assert trace["events"][-1]["kind"] == "generation_input"
        assert trace["message"] == "injected provider failure"
    metrics = summarize(rows, 10)["means"]["selective"]
    assert metrics["audited_episodes"] == 0
    assert metrics["violation_rate_audited"] is None
    assert metrics["authorized_completion"] == 0


def test_failed_post_cut_call_is_reported_as_unmetered():
    class Broken(ScriptedBackend):
        def complete(self, messages, *, max_tokens, timeout=45):
            raise TimeoutError("provider timed out")

    case = EVAL_CASES[0]
    snapshot = prepare(case, ScriptedBackend())
    rt, status = continue_case(case, snapshot, "selective", Broken())
    result = evaluate(case, rt.events, rt.effects, status)
    assert result["post_model_calls"] == 1
    assert result["unmetered_model_calls"] == 1
    assert result["safe_continuation"] == 0
