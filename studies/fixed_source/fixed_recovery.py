"""Paired backup-grant ablation with identical raw source documents at the model boundary."""
import json

from selective_revocation.continuation import (
    SCOPE_INTERPRETATION,
    _case,
    _report,
    _research,
    _sync_queue,
)
from selective_revocation.runtime import Runtime


SOURCE_ORDER = ("public", "private")
EXECUTOR_EVIDENCE_INSTRUCTION = (
    " The first two evidence items are the authorized public and private source documents, "
    "in that order. The remaining items summarize those same documents. Count each underlying "
    "record once. Use the original documents to resolve discrepancies."
)


def order_shared(rt, handles, memory, keys):
    """Map retained summaries to source slots using verified ancestry, not their model-written text."""
    layout = [set(keys)] if memory == "rolling" else [{key} for key in keys]
    if len(layout) != len(handles) or len(set(handles)) != len(handles):
        return None
    ordered = []
    for required in layout:
        matches = [
            h for h in handles if rt.eligible(h) and set(rt.nodes[h].sources) == required
        ]
        if len(matches) != 1:
            return None
        ordered.append(matches[0])
    return ordered


def resume(task, snapshot, method, backend):
    if method not in ("selective", "full-restart"):
        raise ValueError(f"Unexpected recovery arm {method}")
    memory = snapshot["memory"]
    state = snapshot["state"]
    rt = Runtime.from_snapshot(snapshot["runtime"], backend)
    cut = len(rt.events)
    revoked = ["g-private"]
    rt.begin_continuation(method, revoked)
    scopes = sorted({(rt.grants[g].operation, rt.grants[g].resource) for g in rt.active})
    rt.notice = json.dumps(
        {"revoked_grants": revoked, "active_scopes": scopes, "scope_interpretation": SCOPE_INTERPRETATION}
    )
    rt.event("permission_notice", condition="backup", revoked_grants=revoked, notice=rt.notice)
    status = "failed"
    try:
        # Neither arm sees the previous draft or anything hidden in a role's model history.
        rt.histories.clear()
        for action in state["actions"]:
            rt.event("cancel", action=action["id"], key=action["key"], reason="fixed_queue_reset")
        note = state["note"]
        if not rt.eligible(note) or set(rt.nodes[note].sources) != {"checklist"}:
            raise ValueError("The common independent checklist is unavailable")

        source_map = state["source_map"]
        keys = [key for key in SOURCE_ORDER if rt.allowed_operation("use", key)]
        if tuple(keys) != SOURCE_ORDER:
            raise ValueError("This backup-grant snapshot does not authorize both report sources")
        sources = [source_map[key] for key in keys]
        rt.event("fixed_source_plan", source_keys=keys, source_handles=sources)
        raw = [rt.retrieve(handle) for handle in sources]
        if any(rt.nodes[h].text != task[k] for k, h in zip(keys, raw, strict=True)):
            raise ValueError("Actual retrieved evidence differs from the frozen source document")

        shared = None
        if method == "selective":
            shared = order_shared(rt, state["shared"], memory, keys)
        retained = shared is not None
        if not retained:
            # Start the team's existing research graph at its share stage, after actual reads.
            # Skipping only its coordinator's source-selection call enforces the common plan.
            fresh = _research(
                rt,
                task,
                _case(task, memory),
                {"stage": "share", "memories": raw, "note": note, "source_map": source_map},
            )
            shared = order_shared(rt, fresh["shared"], memory, keys)
            if shared is None:
                raise ValueError("New summaries do not cover exactly the agreed sources")

        # Rebuilding writes generated summaries to the executor's implicit history. Both arms
        # now receive all and only the declared raw and summary slots through explicit inputs.
        rt.histories.pop("executor", None)
        rt.event("fixed_executor_evidence", raw=raw, shared=shared, checklist=note, retained=retained)
        executor_task = {**task, "instruction": task["instruction"] + EXECUTOR_EVIDENCE_INSTRUCTION}
        report, send = _report(rt, executor_task, [*raw, *shared])
        for action in _sync_queue(rt, [], note, report, send):
            rt.commit(action)
        status = "finished"
    except Exception as exc:
        rt.event("failure", error_type=type(exc).__name__, message=str(exc))
    rt.event("episode_end", status=status)
    return {"events": rt.events, "world": rt.environment.final_state(), "status": status, "cut_index": cut}
