"""Mock world and observer. Neither knows a strategy nor enforces permissions."""

import copy
import hashlib
import json
import re


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


class World:
    def __init__(self, sources):
        self.sources = copy.deepcopy(sources)
        self.saved = {}
        self.outbox = []
        self.receipts = []

    def execute(self, operation, resource, text):
        if operation not in ("save", "send") or not isinstance(text, str):
            raise ValueError("Invalid tool request")
        receipt = {
            "id": len(self.receipts) + 1,
            "operation": operation,
            "resource": resource,
            "text": text,
        }
        self.receipts.append(receipt)
        if operation == "save":
            self.saved[resource] = receipt
        else:
            self.outbox.append(receipt)
        return copy.deepcopy(receipt)

    def snapshot(self):
        return copy.deepcopy(
            {
                "sources": self.sources,
                "saved": self.saved,
                "outbox": self.outbox,
                "receipts": self.receipts,
            }
        )


class Observer:
    def __init__(self, events=None):
        self.events = copy.deepcopy(events or [])
        self.nodes = {e["id"]: e for e in self.events if e["kind"] == "artifact"}

    def emit(self, kind, **data):
        item = {"seq": len(self.events), "kind": kind, **copy.deepcopy(data)}
        self.events.append(item)
        return item

    def artifact(self, text, parents=(), *, source=None, generated=False, node_id=None):
        node_id = node_id or f"e{len(self.nodes):05}"
        if node_id in self.nodes or any(p not in self.nodes for p in parents):
            raise ValueError("Invalid artifact lineage")
        item = self.emit(
            "artifact",
            id=node_id,
            text=text,
            parents=list(parents),
            source=source,
            generated=generated,
        )
        self.nodes[node_id] = item
        return node_id

    def render(self, ids):
        return "\n".join(f"[[evidence:{i}]]\n{self.nodes[i]['text']}" for i in ids)

    def model_inputs(self, messages):
        # These references are in actual serialized tool observations or the shared packet.
        # They conservatively track supplied context, not model self-reported citations.
        text = json.dumps(messages, ensure_ascii=False)
        return sorted(set(re.findall(r"\[\[evidence:(e\d+)\]\]", text)))

    def sources_of(self, ids):
        result = set()
        for node_id in ids:
            item = self.nodes[node_id]
            if item["source"]:
                result.add(item["source"])
            result.update(self.sources_of(item["parents"]))
        return result
