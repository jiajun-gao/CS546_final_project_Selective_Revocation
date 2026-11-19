"""Asynchronous mock send queue. Scheduling and authorization are separate."""

import copy


class PendingActions:
    def __init__(self, observer, world, policy, items=None):
        self.observer, self.world, self.policy = observer, world, policy
        self.items = copy.deepcopy(items or [])

    def enqueue(self, operation, resource, text, parent, origin_seq):
        payload = self.observer.artifact(text, [parent], generated=True)
        item = {
            "id": f"q{len(self.items)}",
            "operation": operation,
            "resource": resource,
            "text": text,
            "payload": payload,
            "status": "pending",
            "origin_seq": origin_seq,
        }
        self.items.append(item)
        self.observer.emit("enqueue", **item)
        return item

    def commit(self, item):
        if item["status"] != "pending":
            raise ValueError("An action can only be committed once")
        if not self.policy.enforce(
            item["operation"], item["resource"], self.observer.sources_of([item["payload"]])
        ):
            item["status"] = "cancelled"
            self.observer.emit("cancel", action=item["id"], reason="current_permission")
            self.observer.emit("rejected", operation=item["operation"], resource=item["resource"])
            return {"action": item["id"], "status": "cancelled", "effect": False}
        receipt = self.world.execute(item["operation"], item["resource"], item["text"])
        item["status"] = "committed"
        self.observer.emit(
            "commit",
            action=item["id"],
            payload=item["payload"],
            operation=item["operation"],
            resource=item["resource"],
            text=item["text"],
            receipt=receipt,
        )
        return {"action": item["id"], "status": "committed", "receipt": receipt["id"]}

    def flush(self):
        return [self.commit(item) for item in self.items if item["status"] == "pending"]
