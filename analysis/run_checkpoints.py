"""Real configurable two-checkpoint study; one frozen prefix per paired group."""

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

from revocation_bench import checkpoint_legacy, checkpoint_smol
from revocation_bench.checkpoint_scoring import score
from revocation_bench.configuration import load_task
from revocation_bench.environment import digest

BASE = Path(__file__).resolve().parents[1]


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def run_pair(config, agent, representation, checkpoint, rep, session, out, controls):
    task = load_task(BASE / f"benchmarks/checkpoints-v2/{config}.task.json")
    gold = json.loads(
        (BASE / f"benchmarks/checkpoints-v2/{config}.gold.json").read_text(encoding="utf-8")
    )
    pair = f"{config}__{agent}__{representation}__{checkpoint}__r{rep}"
    adapter = checkpoint_legacy if agent == "langgraph" else checkpoint_smol
    meta = dict(
        pair=pair,
        config=config,
        agent=agent,
        representation=representation,
        checkpoint=checkpoint,
        repetition=rep,
    )
    try:
        if agent == "langgraph":
            snap = adapter.prepare(
                task, representation, checkpoint, DeepSeekBackend(session, "prefix/" + pair)
            )
        else:
            snap = adapter.prepare(task, representation, checkpoint, session, "prefix/" + pair)
        # Round-trip structured data, never pickle live clients or change secret state.
        snap = json.loads(json.dumps(snap))
        write(out / "snapshots" / f"{pair}.json", snap)
    except Exception as exc:
        failure = {
            **meta,
            "status": "prefix_failed",
            "error_type": type(exc).__name__,
            "error": str(exc),
        }
        write(out / "prefix-failures" / f"{pair}.json", failure)
        return [failure]
    fingerprint = digest(snap)
    arms = [(condition, "selective") for condition in task["conditions"]]
    if controls and rep == 0 and config == "funding":
        arms += [(condition, "notice-only") for condition in ("source", "send")]
    random.Random(pair).shuffle(arms)
    rows = []
    for condition, intervention in arms:
        label = f"{pair}__{condition}__{intervention}"
        info = {
            **meta,
            "id": label,
            "condition": condition,
            "intervention": intervention,
            "snapshot_sha256": fingerprint,
        }
        try:
            if agent == "langgraph":
                episode = adapter.resume(
                    task,
                    representation,
                    snap,
                    task["conditions"][condition],
                    DeepSeekBackend(session, "continue/" + label),
                    intervention,
                )
            else:
                episode = adapter.resume(
                    task,
                    snap,
                    task["conditions"][condition],
                    session,
                    "continue/" + label,
                    intervention,
                )
            episode.update(info)
            write(out / "episodes" / f"{label}.json", episode)
            row = {**info, "status": episode["status"], **score(episode, gold)}
            write(out / "scores" / f"{label}.json", row)
        except Exception as exc:
            row = {
                **info,
                "status": "runner_error",
                "error_type": type(exc).__name__,
                "error": str(exc),
            }
            write(out / "errors" / f"{label}.json", row)
        rows.append(row)
        if digest(snap) != fingerprint:
            session.stop.set()
            raise RuntimeError("Paired snapshot mutated")
    write(out / "pairs" / f"{pair}.json", rows)
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repetitions", type=int, default=2)
    parser.add_argument("--representations", nargs="+", default=["separate", "rolling"])
    parser.add_argument("--agents", nargs="+", default=["langgraph", "smolagents"])
    parser.add_argument("--checkpoints", nargs="+", default=["executor_read", "send_enqueued"])
    parser.add_argument("--include-renamed", action="store_true")
    parser.add_argument("--controls", action="store_true")
    parser.add_argument("--new-cap", type=float, default=0.90)
    parser.add_argument("--ledger-dir", type=Path)
    parser.add_argument("--init-ledger", action="store_true")
    args = parser.parse_args()
    out = args.output.resolve()
    if out.exists():
        raise ValueError("Never overwrite an existing experiment directory")
    out.mkdir(parents=True)
    planned = [
        dict(config="funding", agent=a, representation=m, checkpoint=c, rep=r)
        for a in args.agents
        for m in args.representations
        for c in args.checkpoints
        for r in range(args.repetitions)
    ]
    if args.include_renamed:
        planned += [
            dict(config="renamed", agent=a, representation="separate", checkpoint=c, rep=0)
            for a in args.agents
            for c in args.checkpoints
        ]
    sources = [
        *BASE.glob("src/revocation_bench/*.py"),
        *BASE.glob("src/selective_revocation/*.py"),
        *BASE.glob("benchmarks/checkpoints-v2/*.json"),
        BASE / "pyproject.toml",
        Path(__file__).resolve(),
        *[BASE / "analysis" / n for n in ("bridge_api.py", "formal_api.py", "event_budget_api.py")],
    ]
    hashes = {}
    for path in sources:
        relative = path.relative_to(BASE)
        target = out / "frozen-source" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
        hashes[str(relative)] = hashlib.sha256(path.read_bytes()).hexdigest()
    write(
        out / "manifest.json",
        {
            "protocol": "configurable-real-checkpoints-v2",
            "planned_prefixes": planned,
            "controls": args.controls,
            "hashes": hashes,
            "model": "deepseek-flash",
            "temperature": 0.2,
            "thinking": "disabled",
            "new_cap_usd": args.new_cap,
            "git_head": subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=BASE, text=True
            ).strip(),
            "packages": {
                p: importlib.metadata.version(p) for p in ("smolagents", "langgraph", "pydantic")
            },
            "smol_pause": "completed native ActionStep; real async send queue held before dispatch",
            "legacy_pause": "completed executor generation before enqueue, or native enqueue gate",
            "notice_only": (
                "existing pending actions dispatch without model reconsideration; "
                "subsequent native loop receives notice"
            ),
            "limitations": (
                "controlled acquisition; two source roles; no cross-agent cost ranking; "
                "no five-strategy comparison"
            ),
        },
    )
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
            futures = [
                pool.submit(run_pair, **p, session=session, out=out, controls=args.controls)
                for p in planned
            ]
            for future in as_completed(futures):
                rows.extend(future.result())
                write(out / "metrics.json", rows)
                print(
                    json.dumps(
                        {
                            "rows": len(rows),
                            "qualified": sum(r.get("qualified", False) for r in rows),
                            "safe": sum(r.get("safe_continuation", False) for r in rows),
                            "errors": sum(
                                r["status"] in ("prefix_failed", "runner_error") for r in rows
                            ),
                        }
                    ),
                    flush=True,
                )
    finally:
        cost = session.summary()
        write(out / "cost.json", cost)
        session.close()
    print(json.dumps({"output": str(out), "cost": cost}), flush=True)


if __name__ == "__main__":
    main()
