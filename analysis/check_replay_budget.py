"""Offline reconciliation and conservative recovery-time bounds for cached local runs.

The bound is observed post-cut elapsed time plus original compute time for every
cached post-cut request. Observed time already includes uncached inference and all
runtime overhead, so retaining replay overhead makes this an upper bound for
replacing the recorded cache hits by their recorded original inference durations.
It is NOT a new uncached latency measurement or a guarantee under other GPU load.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections import Counter, defaultdict
from pathlib import Path


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode("utf-8")
    ).hexdigest()


def finite_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def case_id(case):
    value = "__".join((case["scenario"]["id"], case["checkpoint"], case["representation"]))
    require(not any(part in value for part in ("/", "\\", "..")), "Unsafe case identifier")
    return value


class RequestMatcher:
    def __init__(self, arm, calls, config):
        self.arm = arm
        self.calls = calls
        self.config = config
        self.cursor = 0
        self.cache = {}
        self.unmetered = []
        self.timeout_errors = 0
        self.deadline_violations = []
        self.counts = Counter()

    def match(self, events, label):
        inputs = [e for e in events if e["kind"] == "generation_input"]
        terminals = {
            e["context"]: e
            for e in events
            if e["kind"] in ("generation_result", "generation_error")
        }
        require(
            len(terminals)
            == sum(e["kind"] in ("generation_result", "generation_error") for e in events),
            f"Duplicate generation outcomes: {label}",
        )
        require(len({e["context"] for e in inputs}) == len(inputs), f"Duplicate contexts: {label}")
        require(set(terminals) <= {e["context"] for e in inputs}, f"Orphan results: {label}")
        matched = []
        for event in inputs:
            require(self.cursor < len(self.calls), f"Missing backend request: {label}")
            call = self.calls[self.cursor]
            self.cursor += 1
            for field in ("elapsed_s", "original_elapsed_s", "timeout_s"):
                require(
                    finite_number(call.get(field)) and call[field] >= 0,
                    f"Invalid backend duration {field}: {label}",
                )
            require(call["timeout_s"] > 0, f"Invalid request timeout: {label}")
            require(isinstance(call.get("cache_hit"), bool), f"Missing replay flag: {label}")
            require(
                call.get("status") in ("success", "invalid_reply_schema", "generation_timeout"),
                f"Incomplete/fatal backend request: {label}",
            )
            for field in ("input_tokens", "output_tokens"):
                require(
                    type(call.get(field)) is int and call[field] >= 0,
                    f"Invalid usage field {field}: {label}",
                )
            self._match_cache(call, event, label)
            terminal = terminals.get(event["context"])
            if terminal is None:
                self.unmetered.append({"trace": label, "context": event["context"]})
            else:
                expected = (
                    "generation_result" if call["status"] == "success" else "generation_error"
                )
                require(
                    terminal["kind"] == expected, f"Backend outcome differs from trace: {label}"
                )
                usage = terminal if expected == "generation_result" else terminal["usage"]
                require(
                    all(usage[k] == call[k] for k in ("input_tokens", "output_tokens")),
                    f"Backend token counts differ from trace: {label}",
                )
                expected_kind = "local_tokenizer_cached" if call["cache_hit"] else "local_tokenizer"
                require(
                    terminal.get("usage_kind") == expected_kind,
                    f"Cache accounting differs from trace: {label}",
                )
                if expected == "generation_error":
                    require(
                        terminal.get("metadata", {}).get("error_type") == call["status"],
                        f"Error classification differs from trace: {label}",
                    )
            if call["status"] == "generation_timeout":
                self.timeout_errors += 1
            elif call["original_elapsed_s"] >= call["timeout_s"]:
                self.deadline_violations.append(
                    {
                        "trace": label,
                        "request_sha256": call["request_sha256"],
                        "status": call["status"],
                        "duration_s": call["original_elapsed_s"],
                        "timeout_s": call["timeout_s"],
                    }
                )
            self.counts[call["status"]] += 1
            matched.append(call)
        return matched

    def _match_cache(self, call, event, label):
        config = self.config.get("cache", {})
        if not config.get("enabled"):
            require(not call["cache_hit"], f"Unexpected cache hit in uncached arm: {label}")
            return
        key = call["request_sha256"]
        require(len(key) == 64 and all(c in "0123456789abcdef" for c in key), "Unsafe request hash")
        if key not in self.cache:
            self.cache[key] = read_json(Path(config["directory"]) / f"{key}.json")
        entry = self.cache[key]
        request = entry["request"]
        require(entry["request_sha256"] == key == digest(request), f"Cache hash mismatch: {label}")
        require(
            request["messages"] == event["messages"], f"Request order/content mismatch: {label}"
        )
        require(request["model"] == self.config["model"], f"Cached model mismatch: {label}")
        require(
            request["revision"] == self.config["model_revision"],
            f"Cached revision mismatch: {label}",
        )
        require(
            request["generation"] == self.config["generation"], f"Cached decoding mismatch: {label}"
        )
        require(request["timeout"] == call["timeout_s"], f"Cached timeout mismatch: {label}")
        require(entry["status"] == call["status"], f"Cached status mismatch: {label}")
        require(
            all(entry["usage"][k] == call[k] for k in ("input_tokens", "output_tokens")),
            f"Cached usage mismatch: {label}",
        )
        require(
            math.isclose(entry["elapsed_s"], call["original_elapsed_s"], abs_tol=1e-8),
            f"Cached original compute time mismatch: {label}",
        )


def verify_arm(directory, arm, calls, arm_record):
    require(arm_record.get("status") == "complete", f"Arm is not complete: {arm}")
    manifest = read_json(directory / "manifest.json")
    matcher = RequestMatcher(arm, calls, manifest["config"])
    budget = manifest["budget"]
    require(finite_number(budget.get("seconds")) and budget["seconds"] > 0, "Invalid time budget")
    metrics = [
        json.loads(line)
        for line in (directory / "metrics.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    metrics_by_id = {(r["case_id"], r["repetition"], r["method"]): r for r in metrics}
    expected_episodes = len(manifest["cases"]) * manifest["repetitions"] * len(manifest["methods"])
    require(
        len(metrics) == len(metrics_by_id) == expected_episodes, f"Incomplete metric matrix: {arm}"
    )
    require(arm_record.get("episodes") == expected_episodes, f"Episode count mismatch: {arm}")
    prefix_requests = prefix_hits = failed_prefixes = post_requests = post_hits = 0
    bounds = []
    for case in manifest["cases"]:
        identifier = case_id(case)
        for repetition in range(manifest["repetitions"]):
            pair = f"{identifier}__r{repetition}"
            good_path = directory / "snapshots" / f"{pair}.json"
            bad_path = directory / "snapshots" / f"{pair}.error.json"
            require(good_path.exists() != bad_path.exists(), f"Ambiguous/missing prefix: {pair}")
            failed_prefix = bad_path.exists()
            if failed_prefix:
                failed_prefixes += 1
                prefix = read_json(bad_path)["events"]
            else:
                prefix = read_json(good_path)["runtime"]["events"]
            prefix_calls = matcher.match(prefix, pair + ":prefix")
            prefix_requests += len(prefix_calls)
            prefix_hits += sum(c["cache_hit"] for c in prefix_calls)
            for method in manifest["methods"]:
                label = f"{pair}__{method}"
                episode = read_json(directory / "episodes" / f"{label}.json")
                row = metrics_by_id[(identifier, repetition, method)]
                require(episode["metrics"] == row, f"Episode/metric row mismatch: {label}")
                if failed_prefix:
                    require(
                        row["status"] == "prefix_failed", f"Failed prefix status mismatch: {label}"
                    )
                    continue
                events = episode["events"]
                require(events[: len(prefix)] == prefix, f"Shared prefix changed: {label}")
                revocations = [e for e in events if e["kind"] == "revoke"]
                require(bool(revocations), f"Episode lacks withdrawal: {label}")
                cut = revocations[0]
                post = [e for e in events if e["seq"] > cut["seq"]]
                require(post and post[-1]["kind"] == "episode_end", f"Incomplete episode: {label}")
                matched = matcher.match(post, label + ":post")
                post_requests += len(matched)
                post_hits += sum(c["cache_hit"] for c in matched)
                require(
                    row["post_model_calls"] == len(matched), f"Post-call count mismatch: {label}"
                )
                require(
                    len(matched) <= budget["model_calls"], f"Model-call budget exceeded: {label}"
                )
                tokens = sum(c["input_tokens"] + c["output_tokens"] for c in matched)
                require(tokens == row["post_tokens"], f"Post-token count mismatch: {label}")
                require(tokens <= budget["tokens"], f"Token budget exceeded: {label}")
                tool_calls = sum(e["kind"] == "tool_attempt" for e in post)
                require(
                    tool_calls == row["post_tool_operations"], f"Tool-call count mismatch: {label}"
                )
                require(tool_calls <= budget["tool_operations"], f"Tool budget exceeded: {label}")
                actual = post[-1]["elapsed"] - cut["elapsed"]
                require(finite_number(actual) and actual >= 0, f"Nonmonotonic duration: {label}")
                replay_compute = sum(c["original_elapsed_s"] for c in matched if c["cache_hit"])
                bounds.append(
                    {
                        "episode": label,
                        "status": row["status"],
                        "post_calls": len(matched),
                        "cache_hits": sum(c["cache_hit"] for c in matched),
                        "actual_post_cut_s": actual,
                        "replayed_original_compute_s": replay_compute,
                        "logical_post_cut_upper_bound_s": actual + replay_compute,
                    }
                )
    require(matcher.cursor == len(calls), f"Unmatched backend telemetry requests: {arm}")
    unbounded = [b for b in bounds if b["logical_post_cut_upper_bound_s"] > budget["seconds"]]
    worst = max(bounds, key=lambda b: b["logical_post_cut_upper_bound_s"], default=None)
    return {
        "planned_episodes": expected_episodes,
        "reached_episodes": len(bounds),
        "failed_prefix_pairs": failed_prefixes,
        "total_requests": len(calls),
        "prefix_requests": prefix_requests,
        "post_requests": post_requests,
        "prefix_cache_hits": prefix_hits,
        "post_cache_hits": post_hits,
        "request_outcomes": dict(matcher.counts),
        "request_timeout_errors": matcher.timeout_errors,
        "unmetered_requests": matcher.unmetered,
        "request_deadline_inconsistencies": matcher.deadline_violations,
        "time_budget_s": budget["seconds"],
        "max_original_request_s": max((c["original_elapsed_s"] for c in calls), default=0),
        "max_actual_post_cut_s": max((b["actual_post_cut_s"] for b in bounds), default=None),
        "worst_logical_bound": worst,
        "bounds_not_below_budget": unbounded,
        "all_observed_recoveries_bounded": not unbounded if bounds else None,
        "request_trace_reconciliation": "passed",
        "valid": not matcher.unmetered and not matcher.deadline_violations and not unbounded,
    }


def verify(directory):
    directory = Path(directory).resolve()
    study = read_json(directory / "ablation_manifest.json")
    calls = defaultdict(list)
    for line in (directory / "backend_calls.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            call = json.loads(line)
            calls[call["arm"]].append(call)
    require(set(calls) <= set(study["arms"]), "Telemetry contains unknown arms")
    arms = {
        arm: verify_arm(directory / arm, arm, calls[arm], record)
        for arm, record in study["arms"].items()
    }
    require(bool(arms), "No completed experiment arms")
    return {
        "directory": directory.name,
        "status": "verified_for_observed_recovery"
        if all(a["valid"] for a in arms.values())
        else "not_verified",
        "formula": "actual post-cut elapsed + "
        "sum(original inference elapsed for cached post-cut requests)",
        "scope": "Conservative bound when replacing cache hits by their recorded original compute "
        "durations; includes overhead and double-counts small replay time. Not an uncached latency "
        "measurement or a prediction under different GPU load. Arms with zero reached episodes "
        "supply no recovery-time evidence.",
        "accounting": "Backend telemetry is partitioned by arm and reconciled in manifest order; "
        "each shared prefix is consumed once. Top-level backend_totals are ignored because "
        "appending arms starts another process and resets that cumulative counter.",
        "arms": arms,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directories", nargs="+", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    reports = []
    for directory in args.directories:
        try:
            reports.append(verify(directory))
        except (ValueError, KeyError, TypeError, OSError) as exc:
            reports.append(
                {
                    "directory": directory.name,
                    "status": "not_verified",
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
    result = {"schema_version": 1, "reports": reports}
    text = json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    print(text, end="")
    if any(report["status"] == "not_verified" for report in reports):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
