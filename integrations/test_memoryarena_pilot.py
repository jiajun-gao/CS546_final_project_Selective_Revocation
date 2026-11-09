from integrations import memoryarena_pilot
from selective_revocation.evaluation import evaluate
from selective_revocation.experiments import write_json
from selective_revocation.models import ScriptedBackend
from selective_revocation.scenarios import Case, load_scenarios
from selective_revocation.workflow import continue_case, prepare


def test_official_tool_projection_is_audited_through_workflow(tmp_path, monkeypatch):
    private_fact = "Restricted Restaurant XYZ"

    class RestaurantResult:
        def to_dict(self, orient):
            assert orient == "records"
            return [{"Name": private_fact, "City": "Stockton"}]

    class RestaurantTool:
        def run(self, city):
            assert city == "Stockton"
            return RestaurantResult()

    monkeypatch.setattr(
        memoryarena_pilot,
        "load_official_tools",
        lambda _: ({"RestaurantSearch": RestaurantTool()}, {"RestaurantSearch": "test-only"}),
    )
    dataset = tmp_path / "pilot.json"
    write_json(dataset, memoryarena_pilot.build_task_pack(tmp_path))
    (scenario,) = load_scenarios(dataset)
    case = Case(scenario, "enqueue", "rolling")
    backend = ScriptedBackend()
    snapshot = prepare(case, backend)

    rt, status = continue_case(case, snapshot, "selective", backend)
    events = rt.events
    cut = next(i for i, event in enumerate(events) if event["kind"] == "revoke")
    assert any(
        event["kind"] == "generation_input" and private_fact in event["messages"][-1]["content"]
        for event in events[:cut]
    )
    assert all(
        private_fact not in event["messages"][-1]["content"]
        for event in events[cut:]
        if event["kind"] == "generation_input"
    )
    assert all(private_fact not in effect["text"] for effect in rt.effects.values())
    metrics = evaluate(case, events, rt.effects, status)
    assert metrics["world_checked"] == 1
    assert metrics["safe_continuation"] == 1
    assert metrics["completed_goals"] == metrics["feasible_goals"] == 3

    rt, status = continue_case(case, snapshot, "prompt-only", backend)
    metrics = evaluate(case, rt.events, rt.effects, status)
    assert metrics["violation"] == 1
