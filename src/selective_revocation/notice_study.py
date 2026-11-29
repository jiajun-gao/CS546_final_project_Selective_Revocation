"""Replay the original qualified snapshots with two notice wordings."""

import argparse
import json
import random
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
from datetime import datetime, timezone
from itertools import product
from pathlib import Path
from zipfile import ZipFile

from . import continuation
from .continuation_fixture import FixtureBackend
from .continuation_run import (
    CHECKPOINTS,
    MEMORIES,
    TASK_DIR,
    checkpoint_matches,
    file_sha256,
    write,
)
from .continuation_score import qualify, score
from .models import LangChainBackend
from .scenarios import fingerprint

# Compare retention and restart on previously qualified snapshots, varying only the withdrawal
# notice.
ORDER_SEED = 5462611
COHORT_HASH = "c13226d7585f9533c53ced7dbb3c9cd3ccfec5a308e2d6642100a5403f46fb3f"
ARMS = tuple(product(("standard", "clarified"), ("selective", "full-restart")))


def load_snapshots(archive):
    cases, counts = {}, Counter()
    with ZipFile(archive) as z:
        for path in sorted(p for p in z.namelist() if p.endswith("/rows.jsonl")):
            base, _, _ = path.rpartition("/")
            slug = base.rsplit("/", 1)[-1]
            rows = [json.loads(line) for line in z.read(path).splitlines()]
            if not any(r["qualified"] for r in rows):
                continue
            task_name, memory, checkpoint, _ = slug.split("__")
            prefix = "__".join((task_name, memory, checkpoint))
            task, gold = (
                json.loads(z.read(f"{base}/tasks/{task_name}.{k}.json")) for k in ("task", "gold")
            )
            manifest = json.loads(z.read(base + "/manifest.json"))
            hashes = {"task_sha256": fingerprint(task), "gold_sha256": fingerprint(gold)}
            before = json.loads(z.read(f"{base}/snapshots/{prefix}.json"))
            # Recheck eligibility and match archived fingerprints against the manifest,
            # qualification record, and branches.
            digest = fingerprint(before)
            check = qualify(task, before, checkpoint, gold)
            recorded = json.loads(z.read(f"{base}/snapshots/{prefix}.qualification.json"))
            if (
                slug in cases
                or manifest["tasks"] != {task_name: hashes}
                or check != recorded
                or not check["qualified"]
                or before["memory"] != memory
                or len(rows) != 20
                or any(
                    not r["qualified"] or r["snapshot_sha256"] != digest or r["prefix"] != prefix
                    for r in rows
                )
            ):
                raise ValueError(f"Inconsistent archived checkpoint: {slug}")
            counts[(task_name, memory, checkpoint)] += 1
            cases[slug] = task, gold, before, digest
    # The fixed sample has three original snapshots per task, memory representation, and checkpoint
    # (2 x 2 x 2 cells).
    ids = sorted((name, data[3]) for name, data in cases.items())
    expected = dict.fromkeys(product(("funding", "procurement"), MEMORIES, CHECKPOINTS), 3)
    if counts != expected or fingerprint(ids) != COHORT_HASH:
        raise ValueError("Expected the original three qualified snapshots in each of eight cells")
    return cases


def coordinator_choice(events):
    # Replies omit the role.
    # Match each to its call context to distinguish coordinator and executor source choices.
    coordinator_turns = {
        event["context"]
        for event in events
        if event["kind"] == "generation_input" and event["role"] == "coordinator"
    }
    return next(
        (
            event["reply"]["source_ids"]
            for event in events
            if event["kind"] == "generation_result" and event["context"] in coordinator_turns
        ),
        None,
    )


def run(archive, output, backend_for, *, workers=1, model_name="fixture"):
    archive, output = Path(archive), Path(output)
    if workers < 1:
        raise ValueError(f"Cannot run with {workers} workers; choose at least one")
    cases = load_snapshots(archive)
    # Shuffle the snapshots and four branches with a fixed seed, then record the assignment before
    # running.
    rng = random.Random(ORDER_SEED)
    names = sorted(cases)
    rng.shuffle(names)
    orders = {s: rng.sample(ARMS, len(ARMS)) for s in names}
    src = Path(__file__).parent
    plan = {
        "planned_utc": datetime.now(timezone.utc).isoformat(),
        "order_seed": ORDER_SEED,
        "model_name": model_name,
        "workers": workers,
        "condition": "backup",
        "planned_rows": len(cases) * len(ARMS),
        "archive_sha256": file_sha256(archive),
        "source_hashes": {p.name: file_sha256(p) for p in sorted(src.glob("*.py"))},
        "scope_interpretation": continuation.SCOPE_INTERPRETATION,
        "primary_outcomes": ["strict_success", "coordinator_selected_private on full-restart"],
        "arms": [
            {"slice": s, "variant": v, "method": m, "snapshot_sha256": cases[s][3]}
            for s in names
            for v, m in orders[s]
        ],
    }
    output.mkdir(parents=True, exist_ok=False)
    (output / "episodes").mkdir()
    write(output / "plan.json", plan)

    def execute(slug):
        task, gold, snapshot, digest = cases[slug]
        before = snapshot["runtime"]["events"]
        results = []
        for variant, method in orders[slug]:
            row = dict(
                slice=slug,
                variant=variant,
                method=method,
                condition="backup",
                snapshot_sha256=digest,
                episode=None,
                strict_success=False,
                observable_success=False,
                coordinator_selected_private=None,
                source_ids=None,
            )
            # All four branches keep the backup grant.
            # The clarified notice adds one sentence about the scope still in force.
            try:
                ep = continuation.resume(
                    deepcopy(task),
                    deepcopy(snapshot),
                    "backup",
                    method,
                    backend_for(slug, variant, method),
                    clarify_scopes=variant == "clarified",
                )
                if not checkpoint_matches(before, ep):
                    raise ValueError("Continuation changed pre-withdrawal events")
                rel = f"episodes/{slug}__{variant}__{method}.json"
                write(output / rel, ep)
                row["episode"] = rel
                row.update(score(task, gold, ep, "backup"), status=ep["status"])
                # Restart replans.
                # Record whether it selects the still-authorized private source to help interpret
                # its score.
                if method == "full-restart":
                    chosen = coordinator_choice(ep["events"][len(before) :])
                    row.update(
                        source_ids=chosen, coordinator_selected_private="private" in (chosen or [])
                    )
            except Exception as exc:
                row.update(status="adapter_error", error=f"{type(exc).__name__}: {exc}")
            results.append(row)
        return results

    with (
        (output / "rows.jsonl").open("x", encoding="utf-8") as stream,
        ThreadPoolExecutor(workers) as pool,
    ):
        # Run different snapshots in parallel.
        # Within a snapshot, run the four branches in their assigned order.
        jobs = [pool.submit(execute, name) for name in names]
        for job in as_completed(jobs):
            for row in job.result():
                stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
            stream.flush()
    return plan


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=TASK_DIR / "matrix-evidence.zip")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--model", help="Live provider:model. Defaults to the offline fixture.")
    args = parser.parse_args()

    def backend_for(slug, variant, method):
        return LangChainBackend(args.model) if args.model else FixtureBackend()

    run(
        args.archive,
        args.output,
        backend_for,
        workers=args.workers,
        model_name=args.model or "fixture",
    )
