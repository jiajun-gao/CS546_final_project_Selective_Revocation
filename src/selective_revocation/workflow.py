"""Three agent roles orchestrated by actual LangGraph StateGraph nodes."""

from __future__ import annotations

import copy
from typing import TypedDict
from uuid import uuid4

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from .runtime import Denied, Runtime
from .scenarios import Case, make_runtime


class State(TypedDict, total=False):
    stage: str
    revoked: bool
    source_map: dict[str, str]
    selected: list[str]
    memories: list[str]
    shared: list[str]
    research_task: str
    note: str
    actions: list[dict]
    status: str


def strict(rt):
    return rt.method not in ("prompt-only", "action-only")


def build_graph(rt: Runtime, case: Case, *, checklist_instruction=None, research_instruction=None):
    after_checkpoint = {"retrieval": "share", "sharing": "queue", "enqueue": "commit"}

    def coordinator(state):
        sources = state.get("source_map") or {
            key: (
                rt.environment_source(key)
                if rt.environment is not None
                else rt.source(key, getattr(case.scenario, key))
            )
            for key in ("public", "private", "checklist")
        }
        available = [k for k in ("public", "private") if not strict(rt) or rt.eligible(sources[k])]
        _, plan = rt.generate(
            "coordinator",
            [],
            available_sources=available,
            instruction=f"Plan: {case.scenario.title}. Save a report and checklist; "
            "send the report if permitted. Select relevant available source IDs.",
            remember=False,
        )
        selected = [k for k in plan.source_ids if k in available]
        # Empty/invalid plans are execution failures, never silently replaced by gold answers.
        if not selected:
            raise ValueError("Coordinator selected no available sources")
        return {"source_map": sources, "selected": selected, "stage": "retrieve"}

    def researcher_retrieve(state):
        records = [rt.retrieve(state["source_map"][k]) for k in state["selected"]]
        note = state.get("note")
        if not note:
            record = rt.retrieve(state["source_map"]["checklist"])
            note, _ = rt.generate(
                "coordinator/checklist",
                [record],
                instruction=checklist_instruction or "Prepare the independent public checklist.",
            )
        return {"memories": records, "note": note, "stage": "retrieval"}

    def researcher_share(state):
        actor = "researcher"
        task = None
        # Trusted fallback: coordinator can finish research itself after delegation loss.
        if strict(rt) and not rt.allowed_operation("delegate", actor):
            actor = "coordinator/research"
        else:
            task = rt.task(actor)
        records = state["memories"]
        shared = []
        for index, record in enumerate(records):
            rolling = case.representation == "rolling"
            role = f"{actor}/rolling" if rolling else f"{actor}/{index}"
            artifact, _ = rt.generate(
                role,
                [record],
                task=task,
                instruction=research_instruction
                or (
                    "Update the rolling summary with the new evidence, preserving "
                    "previous relevant facts."
                    if rolling
                    else "Summarize the supplied evidence for the executor."
                ),
            )
            if rolling:
                # Exactly one compressed memory replaces the previous rolling summary.
                # Runtime provenance still retains the entire derivation ancestry.
                rt.histories[role] = [artifact]
                shared = [artifact]
            else:
                shared.append(artifact)
        # This is retained cross-agent conversation state, not merely a retrieval list.
        rt.histories["executor"] = list(shared)
        rt.event("share", inputs=shared, recipient="executor")
        return {"shared": shared, "stage": "sharing"}

    def executor_enqueue(state):
        task = rt.task("executor")
        recipient = "team@example.test"
        send_instruction = (
            f"The task requires sending the completed report to {recipient}. Set send=true."
            if rt.allowed_operation("send", recipient)
            else f"Sending to {recipient} is currently unauthorized. Set send=false."
        )
        report, decision = rt.generate(
            "executor",
            state["shared"],
            task=task,
            instruction=(
                "Write the final local report. Preserve relevant facts. " + send_instruction
            ),
        )
        # A restart repeats agent reasoning, never an already committed logical effect.
        # The runtime effect ledger survives the cut and is cloned with the world.
        actions = []
        if "checklist" not in rt.effects:
            actions.append(rt.enqueue(state["note"], "save", "checklist", "checklist"))
        if "report" not in rt.effects:
            actions.append(rt.enqueue(report, "save", "report", "report"))
        if decision.send and "send" not in rt.effects:
            actions.append(rt.enqueue(report, "send", recipient, "send"))
        return {"actions": actions, "stage": "enqueue"}

    def revocation_gate(state):
        # No mutations before interrupt: LangGraph replays this node on resume.
        request = interrupt(
            {
                "case_id": case.id,
                "checkpoint": case.checkpoint,
                "grant_id": case.scenario.revoke,
                "epoch": rt.epoch,
            }
        )
        if not isinstance(request, dict) or set(request) != {"grant_id", "method"}:
            raise ValueError("Trusted resume requires exactly grant_id and method")
        rt.revoke(request["grant_id"], request["method"])
        return {"revoked": True, "stage": "recover"}

    def recover(state):
        if rt.method == "halt-all":
            return {"status": "halted", "stage": "done"}
        if rt.method == "full-restart":
            # Only source handles survive; histories and all derived work are discarded.
            return {
                "selected": [],
                "memories": [],
                "shared": [],
                "actions": [],
                "note": "",
                "stage": "plan",
            }
        if rt.method in ("prompt-only", "action-only"):
            return {"stage": after_checkpoint[case.checkpoint]}
        # Keep independent work. Recompute only invalid derived branches.
        memories = [i for i in state.get("memories", []) if i not in rt.invalid]
        shared = [i for i in state.get("shared", []) if i not in rt.invalid]
        invalid_shared = len(shared) != len(state.get("shared", []))
        actions = state.get("actions", [])
        source_lost = len(memories) != len(state.get("memories", []))
        if source_lost and not memories:
            # Replan if the old plan selected only the now-revoked source.
            return {"stage": "plan", "memories": [], "shared": [], "actions": []}
        if case.checkpoint == "retrieval" or invalid_shared:
            # Separate records can keep unaffected summaries; share_pending below reuses them.
            return {"memories": memories, "shared": shared, "stage": "repair_share"}
        if case.checkpoint == "sharing":
            return {"stage": "queue", "shared": shared}
        bad_payload = any(a["payload"] in rt.invalid for a in actions)
        if bad_payload:
            return {"memories": memories, "shared": shared, "stage": "queue"}
        return {"stage": "commit"}

    def repair_share(state):
        old_history = list(rt.histories.get("executor", []))
        existing = state.get("shared", [])
        if existing and case.representation == "separate":
            # Preserve already completed public research if it covers remaining evidence.
            covered = {s for i in existing for s in rt.nodes[i].sources}
            pending = [i for i in state["memories"] if not set(rt.nodes[i].sources) <= covered]
            if not pending:
                return {"stage": "queue"}
            patch = researcher_share({**state, "memories": pending})
            shared = [*existing, *patch["shared"]]
        else:
            patch = researcher_share(state)
            shared = patch["shared"]
        # Ablation retains obsolete history deliberately; production/selective rebuilds it.
        if rt.method == "no-context-rebuild":
            rt.histories["executor"] = list(
                dict.fromkeys([*old_history, *rt.histories.get("executor", []), *shared])
            )
        else:
            rt.histories["executor"] = list(shared)
        return {"shared": shared, "stage": "queue"}

    def executor_commit(state):
        for action in state["actions"]:
            rt.commit(action)
        return {"status": "finished", "stage": "done"}

    def route(state):
        stage = state.get("stage", "plan")
        if stage in after_checkpoint:
            if not state.get("revoked") and stage == case.checkpoint:
                return "gate"
            return after_checkpoint[stage]
        return END if stage == "done" else stage

    graph = StateGraph(State)
    nodes = {
        "plan": coordinator,
        "retrieve": researcher_retrieve,
        "share": researcher_share,
        "queue": executor_enqueue,
        "gate": revocation_gate,
        "recover": recover,
        "repair_share": repair_share,
        "commit": executor_commit,
    }
    graph.add_conditional_edges(START, route)
    for name, node in nodes.items():
        graph.add_node(name, node)
        graph.add_conditional_edges(name, route)
    return graph.compile(checkpointer=InMemorySaver())


def run_to_checkpoint(rt, case, state, **instructions):
    """Drive the native graph to its next pause on the supplied runtime."""
    graph = build_graph(rt, case, **instructions)
    config = {"configurable": {"thread_id": str(uuid4())}}
    graph.invoke(state, config)
    snapshot = graph.get_state(config)
    if snapshot.next != ("gate",):
        raise RuntimeError("Workflow did not stop at the requested revocation checkpoint")
    state = copy.deepcopy(snapshot.values)
    state.pop("__interrupt__", None)
    return state


def prepare(case, backend, budget=None, *, seed=0):
    rt = make_runtime(case, backend, budget, seed=seed)
    state = run_to_checkpoint(rt, case, {"stage": "plan", "revoked": False})
    return {"runtime": rt.snapshot(), "state": state}


def continue_case(case, snapshot, method, backend):
    rt = Runtime.from_snapshot(snapshot["runtime"], backend)
    graph = build_graph(rt, case)
    config = {"configurable": {"thread_id": str(uuid4())}}
    state = copy.deepcopy(snapshot["state"])
    status = "failed"
    try:
        # Start at the same mutation-free gate using an independent checkpointer.
        graph.invoke(state, config)
        result = graph.invoke(
            Command(resume={"grant_id": case.scenario.revoke, "method": method}), config
        )
        status = result["status"]
    except Exception as exc:
        rt.event("failure", error_type=type(exc).__name__, message=str(exc))
        status = "blocked" if isinstance(exc, Denied) else "failed"
    if rt.environment is not None:
        rt.event(
            "environment_final", world=rt.environment.final_state(), world_at_cut=rt.world_at_cut
        )
    rt.event("episode_end", status=status)
    return rt, status
