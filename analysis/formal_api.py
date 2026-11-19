"""Concurrent metered API adapter; reservations are atomic across all workers."""

import importlib.util
import json
import os
import threading
import time
from pathlib import Path
from urllib import request

from event_budget_api import (
    INPUT_PRICE,
    MODEL,
    OUTPUT_LIMIT,
    OUTPUT_PRICE,
    PRICE_CHECKED,
    PRICE_SOURCE,
    REQUEST_LIMIT,
    NoRedirect,
    SpendSession,
    charge_bound,
    digest,
)

from selective_revocation.models import Completion, Reply, ResponseError


def ledger_root(repository, requested=None):
    if requested is not None:
        return Path(requested).resolve()
    legacy = Path(repository).parent / "revocation_api_pilot"
    return legacy if legacy.exists() else Path(repository) / "results" / "api-ledger"


class FormalSpendSession(SpendSession):
    def __init__(
        self, pilot_root, output, *, new_cap=4.80, cumulative_cap=5.0, initialize_ledger=False
    ):
        if not 0 < new_cap <= 5 or not 0 < cumulative_cap <= 5:
            raise ValueError("Authorized cumulative limit is USD 5")
        self.root, self.output = Path(pilot_root), Path(output)
        self.root.mkdir(parents=True, exist_ok=True)
        self.new_cap, self.cumulative_cap = new_cap, cumulative_cap
        self.lock = self.root / "budget.lock"
        self.key = None
        self.mutex = threading.RLock()
        self.stop = threading.Event()
        os.close(os.open(self.lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        try:
            self.path = self.root / "budget-ledger.json"
            if self.path.exists():
                self.ledger = json.loads(self.path.read_text(encoding="utf-8"))
            elif initialize_ledger:
                self.ledger = {"calls": []}
            else:
                raise ValueError(
                    "No spending ledger. Use --init-ledger only for a new account/run history."
                )
            self.start_index = len(self.ledger["calls"])
            self.initial_upper = sum(charge_bound(c) for c in self.ledger["calls"])
            self.returned_models = set()
            self.key = os.environ.get("DEEPSEEK_API_KEY")
            if not self.key and (self.root / "client.py").is_file():
                spec = importlib.util.spec_from_file_location(
                    "secret_loader", self.root / "client.py"
                )
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                self.key = module.load_key()
            if not self.key:
                raise ValueError(
                    "Set DEEPSEEK_API_KEY or configure the existing local encrypted loader."
                )
            self.output.mkdir(parents=True, exist_ok=True)
            if not self.path.exists():
                self.save()
            self.log(
                "budget_reconciliation",
                {
                    "prior_calls": self.start_index,
                    "prior_upper_usd": self.initial_upper,
                    "new_cap_usd": new_cap,
                    "cumulative_cap_usd": cumulative_cap,
                    "price_source": PRICE_SOURCE,
                    "price_checked": PRICE_CHECKED,
                    "unknown_outcomes_keep_full_reservation": True,
                },
            )
        except BaseException:
            self.close()
            raise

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
        reserve = (len(raw) + 4096) * INPUT_PRICE + body["max_tokens"] * OUTPUT_PRICE
        with self.mutex:
            calls = self.ledger["calls"]
            if self.stop.is_set():
                raise RuntimeError("Global API stop is active")
            if (
                len(calls) - self.start_index >= 5000
                or sum(charge_bound(c) for c in calls) + reserve > self.cumulative_cap
                or sum(charge_bound(c) for c in calls[self.start_index :]) + reserve > self.new_cap
            ):
                self.stop.set()
                raise RuntimeError("Global request or spending cap reached; no request sent")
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
        started = time.perf_counter()
        req = request.Request(
            "https://api.deepseek.com/chat/completions",
            data=raw,
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + self.key},
        )
        try:
            with request.build_opener(NoRedirect).open(req, timeout=timeout) as response:
                result = json.loads(response.read())
            with self.mutex:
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
                if len(self.returned_models) != 1 or record["returned_model"] != MODEL:
                    self.stop.set()
                    raise RuntimeError("Provider returned an unexpected model; global stop")
        except (OSError, TimeoutError, ValueError) as exc:
            with self.mutex:
                record.update(
                    status="transport_error",
                    http_status=getattr(exc, "code", None),
                    error_type=type(exc).__name__,
                    latency_s=time.perf_counter() - started,
                )
                self.save()
                self.log("error", record)
                if record["http_status"] in (401, 402, 403) or (
                    type(exc).__name__ == "URLError" and record["http_status"] is None
                ):
                    self.stop.set()
            raise RuntimeError(
                f"API failure {record['error_type']}, HTTP {record['http_status']}; no retry"
            ) from None
        usage = record["usage"]
        if not all(
            type(usage.get(k)) is int and usage[k] >= 0
            for k in ("prompt_tokens", "completion_tokens")
        ):
            self.stop.set()
            raise RuntimeError("Missing provider usage; global stop")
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
                "Invalid provider reply",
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

    def summary(self):
        with self.mutex:
            return super().summary()
