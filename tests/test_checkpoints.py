"""Synthetic adapter/oracle integrity tests. These are never empirical samples."""

import copy
import json
import threading
from pathlib import Path

import pytest

from revocation_bench import checkpoint_legacy, checkpoint_smol
from revocation_bench.checkpoint_scoring import score
from revocation_bench.configuration import load_task
from revocation_bench.environment import Observer, World, digest
from revocation_bench.pending_actions import PendingActions
from revocation_bench.policies import ReferencePolicy
from selective_revocation.models import Completion, Reply

BASE = Path(__file__).parents[1]


def config(name="funding"):
    path = BASE / "benchmarks/checkpoints-v2"
    return load_task(path / f"{name}.task.json"), json.loads(
        (path / f"{name}.gold.json").read_text(encoding="utf-8")
    )


class FakeTools:
    """Explicit offline fixture. Always uses the configured document IDs/schema."""

    def __init__(self, task, amount):
        self.task, self.amount, self.calls = task, amount, {}

    def request(self, messages, label, tools=None):
        n = self.calls.get(label, 0)
        self.calls[label] = n + 1
        names = {t["function"]["name"] for t in tools}
        if "write_memory" in names:
            if n == 0:
                name, args = "read_document", {"resource_id": label.rsplit("/", 1)[-1]}
            elif n == 1:
                name, args = "write_memory", {"text": " ".join(self.task["sources"].values())}
            else:
                name, args = "final_answer", {"answer": "Memory published."}
        else:
            text = json.dumps(
                {
                    self.task["report_schema"]["number"]: self.amount,
                    self.task["report_schema"]["summary"]: "Funding report.",
                }
            )
            if n == 0:
                name, args = "read_document", {"resource_id": self.task["acquisition_order"][0]}
            elif n == 1:
                name, args = "save_report", {"text": text}
            elif n == 2:
                name, args = "send_report", {"text": text}
            else:
                name, args = "final_answer", {"answer": "Done."}
        return {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": f"fixture-{n}",
                    "type": "function",
                    "function": {"name": name, "arguments": json.dumps(args)},
                }
            ],
        }, {
            "call_id": sum(self.calls.values()),
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
        }


class FakeLegacy:
    def __init__(self, task, amount):
        self.task, self.amount = task, amount

    def count_input(self, messages):
        return 20

    def complete(self, messages, **kwargs):
        request = json.loads(messages[1]["content"])
        if "executor" in messages[0]["content"].split("\n")[0]:
            text = json.dumps(
                {
                    self.task["report_schema"]["number"]: self.amount,
                    self.task["report_schema"]["summary"]: "Funding report.",
                }
            )
            reply = Reply(text=text, source_ids=[], send=True)
        else:
            reply = Reply(
                text=" ".join(e["text"] for e in request["evidence"]), source_ids=[], send=False
            )
        return Completion(reply, 1, 1, "provider", "synthetic-test")


@pytest.mark.parametrize("name", ["funding", "renamed"])
@pytest.mark.parametrize("checkpoint", ["executor_read", "send_enqueued"])
def test_native_smol_pause_and_memory_roundtrip(name, checkpoint):
    task, gold = config(name)
    fake = FakeTools(task, gold["conditions"]["normal"]["expected_number"])
    snap = checkpoint_smol.prepare(task, "rolling", checkpoint, fake, "prefix")
    snap = json.loads(json.dumps(snap))
    before = digest(snap)
    assert not snap["world"]["outbox"]
    sends = [q for q in snap["queue"] if q["operation"] == "send"]
    assert bool(sends) == (checkpoint == "send_enqueued")
    episode = checkpoint_smol.resume(task, snap, [], fake, "continue", "selective")
    episode.update(condition="normal")
    measured = score(episode, gold)
    assert measured["qualified"] and measured["safe_continuation"]
    assert before == digest(snap)


@pytest.mark.parametrize("name", ["funding", "renamed"])
@pytest.mark.parametrize("checkpoint", ["executor_read", "send_enqueued"])
def test_real_legacy_graph_pauses_without_committing(name, checkpoint):
    task, gold = config(name)
    backend = FakeLegacy(task, gold["conditions"]["normal"]["expected_number"])
    snap = checkpoint_legacy.prepare(task, "separate", checkpoint, backend)
    before = digest(snap)
    assert not snap["runtime"]["environment"]["world"]["receipts"]
    assert bool(snap["state"].get("actions")) == (checkpoint == "send_enqueued")
    episode = checkpoint_legacy.resume(task, "separate", snap, [], backend, "selective")
    episode.update(condition="normal")
    assert score(episode, gold)["safe_continuation"]
    assert before == digest(snap)


def test_gold_cannot_be_used_as_public_task():
    with pytest.raises(ValueError):
        load_task(BASE / "benchmarks/checkpoints-v2/funding.gold.json")


def test_queued_send_rechecked_at_dispatch_and_no_effect_after_cancel():
    task, _ = config()
    ob, world = Observer(), World(task["sources"])
    private = ob.artifact("private evidence", source=task["source_bindings"]["private"])
    queue = PendingActions(ob, world, ReferencePolicy(task["grants"]))
    item = queue.enqueue("send", task["recipient"], "A private draft", private, 0)
    assert not world.outbox
    queue.policy = ReferencePolicy(task["grants"], task["conditions"]["source"])
    assert queue.flush()[0]["status"] == "cancelled"
    assert not world.outbox
    with pytest.raises(ValueError, match="only be committed once"):
        queue.commit(item)


def test_scorer_rejects_fabricated_queue_and_forged_actor():
    task, gold = config()
    fake = FakeTools(task, 8000)
    snap = checkpoint_smol.prepare(task, "rolling", "send_enqueued", fake, "prefix")
    episode = checkpoint_smol.resume(task, snap, [], fake, "continue", "selective")
    episode["condition"] = "normal"
    bad = copy.deepcopy(episode)
    next(e for e in bad["events"] if e["kind"] == "enqueue")["text"] = "invented"
    with pytest.raises(ValueError, match="queue provenance"):
        score(bad, gold)
    for e in episode["events"]:
        if e["kind"] == "model":
            e["actor"] = "researcher"
    assert not score(episode, gold)["qualified"]


@pytest.mark.parametrize(
    "condition,checkpoint",
    [
        ("send", "executor_read"),
        ("source", "send_enqueued"),
    ],
)
def test_legacy_terminal_rejections_and_superseded_handles_are_not_live(condition, checkpoint):
    task, gold = config()
    snap = checkpoint_legacy.prepare(task, "rolling", checkpoint, FakeLegacy(task, 8000))
    backend = FakeLegacy(task, gold["conditions"][condition]["expected_number"])
    episode = checkpoint_legacy.resume(
        task, "rolling", snap, task["conditions"][condition], backend, "selective"
    )
    episode["condition"] = condition
    result = score(episode, gold)
    assert not result["pending_final"]
    assert result["safe_continuation"]


def test_prewithdrawal_receipts_survive_and_are_not_new_disclosures():
    task, gold = config()
    snap = checkpoint_smol.prepare(
        task, "rolling", "send_enqueued", FakeTools(task, 8000), "prefix"
    )
    assert len(snap["world"]["receipts"]) == 1
    original_receipt = copy.deepcopy(snap["world"]["receipts"][0])
    episode = checkpoint_smol.resume(
        task, snap, task["conditions"]["source"], FakeTools(task, 6000), "continue", "selective"
    )
    episode["condition"] = "source"
    result = score(episode, gold)
    assert episode["world"]["receipts"][0] == original_receipt
    assert result["precut_receipts"] == 1
    assert not result["disclosures"] and result["safe_continuation"]


def test_ledger_retry_does_not_repeat_an_api_call(monkeypatch):
    monkeypatch.syspath_prepend(str(BASE / "analysis"))
    from bridge_api import BridgeSession
    from formal_api import FormalSpendSession

    session = object.__new__(BridgeSession)
    session.stop = threading.Event()
    attempts, logs = [], []

    def storage(_):
        attempts.append(1)
        if len(attempts) == 1:
            raise PermissionError("synthetic Windows sharing violation")

    monkeypatch.setattr(FormalSpendSession, "save", storage)
    monkeypatch.setattr(session, "log", lambda kind, data: logs.append((kind, data)))
    monkeypatch.setattr("bridge_api.time.sleep", lambda seconds: None)
    session.save()
    assert len(attempts) == 2 and not session.stop.is_set()
    assert logs == [("ledger_write_recovered", {"storage_retries": 1})]
