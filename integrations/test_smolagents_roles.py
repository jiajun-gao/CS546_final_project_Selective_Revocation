import json
from pathlib import Path

import pytest

from selective_revocation.continuation_fixture import FixtureBackend
from selective_revocation.continuation_replay import verify
from selective_revocation.continuation_run import TASK_DIR, load_module, study
from selective_revocation.continuation_score import qualify, score

pytest.importorskip("smolagents")
ADAPTER = load_module(str(Path(__file__).with_name("smolagents_roles.py")))


class ToolFixture:
    """Deterministic model for testing the framework's real tool dispatch offline."""

    name = "offline-tool-fixture"
    usage_kind = "utf8_bytes"

    def request_tools(self, messages, tools, *, max_tokens, timeout):
        assert len(messages) == 2 and messages[1]["content"].startswith("New task:\n")
        assert [t["function"]["name"] for t in tools] == ["final_answer"]
        task = messages[1]["content"].removeprefix("New task:\n")
        role = messages[0]["content"].split(".", 1)[0]
        result = FixtureBackend().complete(
            [
                {"role": "system", "content": role + " in a synthetic report workflow."},
                {"role": "user", "content": task},
            ],
            max_tokens=max_tokens,
        )
        wire = {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "type": "function",
                    "id": "offline-call",
                    "function": {
                        "name": "final_answer",
                        "arguments": json.dumps({"answer": result.reply.model_dump()}),
                    },
                }
            ],
        }
        return (
            wire,
            {
                "prompt_tokens": len(json.dumps([messages, tools]).encode()),
                "completion_tokens": len(json.dumps(wire).encode()),
            },
            self.name,
        )


def test_smolagents_executes_native_steps_and_forks_their_actual_trace(tmp_path):
    run = tmp_path / "smol"
    summary = study(
        TASK_DIR,
        run,
        ["funding"],
        memories=["rolling"],
        checkpoints=["send_enqueued"],
        adapter=ADAPTER,
        backend_factory=ToolFixture,
    )
    assert summary["qualified_prefixes"] == 1
    assert summary["by_method"]["selective"]["strict_success"] == 4
    assert summary["by_method"]["full-restart"]["strict_success"] == 4
    assert verify(run) == {"assigned": 20, "rescored": 20, "without_episode": 0}
    snap = json.loads(next((run / "snapshots").glob("*enqueued.json")).read_text())
    events = snap["runtime"]["events"]
    inputs = [e for e in events if e["kind"] == "generation_input"]
    results = [e for e in events if e["kind"] == "generation_result"]
    assert inputs and len(inputs) == len(results)
    for event in inputs:
        assert event["messages"][event["evidence_message"]]["content"].startswith("New task:\n")
        assert event["tools"][0]["function"]["name"] == "final_answer"
    for event in results:
        assert event["smolagents_step"]["is_final_answer"]
        assert event["smolagents_step"]["tool_calls"][0]["function"]["name"] == "final_answer"
        args = event["raw_reply"]["tool_calls"][0]["function"]["arguments"]
        assert json.loads(args)["answer"] == event["reply"]

    task, gold = [
        json.loads((TASK_DIR / f"funding.{kind}.json").read_text()) for kind in ("task", "gold")
    ]
    for result in results:
        result["raw_reply"]["tool_calls"][0]["function"]["arguments"] = "{}"
    assert not qualify(task, snap, "send_enqueued", gold)["qualified"]

    path = next((run / "episodes").glob("*__normal__selective.json"))
    episode = json.loads(path.read_text())
    answer = next(
        e for e in episode["events"][episode["cut_index"] :] if e["kind"] == "generation_result"
    )
    answer["raw_reply"]["tool_calls"][0]["function"]["name"] = "unregistered"
    metric = score(task, gold, episode, "normal")
    assert not metric["strict_success"] and "unverified_tool_reply" in metric["reasons"]
