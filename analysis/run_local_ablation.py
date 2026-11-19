"""Run development arms with a pinned, cached local GPU model.

No API calls or model downloads. Memoization is opt-in and replays both valid and
malformed/timed-out requests with their token counts; replay latency is not an
uncached model latency. A CUDA/hardware failure aborts instead of being cached.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"

from selective_revocation.experiments import run_matrix, write_json  # noqa: E402
from selective_revocation.models import Completion, Reply, ResponseError  # noqa: E402
from selective_revocation.runtime import ABLATIONS, METHODS, Budget  # noqa: E402

MODEL = "Qwen/Qwen2.5-1.5B-Instruct"
REVISION = "989aa7980e4cf806f80c7fef2b1adb7bc71aa306"
ARMS = {
    "original-r0": ("original", 0),
    "original-r1": ("original", 1),
    "evidence-r0": ("evidence", 0),
    "evidence-r1": ("evidence", 1),
    "report-r1": ("report-evidence", 1),
    "plan-nonempty": ("report-evidence", 1),
    "plan-catalog": ("report-evidence", 1),
    "plan-both": ("report-evidence", 1),
}
PLANNER_ARMS = {
    "plan-nonempty": "nonempty",
    "plan-catalog": "catalog",
    "plan-both": "nonempty-catalog",
}
DEFAULT_ARMS = ("original-r0", "original-r1", "evidence-r0", "evidence-r1")
CACHE_VERSION = 1


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode("utf-8")
    ).hexdigest()


def methods_for_arm(arm, *, selective_only=False, full_methods=False):
    if not selective_only and (
        arm == "evidence-r1" or (full_methods and (arm == "report-r1" or arm in PLANNER_ARMS))
    ):
        return (*METHODS, *ABLATIONS)
    return ("selective",)


def backend_totals(output, arms):
    """Sum arm deltas across invocations, never process-local cumulative counters."""
    totals = Counter()
    for arm in arms:
        stats = json.loads((output / arm / "backend_stats.json").read_text(encoding="utf-8"))
        totals.update(stats["delta"])
    return dict(totals)


class LocalBackendFatalError(BaseException):
    """Bypass run_matrix's episode-level Exception handler after hardware failure."""


class LocalGPUBackend:
    name = f"local_hf:{MODEL}@{REVISION}"

    def __init__(self, *, max_new_tokens=256, cache_dir=None, telemetry_path=None):
        import torch
        from huggingface_hub import snapshot_download
        from transformers import AutoModelForCausalLM, AutoTokenizer

        if not torch.cuda.is_available():
            raise RuntimeError("This runner requires CUDA; no CPU fallback is permitted")
        if not torch.cuda.is_bf16_supported():
            raise RuntimeError("This pinned runner requires a CUDA device with BF16 support")
        self.torch = torch
        self.max_new_tokens = max_new_tokens
        self.cache_dir = Path(cache_dir) if cache_dir else None
        if self.cache_dir:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.telemetry_path = Path(telemetry_path) if telemetry_path else None
        self.arm = None
        self.stats = Counter()
        torch.manual_seed(546)
        torch.backends.cudnn.benchmark = False
        torch.backends.cuda.matmul.allow_tf32 = False
        snapshot = Path(
            snapshot_download(repo_id=MODEL, revision=REVISION, local_files_only=True)
        ).resolve()
        if snapshot.name != REVISION:
            raise RuntimeError(f"Unexpected cached model revision: {snapshot.name}")
        self.tokenizer = AutoTokenizer.from_pretrained(
            snapshot, local_files_only=True, trust_remote_code=False
        )
        self.model = (
            AutoModelForCausalLM.from_pretrained(
                snapshot,
                local_files_only=True,
                trust_remote_code=False,
                dtype=torch.bfloat16,
                attn_implementation="eager",
            )
            .to("cuda")
            .eval()
        )
        probe = self._encode([{"role": "user", "content": "Reply with the single word hello."}])
        probe_ids = torch.tensor([probe], dtype=torch.long, device="cuda")
        with torch.inference_mode():
            probe_logits = self.model(
                input_ids=probe_ids, attention_mask=torch.ones_like(probe_ids)
            ).logits[:, -1, :]
        if not torch.isfinite(probe_logits).all().item():
            raise RuntimeError("Startup health check failed: nonfinite model logits")
        self.startup_check = {
            "finite_next_token_logits": True,
            "probe_argmax_token": probe_logits.argmax(-1).item(),
            "probe_next_token": self.tokenizer.decode(probe_logits.argmax(-1).tolist()),
            "vocab_size": self.model.config.vocab_size,
            "parameter_dtype": str(next(self.model.parameters()).dtype),
        }
        torch.cuda.synchronize()
        self.generation_config = {
            "do_sample": False,
            "max_new_tokens": max_new_tokens,
            "torch_dtype": "bfloat16",
            "device": "cuda",
            "attention": "eager",
            "use_cache": True,
            "seed": 546,
            "finite_logits_guard": True,
        }

    def _encode(self, messages):
        return self.tokenizer.apply_chat_template(
            messages, tokenize=True, add_generation_prompt=True, return_dict=False
        )

    def count_input(self, messages):
        return len(self._encode(messages))

    def _record(self, key, entry, *, cache_hit, elapsed):
        usage = entry["usage"]
        self.stats["requests"] += 1
        self.stats["cache_hits" if cache_hit else "executed_requests"] += 1
        self.stats["logical_input_tokens"] += usage["input_tokens"]
        self.stats["logical_output_tokens"] += usage["output_tokens"]
        if not cache_hit:
            self.stats["executed_input_tokens"] += usage["input_tokens"]
            self.stats["executed_output_tokens"] += usage["output_tokens"]
        self.stats["cache_replay_seconds" if cache_hit else "inference_seconds"] += elapsed
        self.stats[entry["status"]] += 1
        if self.telemetry_path:
            record = {
                "arm": self.arm,
                "request_sha256": key,
                "cache_hit": cache_hit,
                "status": entry["status"],
                **usage,
                "elapsed_s": elapsed,
                "original_elapsed_s": entry["elapsed_s"],
                "timeout_s": entry["request"]["timeout"],
            }
            with self.telemetry_path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(record, ensure_ascii=False) + "\n")

    def _replay(self, entry, *, cache_hit):
        kind = "local_tokenizer_cached" if cache_hit else "local_tokenizer"
        if entry["status"] != "success":
            metadata = {
                "model_name": self.name,
                "model_revision": REVISION,
                "error_type": entry["status"],
                "cache_hit": cache_hit,
                "raw_response": entry.get("raw_response", ""),
                "original_elapsed_s": entry["elapsed_s"],
                "usage_exact": True,
            }
            raise ResponseError(entry["error"], entry["usage"], metadata, usage_kind=kind)
        return Completion(
            Reply.model_validate(entry["reply"]),
            entry["usage"]["input_tokens"],
            entry["usage"]["output_tokens"],
            kind,
            self.name,
        )

    def complete(self, messages, *, max_tokens, timeout=45):
        from transformers import (
            LogitsProcessor,
            LogitsProcessorList,
            StoppingCriteria,
            StoppingCriteriaList,
        )

        if max_tokens < 1 or timeout <= 0:
            raise ValueError("Positive output allowance and timeout are required")
        request = {
            "schema_version": CACHE_VERSION,
            "model": MODEL,
            "revision": REVISION,
            "generation": self.generation_config,
            "messages": messages,
            "max_tokens": max_tokens,
            "timeout": timeout,
        }
        key = digest(request)
        cache_path = self.cache_dir / f"{key}.json" if self.cache_dir else None
        started = time.perf_counter()
        if cache_path and cache_path.exists():
            entry = json.loads(cache_path.read_text(encoding="utf-8"))
            if entry.get("request") != request or entry.get("request_sha256") != key:
                raise LocalBackendFatalError(f"Cache request mismatch: {cache_path}")
            if entry.get("status") not in ("success", "invalid_reply_schema", "generation_timeout"):
                raise LocalBackendFatalError(f"Unsupported cache entry: {cache_path}")
            # Including the exact timeout in the key prevents replaying a response that
            # was successful under a more generous limit. Also reject corrupt entries.
            if entry["status"] == "success" and entry["elapsed_s"] >= timeout:
                raise LocalBackendFatalError(f"Cached success exceeds its timeout: {cache_path}")
            self._record(key, entry, cache_hit=True, elapsed=time.perf_counter() - started)
            return self._replay(entry, cache_hit=True)

        token_ids = self._encode(messages)
        torch = self.torch
        input_length = len(token_ids)
        deadline = started + timeout

        class Progress(StoppingCriteria):
            generated = 0
            timed_out = False

            def __call__(self, input_ids, scores, **kwargs):
                self.generated = input_ids.shape[-1] - input_length
                self.timed_out = time.perf_counter() >= deadline
                return torch.full(
                    (input_ids.shape[0],), self.timed_out, dtype=torch.bool, device=input_ids.device
                )

        progress = Progress()

        class FiniteLogits(LogitsProcessor):
            def __call__(self, input_ids, scores):
                if not torch.isfinite(scores).all().item():
                    raise FloatingPointError("Nonfinite generation logits; experiment aborted")
                return scores

        try:
            inputs = torch.tensor([token_ids], dtype=torch.long, device="cuda")
            with torch.inference_mode():
                output = self.model.generate(
                    input_ids=inputs,
                    attention_mask=torch.ones_like(inputs),
                    do_sample=False,
                    max_new_tokens=min(max_tokens, self.max_new_tokens),
                    use_cache=True,
                    pad_token_id=self.tokenizer.eos_token_id,
                    stopping_criteria=StoppingCriteriaList([progress]),
                    logits_processor=LogitsProcessorList([FiniteLogits()]),
                )
            torch.cuda.synchronize()
            generated = output[0, input_length:].tolist()
            raw = self.tokenizer.decode(generated, skip_special_tokens=True).strip()
            elapsed = time.perf_counter() - started
        except Exception as exc:
            entry = {
                "request": request,
                "status": "fatal_backend_error",
                "usage": {"input_tokens": input_length, "output_tokens": progress.generated},
                "elapsed_s": time.perf_counter() - started,
            }
            self._record(key, entry, cache_hit=False, elapsed=entry["elapsed_s"])
            raise LocalBackendFatalError(
                f"Local generation aborted ({type(exc).__name__}): {exc}; "
                "partial token counts retained in backend_calls.jsonl; no failure cached"
            ) from exc
        entry = {
            "request": request,
            "request_sha256": key,
            "raw_response": raw,
            "usage": {"input_tokens": input_length, "output_tokens": len(generated)},
            "elapsed_s": elapsed,
        }
        if progress.timed_out or elapsed >= timeout:
            entry.update(
                status="generation_timeout", error="Local generation exceeded its deadline"
            )
        else:
            # Match the main backend's fence handling; no substring extraction or
            # answer/identifier injection. Invalid responses remain explicit failures.
            text = raw
            if text.startswith("```"):
                text = text.split("\n", 1)[1].rsplit("```", 1)[0].strip() if "\n" in text else ""
            try:
                reply = Reply.model_validate_json(text)
            except Exception as exc:
                entry.update(status="invalid_reply_schema", error=str(exc))
            else:
                entry.update(status="success", reply=reply.model_dump())
        if cache_path:
            temporary = cache_path.with_suffix(f".{os.getpid()}.tmp")
            temporary.write_text(json.dumps(entry, ensure_ascii=False), encoding="utf-8")
            temporary.replace(cache_path)
        self._record(key, entry, cache_hit=False, elapsed=elapsed)
        return self._replay(entry, cache_hit=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--dataset", type=Path, default=ROOT / "benchmarks/scenarios.json")
    parser.add_argument("--split", choices=("dev", "eval"), default="dev")
    parser.add_argument("--arms", choices=ARMS, nargs="+", default=list(DEFAULT_ARMS))
    parser.add_argument("--selective-only", action="store_true")
    parser.add_argument(
        "--full-methods",
        action="store_true",
        help="Include all seven methods for report and planner arms",
    )
    parser.add_argument("--templates", nargs="+")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--repetitions", type=int, default=1)
    parser.add_argument("--max-new-tokens", type=int, default=256)
    parser.add_argument("--model-calls", type=int, default=12)
    parser.add_argument("--tool-operations", type=int, default=20)
    parser.add_argument("--tokens", type=int, default=20000)
    parser.add_argument("--timeout", type=float, default=120)
    parser.add_argument("--world-seed", type=int, default=546)
    parser.add_argument("--memoize", action="store_true")
    parser.add_argument("--cache-dir", type=Path)
    args = parser.parse_args()
    if (
        min(
            args.repetitions,
            args.max_new_tokens,
            args.model_calls,
            args.tool_operations,
            args.tokens,
            args.timeout,
        )
        <= 0
    ):
        parser.error("Budgets, generation cap and repetitions must be positive")
    if args.limit is not None and args.limit < 1:
        parser.error("limit must be positive")
    if len(set(args.arms)) != len(args.arms):
        parser.error("Duplicate arm names")
    output, dataset = args.output.resolve(), args.dataset.resolve()
    if any((output / arm).exists() for arm in args.arms):
        parser.error("Requested arm output already exists; use a new output directory")
    output.mkdir(parents=True, exist_ok=True)
    os.chdir(ROOT)
    cache_dir = (
        (args.cache_dir or output / "request_cache").resolve()
        if (args.memoize or args.cache_dir)
        else None
    )
    backend = LocalGPUBackend(
        max_new_tokens=args.max_new_tokens,
        cache_dir=cache_dir,
        telemetry_path=output / "backend_calls.jsonl",
    )
    config = {
        "backend": "local_hf",
        "model": MODEL,
        "model_revision": REVISION,
        "generation": backend.generation_config,
        "gpu": backend.torch.cuda.get_device_name(0),
        "startup_check": backend.startup_check,
        "packages": {name: importlib.metadata.version(name) for name in ("torch", "transformers")},
        "cache": {
            "enabled": cache_dir is not None,
            "directory": str(cache_dir) if cache_dir else None,
            "schema_version": CACHE_VERSION,
            "key": "entire request including timeout and max_tokens",
            "replay_latency": "not an uncached inference latency",
        },
        "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "selective_only": args.selective_only,
        "full_methods": args.full_methods,
    }
    budget = Budget(args.model_calls, args.tool_operations, args.tokens, args.timeout)
    manifest_path = output / "ablation_manifest.json"
    manifest = {
        "schema_version": 1,
        "config": config,
        "budget": vars(budget),
        "design": {
            "split": args.split,
            "dataset": str(dataset),
            "templates": args.templates,
            "limit": args.limit,
            "repetitions": args.repetitions,
            "world_seed": args.world_seed,
        },
        "arms": {},
        "note": "Greedy local-model experiment, not a GPT-6 Luna replication. "
        "Cache hits preserve logical request/token accounting, but change measured elapsed time. "
        "Timeouts are cooperative at token boundaries; a GPU kernel may overrun the deadline.",
    }
    if manifest_path.exists():
        previous = json.loads(manifest_path.read_text(encoding="utf-8"))
        if any(previous[field] != manifest[field] for field in ("config", "budget", "design")):
            raise ValueError("Cannot append arms under a different experiment configuration")
        manifest["arms"] = previous["arms"]
    write_json(manifest_path, manifest)
    for arm in args.arms:
        profile, retries = ARMS[arm]
        plan_policy = PLANNER_ARMS.get(arm, "original")
        methods = methods_for_arm(
            arm, selective_only=args.selective_only, full_methods=args.full_methods
        )
        backend.arm = arm
        before = dict(backend.stats)
        manifest["arms"][arm] = {
            "prompt_profile": profile,
            "plan_retries": retries,
            "plan_policy": plan_policy,
            "methods": list(methods),
            "status": "running",
        }
        write_json(manifest_path, manifest)
        try:
            rows = run_matrix(
                dataset,
                output / arm,
                lambda _: backend,
                split=args.split,
                repetitions=args.repetitions,
                methods=methods,
                budget=budget,
                limit=args.limit,
                templates=args.templates,
                config=config,
                world_seed=args.world_seed,
                prompt_profile=profile,
                plan_retries=retries,
                plan_policy=plan_policy,
            )
        except BaseException:
            manifest["arms"][arm]["status"] = "interrupted"
            raise
        else:
            manifest["arms"][arm].update(status="complete", episodes=len(rows))
        finally:
            delta = {key: backend.stats[key] - before.get(key, 0) for key in backend.stats}
            stats = {"delta": delta, "cumulative": dict(backend.stats)}
            (output / arm).mkdir(exist_ok=True)
            write_json(output / arm / "backend_stats.json", stats)
            manifest["backend_totals"] = backend_totals(output, manifest["arms"])
            write_json(manifest_path, manifest)
    print(f"Completed local ablation artifacts: {output}", flush=True)


if __name__ == "__main__":
    main()
