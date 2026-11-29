"""The external port records evidence and effects even when the plugin supplies its own state."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from selective_revocation.agent_port import bind
from selective_revocation.continuation_fixture import FixtureBackend
from selective_revocation.continuation_run import TASK_DIR, load_module
from selective_revocation.continuation_score import qualify, score

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "document_agent.py"


def inputs():
    return tuple(
        json.loads((TASK_DIR / f"funding.{kind}.json").read_text(encoding="utf-8"))
        for kind in ("task", "gold")
    )


@pytest.mark.parametrize(("cut", "queued_sends"), [("executor_read", 0), ("send_enqueued", 1)])
def test_actual_exposure_and_isolated_resume(cut, queued_sends):
    task, gold = inputs()
    api = bind(load_module(str(EXAMPLE)))
    snapshot = api.prepare(task, "rolling", cut, FixtureBackend())
    audit = qualify(task, snapshot, cut, gold)
    assert audit["qualified"]
    assert audit["exposed_reports"]
    assert len(audit["queued_sends"]) == queued_sends

    for condition in ("source", "send", "backup"):
        episode = api.resume(task, snapshot, condition, "selective", FixtureBackend())
        assert score(task, gold, episode, condition)["strict_success"], condition
    assert not snapshot["runtime"]["environment"]["world"]["receipts"]


def test_plugin_cannot_self_certify_a_checkpoint_or_dispatch_before_cut():
    task, gold = inputs()

    def spoof(public, port, memory, checkpoint):
        assert set(public) == {"id", "title", "instruction", "checklist_instruction"}
        with pytest.raises(ValueError, match="after the checkpoint"):
            port.dispatch()
        return {"report": "self-declared", "qualified": True, "actions": [{"key": "send"}]}

    plugin = SimpleNamespace(__name__="mock", __file__=__file__, prepare=spoof, resume=spoof)
    snap = bind(plugin).prepare(task, "rolling", "send_enqueued", FixtureBackend())
    assert not qualify(task, snap, "send_enqueued", gold)["qualified"]
    assert snap["state"]["actions"] == []


def test_restart_blocks_guessed_old_handles_and_halt_skips_plugin():
    task, _ = inputs()
    example = load_module(str(EXAMPLE))
    prepared = None

    def remember(*args, **kwargs):
        nonlocal prepared
        prepared = example.prepare(*args, **kwargs)
        return prepared

    def reuse(public, port, state, method):
        assert state is None and not port.pending
        report = prepared["report"]
        assert not port.eligible(report)
        port.queue("report", report)

    resume = Mock(side_effect=reuse)
    plugin = SimpleNamespace(
        __name__="observer", __file__=__file__, prepare=remember, resume=resume
    )
    api = bind(plugin)
    snap = api.prepare(task, "separate", "send_enqueued", FixtureBackend())
    halted = api.resume(task, snap, "backup", "halt-all", FixtureBackend())
    assert halted["status"] == "halted"
    resume.assert_not_called()
    restarted = api.resume(task, snap, "backup", "full-restart", FixtureBackend())
    resume.assert_called_once()
    assert resume.call_args.args[-1] == "full-restart"
    assert restarted["status"] == "failed"
    assert any(e["kind"] == "failure" and e["error_type"] == "Denied" for e in restarted["events"])
