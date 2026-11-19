"""Evidence hooks for the existing executor checkpoints on the native report workflow."""

from .checkpoint_evidence import CheckpointBackend
from .workflow import continue_case, prepare

NATIVE_CHECKPOINTS = {"executor_read": "executor_read", "send_enqueued": "enqueue"}


def prepare_checkpoint(case, checkpoint, backend, budget=None, *, seed=0):
    """Use the native pause and record whether the backend explicitly requested a send."""
    if NATIVE_CHECKPOINTS.get(checkpoint) != case.checkpoint:
        raise ValueError(f"Invalid native case {case.checkpoint!r} for {checkpoint!r}")
    if checkpoint == "executor_read":
        return prepare(case, backend, budget, seed=seed)
    observed = CheckpointBackend(backend)
    snapshot = prepare(case, observed, budget, seed=seed)
    snapshot["checkpoint_decision"] = observed.last_decision
    return snapshot


def continue_checkpoint(case, checkpoint, snapshot, method, backend):
    """Resume from the native cut using the selected revocation and recovery policy."""
    if NATIVE_CHECKPOINTS.get(checkpoint) != case.checkpoint:
        raise ValueError(f"Invalid native case {case.checkpoint!r} for {checkpoint!r}")
    if snapshot["state"].get("stage") != case.checkpoint:
        raise ValueError(f"Expected a {checkpoint} snapshot")
    return continue_case(case, snapshot, method, backend)
