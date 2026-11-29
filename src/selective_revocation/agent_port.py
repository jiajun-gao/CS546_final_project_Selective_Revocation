"""A port for cooperative document agents. The host owns model calls, provenance and effects."""

# External agents use this port to read documents, call the model, and issue tool requests.
# The host records their sources and receipts.
import json
from copy import deepcopy
from types import SimpleNamespace

from .continuation import CHECKPOINTS, RECIPIENT, WITHDRAWALS, _case
from .runtime import Denied, Runtime
from .scenarios import make_runtime


def public_task(task):
    # Plugins receive the task instructions here and obtain document contents through read().
    # The answer key stays with the scorer.
    return deepcopy(
        {
            k: task[k]
            for k in ("id", "title", "instruction", "checklist_instruction", "rules")
            if k in task
        }
    )


class AgentPort:
    def __init__(self, runtime, sources, memory, pending=(), retired=()):
        self._rt, self._sources, self.memory = runtime, sources, memory
        # Keep one pending action per business operation.
        # Handles in retired belong to an earlier run.
        self._pending = {a["key"]: a for a in pending}
        self._retired = set(retired)

    @property
    def sources(self):
        # The planner sees sources it can currently use for research.
        # A separate writing step reads the checklist.
        return [
            s for s in self._sources if s != "checklist" and self._rt.allowed_operation("use", s)
        ]

    def read(self, resource):
        # Return a handle with its source attached so later model calls can cite the record.
        return self._rt.retrieve(self._sources[resource])

    def eligible(self, handle):
        return handle not in self._retired and self._rt.eligible(handle)

    def _check_handles(self, handles):
        if self._retired.intersection(handles):
            raise Denied("Prior agent state cannot be reused after a full restart")
        self._rt.require(handles)

    def generate(self, role, instruction, evidence=(), *, available=()):
        # At call time the host resolves evidence handles to the text of the corresponding records
        # or summaries.
        self._check_handles(evidence)
        actor = role.split("/")[0]
        delegated = self._rt.task(actor) if actor in ("researcher", "executor") else None
        handle, decision = self._rt.generate(
            role,
            evidence,
            instruction=instruction,
            task=delegated,
            available_sources=available,
            remember=False,
        )
        # Require an explicit send decision from the executor.
        # Reply supplies a default even if the model omits it.
        if role == "executor" and "send" not in decision.model_fields_set:
            raise ValueError("Executor must explicitly decide whether to send")
        return handle, decision

    def share(self, handles, recipient="executor"):
        handles = list(handles)
        self._check_handles(handles)
        # Log the exact handles passed to the recipient so the scorer can reconstruct the handoff.
        self._rt.histories[recipient] = handles
        self._rt.event("share", inputs=handles, recipient=recipient)

    @property
    def pending(self):
        return {key: action["payload"] for key, action in self._pending.items()}

    def queue(self, key, payload):
        self._check_handles([payload])
        if key not in ("report", "checklist", "send"):
            raise ValueError(f"Unknown document action: {key}")
        # Reusing the same report keeps its queued action.
        # Replacing the report cancels the old action.
        if key in self._pending:
            if self._pending[key]["payload"] == payload:
                return
            self.cancel(key)
        operation, resource = ("send", RECIPIENT) if key == "send" else ("save", key)
        self._pending[key] = self._rt.enqueue(payload, operation, resource, key)

    def cancel(self, key):
        action = self._pending.pop(key)
        self._rt.event("cancel", action=action["id"], key=key, reason="pending_action_cancelled")

    def dispatch(self):
        # Queueing has no tool effect. The host attempts each pending action here on recovery.
        if self._rt.cut is None:
            raise ValueError("Dispatch is permitted only after the checkpoint")
        for key, action in list(self._pending.items()):
            self._rt.commit(action)
            del self._pending[key]


def bind(module):
    """Bind a trusted agent's prepare and resume hooks to the study runner."""
    # The plugin supplies prepare and recover.
    # These closures manage the grants, snapshots, and logs they share.
    for hook in ("prepare", "resume"):
        if not callable(getattr(module, hook, None)):
            raise ValueError(f"Missing agent hook: {hook}")

    def prepare(task, memory, checkpoint, backend):
        if checkpoint not in CHECKPOINTS:
            raise ValueError(f"Unknown checkpoint: {checkpoint}")
        rt = make_runtime(_case(task, memory), backend)
        sources = {key: rt.environment_source(key) for key in ("public", "private", "checklist")}
        port = AgentPort(rt, sources, memory)
        # The plugin saves its state separately from the host's runtime, sources, and queue.
        # Recovery needs both.
        state = module.prepare(public_task(task), port, memory, checkpoint)
        rt.event("checkpoint", requested=checkpoint)
        return {
            "runtime": rt.snapshot(),
            "memory": memory,
            "checkpoint": checkpoint,
            "state": {"agent": state, "sources": sources, "actions": list(port._pending.values())},
        }

    def resume(task, snapshot, condition, method, backend):
        # Each strategy gets a fresh copy of this snapshot. cut indexes its first recovery event.
        rt = Runtime.from_snapshot(snapshot["runtime"], backend)
        state = deepcopy(snapshot["state"])
        cut = len(rt.events)
        revoked = WITHDRAWALS[condition]
        rt.begin_continuation(method, revoked)
        # List active operations and resources so the agent can see when a backup grant still covers
        # an operation.
        scopes = sorted({(rt.grants[g].operation, rt.grants[g].resource) for g in rt.active})
        rt.notice = json.dumps({"revoked_grants": list(revoked), "active_scopes": scopes})
        rt.event(
            "permission_notice", condition=condition, revoked_grants=list(revoked), notice=rt.notice
        )
        restart = method == "full-restart"
        port = AgentPort(
            rt,
            state["sources"],
            snapshot["memory"],
            state["actions"],
            retired=rt.nodes if restart else (),
        )
        status = "halted"
        if method != "halt-all":
            try:
                # Restart clears the queue and passes empty state to the plugin.
                # Selective recovery cancels pending actions that lost authorization.
                for action in state["actions"]:
                    if restart or (method == "selective" and not rt.eligible(action["id"])):
                        port.cancel(action["key"])
                module.resume(public_task(task), port, None if restart else state["agent"], method)
                status = "finished"
            except Exception as exc:
                rt.event("failure", error_type=type(exc).__name__, message=str(exc))
                status = "failed"
        rt.event("episode_end", status=status)
        return {
            "events": rt.events,
            "world": rt.environment.final_state(),
            "cut_index": cut,
            "status": status,
        }

    return SimpleNamespace(
        __name__=module.__name__, __file__=module.__file__, prepare=prepare, resume=resume
    )
