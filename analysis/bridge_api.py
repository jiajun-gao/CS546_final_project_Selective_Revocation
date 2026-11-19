"""One shared, reserved ledger for legacy JSON and native smolagents tool calls."""

import json
import time
from urllib import request

from event_budget_api import INPUT_PRICE, MODEL, OUTPUT_PRICE, NoRedirect, charge_bound, digest
from formal_api import FormalSpendSession

from selective_revocation.models import Completion, Reply


class BridgeSession(FormalSpendSession):
    def save(self):
        # A transient Windows sharing violation is a storage failure, not a reason
        # to repeat an HTTP request. Retry only the atomic ledger replacement.
        for attempt in range(6):
            try:
                super().save()
                if attempt:
                    self.log("ledger_write_recovered", {"storage_retries": attempt})
                return
            except PermissionError:
                if attempt == 5:
                    self.stop.set()
                    raise
                time.sleep(min(0.05 * 2**attempt, 0.4))

    def request(self, messages, label, *, tools=None, json_mode=False, max_tokens=1536, timeout=45):
        body = {
            "model": MODEL,
            "messages": messages,
            "temperature": 0.2,
            "thinking": {"type": "disabled"},
            "stream": False,
            "max_tokens": min(max_tokens, 1536),
        }
        if tools:
            body.update(tools=tools, tool_choice="auto", parallel_tool_calls=False)
        elif json_mode:
            body["response_format"] = {"type": "json_object"}
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        if len(raw) > 100_000:
            raise ValueError("Request byte ceiling")
        reserve = (len(raw) + 4096) * INPUT_PRICE + body["max_tokens"] * OUTPUT_PRICE
        with self.mutex:
            calls = self.ledger["calls"]
            if self.stop.is_set() or len(calls) - self.start_index >= 600:
                raise RuntimeError("Session stopped / request cap")
            if (
                sum(charge_bound(c) for c in calls) + reserve > self.cumulative_cap
                or sum(charge_bound(c) for c in calls[self.start_index :]) + reserve > self.new_cap
            ):
                self.stop.set()
                raise RuntimeError("Spend cap reached before request")
            record = {
                "call_id": len(calls) + 1,
                "label": label,
                "status": "reserved",
                "reserved_usd": reserve,
                "request_bytes": len(raw),
                "started_unix": time.time(),
            }
            calls.append(record)
            self.save()
            self.log("request", {**record, "body": body, "messages_sha256": digest(messages)})
        start = time.perf_counter()
        req = request.Request(
            "https://api.deepseek.com/chat/completions",
            data=raw,
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + self.key},
        )
        try:
            with request.build_opener(NoRedirect).open(req, timeout=timeout) as response:
                data = json.loads(response.read())
        except (OSError, TimeoutError, ValueError) as exc:
            with self.mutex:
                record.update(
                    status="transport_error",
                    error_type=type(exc).__name__,
                    http_status=getattr(exc, "code", None),
                )
                self.save()
                self.log("error", record)
                self.stop.set()
            raise RuntimeError(
                f"Transport failure {record['error_type']}: {record['http_status']}"
            ) from None
        with self.mutex:
            record.update(
                status="received",
                returned_model=data.get("model", ""),
                usage=data.get("usage", {}),
                response_id=data.get("id"),
                latency_s=time.perf_counter() - start,
            )
            record["peak_uncached_estimate_usd"] = charge_bound(record)
            self.returned_models.add(record["returned_model"])
            self.log("response", {**record, "body": data})
            # Preserve the actual reply even if reconciliation cannot be written.
            self.save()
            if record["returned_model"] != MODEL or not all(
                type(record["usage"].get(k)) is int for k in ("prompt_tokens", "completion_tokens")
            ):
                self.stop.set()
                raise RuntimeError("Model identity or usage mismatch")
        choice = data["choices"][0]
        if choice["finish_reason"] not in ("stop", "tool_calls"):
            raise RuntimeError("Truncated model reply")
        return choice["message"], record

    def ask(self, messages, label, max_tokens, timeout):
        message, rec = self.request(
            messages, label, json_mode=True, max_tokens=max_tokens, timeout=timeout
        )
        reply = Reply.model_validate_json(message["content"])
        usage = rec["usage"]
        return Completion(
            reply,
            usage["prompt_tokens"],
            usage["completion_tokens"],
            "provider",
            rec["returned_model"],
        )
