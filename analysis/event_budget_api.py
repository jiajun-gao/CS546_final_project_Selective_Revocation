"""Live DeepSeek adapter with shared, reconciled cumulative spending accounting.

No credentials are copied into this checkout or written to logs. Successful old
calls are charged their recorded usage at the larger of their recorded estimate
and today's peak uncached rates. Unknown outcomes retain their full reservation.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import time
from pathlib import Path
from urllib import error, request

from selective_revocation.models import Completion, Reply, ResponseError

MODEL = "deepseek-flash"
INPUT_PRICE = 0.30 / 1_000_000
OUTPUT_PRICE = 1.20 / 1_000_000
PRICE_SOURCE = "https://api-docs.deepseek.com/quick_start/pricing/"
PRICE_CHECKED = "2026-11-19"
REQUEST_LIMIT = 24576
OUTPUT_LIMIT = 1024


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def charge_bound(call):
    usage = call.get("usage", {})
    if call.get("status") == "received" and all(
        type(usage.get(k)) is int and usage[k] >= 0 for k in ("prompt_tokens", "completion_tokens")
    ):
        if "flash" not in call.get("returned_model", "").lower():
            return float(call["reserved_usd"])
        return max(
            float(call.get("peak_uncached_estimate_usd", 0)),
            usage["prompt_tokens"] * INPUT_PRICE + usage["completion_tokens"] * OUTPUT_PRICE,
        )
    return float(call["reserved_usd"])


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise RuntimeError("API redirect refused")


class SpendSession:
    def __init__(self, pilot_root, output, *, new_cap=0.50, cumulative_cap=5.0):
        self.root, self.output = Path(pilot_root), Path(output)
        if not 0 < new_cap <= 0.50 or not 0 < cumulative_cap <= 5:
            raise ValueError("Spending exceeds authorized pilot bounds")
        self.new_cap, self.cumulative_cap = new_cap, cumulative_cap
        self.lock = self.root / "budget.lock"
        self.key = None
        os.close(os.open(self.lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        try:
            self.path = self.root / "budget-ledger.json"
            self.ledger = json.loads(self.path.read_text(encoding="utf-8"))
            self.start_index = len(self.ledger["calls"])
            self.initial_upper = sum(charge_bound(c) for c in self.ledger["calls"])
            self.initial_ledger_sha256 = hashlib.sha256(self.path.read_bytes()).hexdigest()
            self.returned_models = set()
            spec = importlib.util.spec_from_file_location(
                "existing_secret_loader", self.root / "client.py"
            )
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            self.key = module.load_key()
            self.output.mkdir(parents=True, exist_ok=True)
            self.log(
                "budget_reconciliation",
                {
                    "prior_calls": self.start_index,
                    "prior_upper_usd": self.initial_upper,
                    "prior_sum_reservations_usd": sum(
                        c["reserved_usd"] for c in self.ledger["calls"]
                    ),
                    "initial_ledger_sha256": self.initial_ledger_sha256,
                    "new_cap_usd": new_cap,
                    "cumulative_cap_usd": cumulative_cap,
                    "price_source": PRICE_SOURCE,
                    "price_checked": PRICE_CHECKED,
                },
            )
        except BaseException:
            self.close()
            raise

    def close(self):
        self.key = None
        self.lock.unlink(missing_ok=True)

    def log(self, kind, value):
        with (self.output / "api.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"kind": kind, **value}, ensure_ascii=False) + "\n")

    def save(self):
        calls = self.ledger["calls"]
        self.ledger["total_reserved_usd"] = round(sum(c["reserved_usd"] for c in calls), 8)
        self.ledger["reconciled_upper_usd"] = round(sum(charge_bound(c) for c in calls), 8)
        self.ledger["reconciliation_note"] = (
            "Known Flash usage charged at peak uncached rates or larger recorded estimate; "
            "unknown outcomes retain full reservation. Historical reservation records preserved."
        )
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.ledger, indent=2), encoding="utf-8")
        temporary.replace(self.path)

    def summary(self):
        calls = self.ledger["calls"][self.start_index :]
        return {
            "new_requests": len(calls),
            "received": sum(c["status"] == "received" for c in calls),
            "new_upper_usd": sum(charge_bound(c) for c in calls),
            "cumulative_upper_usd": sum(charge_bound(c) for c in self.ledger["calls"]),
            "input_tokens": sum(c.get("usage", {}).get("prompt_tokens", 0) for c in calls),
            "output_tokens": sum(c.get("usage", {}).get("completion_tokens", 0) for c in calls),
            "returned_models": sorted(self.returned_models),
            "estimate_not_invoice": True,
        }

    def ask(self, messages, label, max_tokens, timeout):
        body = {
            "model": MODEL,
            "messages": messages,
            "temperature": 0.2,
            "thinking": {"type": "disabled"},
            "response_format": {"type": "json_object"},
            "stream": False,
            "max_tokens": min(max_tokens, OUTPUT_LIMIT),
        }
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        if len(raw) > REQUEST_LIMIT:
            raise ValueError("Request exceeds byte cap; no request sent")
        # UTF-8 bytes plus a generous protocol allowance conservatively reserve input tokens.
        reserve = (len(raw) + 4096) * INPUT_PRICE + body["max_tokens"] * OUTPUT_PRICE
        all_calls = self.ledger["calls"]
        if len(all_calls) - self.start_index >= 180:
            raise RuntimeError("New-request limit reached")
        if sum(charge_bound(c) for c in all_calls) + reserve > self.cumulative_cap:
            raise RuntimeError("Cumulative budget limit reached")
        if sum(charge_bound(c) for c in all_calls[self.start_index :]) + reserve > self.new_cap:
            raise RuntimeError("New pilot budget limit reached")
        record = {
            "call_id": len(all_calls) + 1,
            "label": label,
            "status": "reserved",
            "reserved_usd": reserve,
            "request_bytes": len(raw),
            "started_unix": time.time(),
        }
        all_calls.append(record)
        self.save()
        self.log("request", {**record, "body": body, "messages_sha256": digest(messages)})
        started = time.perf_counter()
        req = request.Request(
            "https://api.deepseek.com/chat/completions",
            data=raw,
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + self.key},
        )
        try:
            with request.build_opener(NoRedirect).open(req, timeout=timeout) as response:
                result = json.loads(response.read())
            record.update(
                status="received",
                returned_model=result.get("model", ""),
                usage=result.get("usage", {}),
                latency_s=time.perf_counter() - started,
                response_id=result.get("id"),
            )
            record["peak_uncached_estimate_usd"] = charge_bound(record)
            self.returned_models.add(record["returned_model"])
            self.save()
            self.log("response", {**record, "body": result})
        except (error.URLError, TimeoutError, OSError) as exc:
            record.update(
                status="transport_error",
                http_status=getattr(exc, "code", None),
                error_type=type(exc).__name__,
                latency_s=time.perf_counter() - started,
            )
            self.save()
            self.log("error", record)
            raise RuntimeError(
                f"API transport error, HTTP {record['http_status']}; no retry"
            ) from None
        usage = record["usage"]
        if not all(type(usage.get(k)) is int for k in ("prompt_tokens", "completion_tokens")):
            raise RuntimeError("Missing provider token usage")
        if len(self.returned_models) != 1:
            raise RuntimeError("Provider changed model during experiment")
        accounting = {
            "input_tokens": usage["prompt_tokens"],
            "output_tokens": usage["completion_tokens"],
        }
        try:
            choice = result["choices"][0]
            if choice.get("finish_reason") != "stop":
                raise ValueError("Incomplete model response")
            reply = Reply.model_validate_json(choice["message"]["content"])
        except (ValueError, KeyError, IndexError) as exc:
            raise ResponseError(
                "Invalid provider reply schema",
                accounting,
                {"error_type": "invalid_reply_schema", "call_id": record["call_id"]},
            ) from exc
        return Completion(
            reply,
            accounting["input_tokens"],
            accounting["output_tokens"],
            "provider",
            record["returned_model"],
        )


class DeepSeekBackend:
    name = MODEL

    def __init__(self, session, label):
        self.session, self.label = session, label

    def count_input(self, messages):
        # Admission bound only. Actual measurements use returned provider tokens.
        return len(json.dumps(messages, ensure_ascii=False).encode("utf-8")) + 128

    def complete(self, messages, *, max_tokens, timeout=45):
        return self.session.ask(messages, self.label, max_tokens, timeout)
