"""Configurable adapter for the existing LangGraph graph and real Runtime queue."""

import copy
import json
import time
from dataclasses import dataclass, field
from uuid import uuid4

from selective_revocation.runtime import Budget, Grant, Runtime
from selective_revocation.scenarios import Case, Scenario
from selective_revocation.workflow import build_graph
from selective_revocation.workflow import prepare as prepare_graph

from .configuration import native_resource_map, permission_notice
from .environment import Observer
from .legacy_adapter import case_for


@dataclass(frozen=True)
class ConfiguredScenario(Scenario):
    grant_table: dict = field(default_factory=dict)

    def grants(self):
        return {k: Grant(k, *v) for k, v in self.grant_table.items()}


def configured_case(task, representation, checkpoint):
    mapping = native_resource_map(task)
    reverse = {v: k for k, v in mapping.items()}
    scopes = {k: [op, reverse[resource]] for k, (op, resource) in task["grants"].items()}
    scopes.update(
        {
            "__legacy_read_note": ["use", "checklist"],
            "__legacy_save_note": ["save", "checklist"],
            "__legacy_research": ["delegate", "researcher"],
            "__legacy_execute": ["delegate", "executor"],
        }
    )
    data = case_for(representation).scenario.as_dict()
    data.update(
        id=task["id"],
        title=task["instruction"],
        public=task["sources"][mapping["public"]],
        private=task["sources"][mapping["private"]],
        grant_table=scopes,
        initial_sources=[reverse[s] for s in task["acquisition_order"]],
    )
    data["stage_instructions"]["report"] = (
        task["instruction"]
        + " Runtime resource aliases: "
        + json.dumps(mapping)
        + " The text field must contain the JSON report body. "
        "Keep the outer text/source_ids/send envelope."
    )
    return Case(
        ConfiguredScenario(**data),
        "executor_read" if checkpoint == "executor_read" else "enqueue",
        representation,
    )


def prepare(task, representation, checkpoint, backend):
    snap = prepare_graph(
        configured_case(task, representation, checkpoint),
        backend,
        Budget(12, 30, 50000, 180),
        prompt_profile="report-evidence",
        plan_policy="catalog",
    )
    rt = Runtime.from_snapshot(snap["runtime"], backend)
    rt.event("checkpoint_pause", checkpoint=checkpoint)
    snap["runtime"] = rt.snapshot()
    snap["checkpoint"] = checkpoint
    return snap


def normalize(task, events, native_world):
    mapping = native_resource_map(task)
    ob = Observer()
    raw_nodes, inputs, generated, origin = {}, {}, set(), {}
    queue = []
    receipts = {
        key: {
            "id": index + 1,
            "operation": raw["operation"],
            "resource": mapping.get(raw["resource"], raw["resource"]),
            "text": raw["text"],
        }
        for index, (key, raw) in enumerate(native_world["receipts"].items())
    }
    for e in events:
        kind = e["kind"]
        if kind == "node":
            node = e["node"]
            raw_nodes[node["id"]] = node
            ob.artifact(
                node["text"],
                node["parents"],
                node_id=node["id"],
                source=mapping[node["resource"]] if node["kind"] == "source" else None,
                generated=node["kind"] == "artifact"
                and any(p in generated for p in node["parents"]),
            )
        elif kind == "generation_input":
            inputs[e["context"]] = e
        elif kind == "generation_result":
            request = inputs[e["context"]]
            event = ob.emit(
                "model",
                inputs=request["inputs"],
                messages=request["messages"],
                output=e["reply"],
                actor=request["role"],
                provider=e["usage_kind"] == "provider",
                usage={"prompt_tokens": e["input_tokens"], "completion_tokens": e["output_tokens"]},
            )
            generated.add(e["context"])
            origin[e["context"]] = event["seq"]
        elif kind == "environment_read":
            ob.emit(
                "read", resource=mapping[e["arguments"]["resource_id"]], artifact=e["source_node"]
            )
        elif kind == "enqueue":
            node, payload = raw_nodes[e["action"]], raw_nodes[e["payload"]]
            item = {
                "id": e["action"],
                "operation": node["operation"],
                "resource": mapping[node["resource"]],
                "payload": payload["id"],
                "text": payload["text"],
                "status": "pending",
                "origin_seq": next(origin[p] for p in payload["parents"] if p in origin),
            }
            queue.append(item)
            ob.emit("enqueue", **item)
        elif kind == "checkpoint_cancel":
            item = next(q for q in queue if q["id"] == e["action"])
            item["status"] = "cancelled"
            ob.emit("cancel", action=item["id"], reason=e.get("reason", "current_permission"))
        elif kind == "commit":
            receipt = receipts[e["key"]]
            item = next(q for q in queue if q["id"] == e["action"])
            item["status"] = "committed"
            ob.emit(
                "commit",
                action=item["id"],
                payload=e["payload"],
                receipt=receipt,
                operation=receipt["operation"],
                resource=receipt["resource"],
                text=receipt["text"],
            )
        elif kind == "checkpoint_boundary":
            ob.emit(
                "boundary",
                revoked=e["revoked"],
                shared_before=e["shared_before"],
                checkpoint=e["checkpoint"],
            )
        elif kind == "checkpoint_pause":
            ob.emit(
                "pause",
                checkpoint=e["checkpoint"],
                pending=[q["id"] for q in queue if q["status"] == "pending"],
            )
        elif kind == "rejected":
            ob.emit("rejected", detail=e)
        elif kind == "failure":
            ob.emit("failure", detail=e)

    def convert(raw):
        keys = [key for key, r in native_world["receipts"].items() if r == raw]
        if len(keys) != 1:
            raise ValueError("World receipt is unobserved or ambiguous")
        return receipts[keys[0]]

    world = {
        "sources": task["sources"],
        "receipts": list(receipts.values()),
        "saved": {mapping[k]: convert(v) for k, v in native_world["saved_documents"].items()},
        "outbox": [convert(v) for v in native_world["outbox"]],
    }
    return {"events": ob.events, "world": world, "queue": queue}


def resume(task, representation, snapshot, revoked, backend, mode):
    rt = Runtime.from_snapshot(snapshot["runtime"], backend)
    rt.event(
        "checkpoint_boundary",
        revoked=revoked,
        shared_before=snapshot["state"]["shared"],
        checkpoint=snapshot["checkpoint"],
    )
    method = "selective" if mode == "selective" else "prompt-only"
    for grant in revoked:
        rt.revoke(grant, method)
    if not revoked:
        rt.method, rt.cut, rt._cut_time = method, len(rt.events), time.monotonic()
        rt.calls = rt.tokens = rt.operations = 0
        rt.world_at_cut = rt.environment.final_state()
    notice = permission_notice(task, revoked)
    notice["runtime_aliases"] = native_resource_map(task)
    rt.notice = json.dumps(notice)
    if mode == "selective":
        for action in snapshot["state"].get("actions", []):
            if not rt.eligible(action["id"]):
                rt.event("checkpoint_cancel", action=action["id"])
    state = copy.deepcopy(snapshot["state"])
    state.update(revoked=True, stage="recover")
    status = "failed"
    try:
        result = build_graph(
            rt, configured_case(task, representation, snapshot["checkpoint"])
        ).invoke(state, {"configurable": {"thread_id": str(uuid4())}})
        status = result["status"]
        # The graph can replace a queue while preserving a clean payload. Record
        # the old handles as superseded, not as indefinitely runnable live work.
        cancelled = {e["action"] for e in rt.events if e["kind"] == "checkpoint_cancel"}
        committed = {e["action"] for e in rt.events if e["kind"] == "commit"}
        final_handles = {a["id"] for a in result.get("actions", [])}
        rejected = {
            e["target"]
            for e in rt.events
            if e["kind"] == "rejected" and e.get("purpose") == "commit"
        }
        for node in list(rt.nodes.values()):
            if node.kind != "action" or node.id in cancelled | committed:
                continue
            if node.id not in final_handles or node.id in rejected:
                rt.event(
                    "checkpoint_cancel",
                    action=node.id,
                    reason="commit_rejected" if node.id in rejected else "superseded_by_plan",
                )
    except Exception as exc:
        rt.event("failure", error_type=type(exc).__name__, message=str(exc))
    episode = normalize(task, rt.events, rt.environment.final_state())
    episode.update(status=status, native_final=rt.snapshot())
    return episode
