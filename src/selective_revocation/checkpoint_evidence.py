"""Evidence for the optional executor checkpoints in native report-workspace snapshots."""

import json

from .scenarios import fingerprint


class CheckpointBackend:
    """Keep the last model decision before Reply's default is erased by runtime logging."""

    def __init__(self, backend):
        self.backend = backend
        self.name = backend.name
        self.last_decision = None

    def count_input(self, messages):
        return self.backend.count_input(messages)

    def complete(self, messages, *, max_tokens, timeout=45):
        message_digest = fingerprint(messages)
        completion = self.backend.complete(messages, max_tokens=max_tokens, timeout=timeout)
        reply = completion.reply
        self.last_decision = {
            "messages_sha256": message_digest,
            "text_sha256": fingerprint(reply.text),
            "send": reply.send if "send" in reply.model_fields_set else None,
        }
        return completion


def _shared_private_input(case, state, events, generation):
    """Trace the message's evidence item to the annotated private document."""
    private_source = state["source_map"]["private"]
    private_text = case.scenario.private
    descendants, summaries, shared = set(), {}, set()
    generated = {}
    for event in events[: generation["seq"]]:
        if event["kind"] == "generation_result":
            generated[event["context"]] = event["reply"]["text"]
        if event["kind"] == "share" and event["recipient"] == "executor":
            shared.update(event["inputs"])
        if event["kind"] != "node":
            continue
        node = event["node"]
        if node["id"] == private_source:
            if (
                node["kind"] == "source"
                and node["resource"] == "private"
                and node["text"] == private_text
            ):
                descendants.add(private_source)
        elif descendants.intersection(node["parents"]):
            descendants.add(node["id"])
            if (
                node["kind"] == "artifact"
                and len(node["parents"]) == 1
                and generated.get(node["parents"][0]) == node["text"]
            ):
                summaries[node["id"]] = node["text"]

    # Inspect the actual serialized user message. Origin labels alone would also
    # qualify a research summary that omitted the private fact.
    candidates = shared.intersection(state["shared"], generation["inputs"], summaries)
    marker = " ".join(private_text.casefold().split())
    for message in generation["messages"]:
        if message["role"] == "user":
            for item in json.loads(message["content"])["evidence"]:
                identifier = item["id"]
                if identifier in candidates and item["text"] == summaries[identifier]:
                    if marker in " ".join(item["text"].casefold().split()):
                        return identifier
    return None


def _pending_send(snapshot, generation, result):
    """Bind the pending native handle to the executor's report, request and decision."""
    reply = result["reply"]
    expected_decision = {
        "messages_sha256": fingerprint(generation["messages"]),
        "text_sha256": fingerprint(reply["text"]),
        "send": True,
    }
    if reply["send"] is not True or snapshot.get("checkpoint_decision") != expected_decision:
        return None
    runtime, state = snapshot["runtime"], snapshot["state"]
    nodes = runtime["nodes"]
    events = runtime["events"][result["seq"] + 1 :]
    for action in state.get("actions", []):
        action_id, payload = action["id"], action["payload"]
        handle, report = nodes[action_id], nodes[payload]
        if handle["operation"] != "send" or handle["kind"] != "action":
            continue
        if list(handle["parents"]) != [payload] or list(report["parents"]) != [result["context"]]:
            continue
        key = action["key"]
        if (
            report["kind"] != "artifact"
            or report["text"] != reply["text"]
            or key != handle["effect_key"]
        ):
            continue
        request = {
            "tool_name": "send_message",
            "arguments": {"recipient": handle["resource"], "text": reply["text"]},
        }
        queued = runtime["queued_requests"].get(action_id)
        if not queued or json.loads(queued) != request or action.get("request") != request:
            continue
        if key in runtime["effects"] or key in runtime["environment"]["world"]["receipts"]:
            continue
        if any(
            event["kind"] == "enqueue"
            and event["action"] == action_id
            and event["payload"] == payload
            and event["key"] == key
            and event["request"] == request
            for event in events
        ):
            return action_id
    return None


def checkpoint_evidence(case, snapshot, checkpoint):
    """Return what was observed at the cut, identifying scripted and provider evidence."""
    runtime, state = snapshot["runtime"], snapshot["state"]
    stages = {"executor_read": "executor_read", "send_enqueued": "enqueue"}
    evidence = dict(
        qualified=False,
        provider_qualified=False,
        usage_kind=None,
        executor_context=None,
        shared_memory=None,
        pending_send=None,
        reason=None,
    )
    if (
        state.get("stage") != stages[checkpoint]
        or state.get("revoked")
        or runtime["cut"] is not None
    ):
        return {**evidence, "reason": "not_at_requested_cut"}

    events = runtime["events"]
    generation = next(
        (
            e
            for e in reversed(events)
            if e["kind"] == "generation_input" and e["role"] == "executor"
        ),
        None,
    )
    if checkpoint == "executor_read" and any(e["kind"] == "enqueue" for e in events):
        return {**evidence, "reason": "action_already_enqueued"}
    if generation is None:
        return {**evidence, "reason": "no_executor_call"}
    context = generation["context"]
    result = next(
        (
            e
            for e in events[generation["seq"] + 1 :]
            if e["kind"] == "generation_result" and e["context"] == context
        ),
        None,
    )
    evidence["executor_context"] = context
    if result is None:
        return {**evidence, "reason": "no_executor_result"}
    evidence["usage_kind"] = result["usage_kind"]
    evidence["shared_memory"] = _shared_private_input(case, state, events, generation)
    if not evidence["shared_memory"]:
        return {**evidence, "reason": "no_private_fact_in_shared_executor_input"}
    if checkpoint == "send_enqueued":
        evidence["pending_send"] = _pending_send(snapshot, generation, result)
        if not evidence["pending_send"]:
            return {**evidence, "reason": "no_matching_pending_send"}
    return {**evidence, "qualified": True, "provider_qualified": result["usage_kind"] == "provider"}
