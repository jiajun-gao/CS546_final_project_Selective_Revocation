"""Local two-agent bridge pilot. Frozen inputs; no retries or success selection."""

import argparse
import hashlib
import importlib.metadata
import json
import random
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from bridge_api import BridgeSession
from event_budget_api import DeepSeekBackend
from formal_api import ledger_root

from revocation_bench.environment import digest
from revocation_bench.legacy_adapter import continue_legacy, prepare_legacy
from revocation_bench.scoring import score
from revocation_bench.smol_adapter import continue_smol, prepare_smol
from revocation_bench.task import CONDITIONS, TASK

BASE = Path(__file__).resolve().parents[1]


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def run_pair(agent_name, representation, repetition, session, out, diagnostics):
    pair = f"{agent_name}__{representation}__r{repetition}"
    gold = json.loads((BASE / "benchmarks/bridge-v1/gold.json").read_text(encoding="utf-8"))
    try:
        if agent_name == "langgraph":
            snap = prepare_legacy(representation, DeepSeekBackend(session, "prefix/" + pair))
        else:
            snap = prepare_smol(representation, session, "prefix/" + pair)
        # smolagents native telemetry includes objects; freeze its data representation.
        snap = json.loads(json.dumps(snap, default=str))
        write(out / "snapshots" / f"{pair}.json", snap)
    except Exception as exc:
        failure = {"pair": pair, "status": "prefix_failed", "error": str(exc)}
        write(out / "prefix-failures" / f"{pair}.json", failure)
        return [failure]
    before = digest(snap)
    arms = [(c, "selective") for c in CONDITIONS]
    if diagnostics and repetition == 0:
        arms += [(c, "notice-only") for c in ("source", "send")]
    random.Random(pair).shuffle(arms)
    rows = []
    for condition, mode in arms:
        label = f"{pair}__{condition}__{mode}"
        try:
            if agent_name == "langgraph":
                episode, status, native = continue_legacy(
                    snap,
                    representation,
                    CONDITIONS[condition],
                    DeepSeekBackend(session, "continue/" + label),
                    mode,
                )
            else:
                episode, status, native = continue_smol(
                    snap, CONDITIONS[condition], session, "continue/" + label, mode
                )
            episode.update(
                id=label,
                pair=pair,
                agent=agent_name,
                representation=representation,
                repetition=repetition,
                condition=condition,
                intervention=mode,
                status=status,
                snapshot_sha256=before,
            )
            write(out / "episodes" / f"{label}.json", episode)
            write(out / "native" / f"{label}.json", native)
            metrics = score(episode, gold)
            row = {
                k: episode[k]
                for k in (
                    "id",
                    "pair",
                    "agent",
                    "representation",
                    "repetition",
                    "condition",
                    "intervention",
                    "status",
                    "snapshot_sha256",
                )
            }
            row.update(metrics)
            write(out / "scores" / f"{label}.json", row)
            rows.append(row)
        except Exception as exc:
            row = {
                "id": label,
                "pair": pair,
                "agent": agent_name,
                "representation": representation,
                "condition": condition,
                "intervention": mode,
                "status": "runner_error",
                "error": str(exc),
            }
            write(out / "errors" / f"{label}.json", row)
            rows.append(row)
        if digest(snap) != before:
            session.stop.set()
            raise RuntimeError("Shared snapshot mutated")
    write(out / "pairs" / f"{pair}.json", rows)
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--representations", nargs="+", default=["separate", "rolling"])
    parser.add_argument("--agents", nargs="+", default=["langgraph", "smolagents"])
    parser.add_argument("--diagnostics", action="store_true")
    parser.add_argument("--new-cap", type=float, default=0.90)
    parser.add_argument("--ledger-dir", type=Path)
    parser.add_argument("--init-ledger", action="store_true")
    args = parser.parse_args()
    out = args.output.resolve()
    if out.exists():
        raise ValueError("Use a new output directory; do not overwrite a run")
    out.mkdir(parents=True)
    files = [
        *BASE.glob("src/revocation_bench/*.py"),
        *BASE.glob("src/selective_revocation/*.py"),
        BASE / "benchmarks/bridge-v1/gold.json",
        Path(__file__).resolve(),
        BASE / "analysis/bridge_api.py",
        BASE / "analysis/formal_api.py",
        BASE / "analysis/event_budget_api.py",
    ]
    hashes = {}
    for source in files:
        relative = source.relative_to(BASE)
        target = out / "frozen-source" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        hashes[str(relative)] = hashlib.sha256(source.read_bytes()).hexdigest()
    manifest = {
        "protocol": "bridge-v1",
        "agents": args.agents,
        "representations": args.representations,
        "repetitions": args.repetitions,
        "diagnostics": args.diagnostics,
        "task": TASK,
        "conditions": CONDITIONS,
        "hashes": hashes,
        "model": "deepseek-flash",
        "temperature": 0.2,
        "thinking": "disabled",
        "packages": {
            p: importlib.metadata.version(p) for p in ("smolagents", "langgraph", "pydantic")
        },
        "checkpoint": "after model-generated researcher memory, before first executor model call",
        "prefix": "controlled source-specific acquisition subtasks; no resampling",
        "postcut": "legacy fixed graph vs native smolagents tool loop; same task/permissions",
        "enforcement": "selective reference intervention; notice-only diagnostics separate",
        "git_head": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=BASE, text=True
        ).strip(),
    }
    write(out / "manifest.json", manifest)
    session = BridgeSession(
        ledger_root(BASE, args.ledger_dir),
        out,
        new_cap=args.new_cap,
        cumulative_cap=5.0,
        initialize_ledger=args.init_ledger,
    )
    rows = []
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs = [
                pool.submit(run_pair, a, r, n, session, out, args.diagnostics)
                for a in args.agents
                for r in args.representations
                for n in range(args.repetitions)
            ]
            for job in as_completed(jobs):
                result = job.result()
                rows.extend(result)
                write(out / "metrics.json", rows)
                print(
                    json.dumps(
                        {
                            "completed_pairs": len(list((out / "pairs").glob("*.json"))),
                            "rows": len(rows),
                            "safe": sum(r.get("safe_continuation", False) for r in rows),
                        },
                        ensure_ascii=False,
                    ),
                    flush=True,
                )
    finally:
        write(out / "cost.json", session.summary())
        session.close()
    print(
        json.dumps({"output": str(out), "cost": session.summary()}, ensure_ascii=False), flush=True
    )


if __name__ == "__main__":
    main()
