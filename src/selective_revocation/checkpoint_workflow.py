"""Optional executor checkpoints on the native report graph and its recovery policies."""

from dataclasses import replace
from uuid import uuid4

from langgraph.types import interrupt

from .checkpoint_evidence import CheckpointBackend
from .runtime import Runtime
from .workflow import build_graph, continue_case, prepare

NATIVE_CHECKPOINTS = {"executor_read": "sharing", "send_enqueued": "enqueue"}


class _PauseAfterExecutor(Runtime):
    def generate(self, role, inputs, **kwargs):
        artifact, reply = super().generate(role, inputs, **kwargs)
        if role == "executor":
            interrupt({"pending_report": artifact, "pending_send": reply.send})
        return artifact, reply


def prepare_checkpoint(case, checkpoint, backend, budget=None, *, seed=0):
    """Freeze a candidate prefix before any save or delivery, including native evidence."""
    if NATIVE_CHECKPOINTS.get(checkpoint) != case.checkpoint:
        raise ValueError(f"Invalid native case {case.checkpoint!r} for {checkpoint!r}")
    if checkpoint == "send_enqueued":
        observed = CheckpointBackend(backend)
        snapshot = prepare(case, observed, budget, seed=seed)
        snapshot["checkpoint_decision"] = observed.last_decision
        return snapshot

    # Start with the native sharing prefix, then let the native queue node run the
    # executor. Interrupt after a real reply and before the node can enqueue it.
    snapshot = prepare(case, backend, budget, seed=seed)
    rt = _PauseAfterExecutor.from_snapshot(snapshot["runtime"], backend)
    graph = build_graph(rt, replace(case, checkpoint="enqueue"))
    config = {"configurable": {"thread_id": str(uuid4())}}
    graph.invoke(snapshot["state"], config)
    stopped = graph.get_state(config)
    if stopped.next != ("queue",) or len(stopped.interrupts) != 1:
        raise RuntimeError("The executor did not pause before enqueue")
    state = {**snapshot["state"], **stopped.interrupts[0].value, "stage": "executor_read"}
    return {"state": state, "runtime": rt.snapshot()}


def continue_checkpoint(case, checkpoint, snapshot, method, backend):
    """Use main's revocation, memory repair, executor, and effect commit unmodified."""
    if NATIVE_CHECKPOINTS.get(checkpoint) != case.checkpoint:
        raise ValueError(f"Invalid native case {case.checkpoint!r} for {checkpoint!r}")
    expected_stage = "executor_read" if checkpoint == "executor_read" else "enqueue"
    if snapshot["state"].get("stage") != expected_stage:
        raise ValueError(f"Expected a {checkpoint} snapshot")
    if checkpoint == "executor_read":
        # The interrupted queue node never enqueued anything. Its observed input and
        # output remain in runtime history, subject to the native revocation policy.
        # Resume from main's pre-queue gate so it makes the post-withdrawal decision.
        state = snapshot["state"].copy()
        state.pop("pending_report")
        state.pop("pending_send")
        state["stage"] = "sharing"
        snapshot = {**snapshot, "state": state}
    return continue_case(case, snapshot, method, backend)
