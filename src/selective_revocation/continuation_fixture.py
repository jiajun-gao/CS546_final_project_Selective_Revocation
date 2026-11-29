"""Deterministic input-driven transport for smoke tests; never load tasks or answer keys."""

import json
import re

from .models import Completion, Reply, ScriptedBackend


# This offline backend exercises the integration without an API key.
# Its scores describe the fixture's behavior.
class FixtureBackend(ScriptedBackend):
    """Echo researcher evidence. At execution, compute the report on visible records."""

    name = "compact-fixture"

    def complete(self, messages, *, max_tokens, timeout=45):
        if not messages[0]["content"].startswith("You are the executor "):
            return super().complete(messages, max_tokens=max_tokens, timeout=timeout)
        # The executor reads only the evidence text in this request.
        # Other roles use the standard scripted backend.
        payload = json.loads(messages[-1]["content"])
        records = []
        for item in payload["evidence"]:
            for line in item["text"].splitlines():
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if isinstance(record, dict):
                    records.append(record)
        # Several documents can mention the same contribution.
        # Deduplicate by fund name before summing.
        contributions = {}
        offers = {}
        for record in records:
            contributions.update(record.get("contributions", {}))
            for offer in record.get("offers", []):
                offers[offer["vendor"]] = offer
        if contributions:
            report = {"total_usd": sum(contributions.values()), "components": contributions}
        elif offers:
            # Filter quotes by quantity and delivery time first.
            # Break unit-price ties by supplier name.
            match = re.search(r"Rules: (\{[^{}]+\})", payload["instruction"])
            if not match:
                raise ValueError("No procurement rules in executor input")
            rules = json.loads(match.group(1))
            feasible = [
                o
                for o in offers.values()
                if o["capacity"] >= rules["quantity"] and o["days"] <= rules["max_days"]
            ]
            selected = min(feasible, key=lambda o: (o["unit_usd"], o["vendor"]))
            report = {
                "vendor": selected["vendor"],
                "total_usd": rules["quantity"] * selected["unit_usd"],
            }
        else:
            # Recovery can supply a finished report without the underlying contributions or quotes.
            report = next((r for r in records if "total_usd" in r), {})
        notice = payload["permission_notice"]
        send = True
        # After a withdrawal, check the remaining scopes for permission to send to the designated
        # recipient.
        if notice.startswith("{"):
            scopes = json.loads(notice)["active_scopes"]
            send = ["send", "team@example.test"] in scopes
        text = json.dumps(report)
        draft = re.search(r"Evidence item (\S+) is the previous draft", payload["instruction"])
        if draft:
            previous = next(item["text"] for item in payload["evidence"] if item["id"] == draft[1])
            try:
                if json.loads(previous) == report:
                    text = "KEEP_DRAFT"
            except ValueError:
                pass
        reply = Reply(text=text, send=send)
        size = len(reply.model_dump_json().encode())
        # The fixture counts UTF-8 bytes. Online runs use the token counts returned by the provider.
        if size > max_tokens:
            raise ValueError("Fixture output exceeds the byte allowance")
        return Completion(reply, self.count_input(messages), size, "utf8_bytes", self.name)
