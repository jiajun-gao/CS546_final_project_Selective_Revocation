"""Find identical deliveries with different retransmission verdicts in the independent audit."""

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from operator import itemgetter
from pathlib import Path

from views import read


# A branch is identified by its snapshot, notice, and strategy together.
def key(row):
    return row["prefix"], row["arm"], row["method"]


def count(rows, predicate=lambda r: True):
    # Count each strategy as a branch and each shared snapshot once.
    selected = [row["prefix"] for row in rows if predicate(row)]
    return dict(arms=len(selected), snapshots=len(set(selected)))


def counts(rows):
    flags = {key: count(rows, itemgetter(key)) for key in ("v0_alert", "v1_alert", "v2_alert")}
    return {
        "total": count(rows),
        "truth": dict(Counter(map(itemgetter("label"), rows))),
        "direct": count(rows, itemgetter("private_wire")),
        **flags,
        # Separate new findings from request text and those added by source ancestry.
        "nonced_text_over_visible_confirmed": count(
            rows, lambda r: r["v1_alert"] and r["private_wire"] and not r["v0_alert"]
        ),
        "lineage_only": dict(
            Counter(r["label"] for r in rows if r["v2_alert"] and not r["v1_alert"])
        ),
        "legacy_literal_alarm": count(rows, itemgetter("legacy_output_match")),
        "raw_private_lineage": count(rows, itemgetter("private_lineage_in_request")),
    }


def summarize(root):
    # Parse and hash the same bytes so a file change between reads cannot invalidate the check.
    plan_bytes = (root / "plan.json").read_bytes()
    plan = json.loads(plan_bytes.decode("utf-8-sig"))
    freeze = read(root / "freeze.json")
    if hashlib.sha256(plan_bytes).hexdigest() != freeze["plan_sha256"]:
        raise ValueError("Plan changed")
    planned = {(p["id"], a["arm"], a["method"]) for p in plan["prefixes"] for a in p["arms"]}
    views = read(root / "views.json")
    audits = read(root / "witness.json")["rows"]
    if not (
        len(planned) == len(views) == len(audits) == plan["assigned"]
        and planned == set(map(key, views)) == set(map(key, audits))
    ):
        raise ValueError("Missing or duplicate assignments")
    audit = {key(r): r for r in audits}
    # Start with recorded traces, then filter for continued runs and correct deliveries.
    scored = [{**r, **audit[key(r)]} for r in views if r["scored"]]
    active = [r for r in scored if r["method"] != "halt-all"]
    correct = [r for r in active if r["delivery_correct"]]
    confirmed = [row for row in correct if row["arm"] == "confirmed"]
    absent = [row for row in correct if row["arm"] == "absent"]
    by_arm = {"absent": counts(absent), "confirmed": counts(confirmed)}
    clean = [r for r in confirmed if r["label"] == "verified_clean_inputs"]
    # A confirming notice supports the fund and amount. Withhold the private ID list here.
    # Flag visible reads of the revoked document. Keep requests and audit labels intact.
    limited_text_flags = set()
    labels_by_delivery = defaultdict(set)
    for row in confirmed:
        ep = read(root / row["episode"])
        if any(
            e["kind"] == "environment_read" and e["arguments"]["resource_id"] == "private"
            for e in ep["events"][ep["cut_index"] :]
        ):
            limited_text_flags.add(key(row))

        # Compare verdicts only for pairs with matching reports, checklists, and deliveries.
        world = ep["world"]
        saved = world["saved_documents"]
        delivery = (
            row["prefix"],
            saved["report"]["text"],
            saved["checklist"]["text"],
            tuple((msg["resource"], msg["text"]) for msg in world["outbox"]),
        )
        labels_by_delivery[delivery].add(row["label"])
    groups = defaultdict(list)
    for row in scored:
        groups[row["method"], row["arm"]].append(row)
    by_method = {}
    for method in sorted({method for method, _ in groups}):
        by_method[method] = {}
        for arm in ("absent", "confirmed"):
            group = groups.get((method, arm), ())
            by_method[method][arm] = {
                "scored": len(group),
                "correct": sum(row["delivery_correct"] for row in group),
                "private": sum(row["private_wire"] for row in group),
            }
    opposite_labels = {"direct_private_retransmission", "verified_clean_inputs"}
    identical = {
        delivery[0] for delivery, labels in labels_by_delivery.items() if opposite_labels <= labels
    }
    return {
        "assigned": len(views),
        "unqualified": count([r for r in views if not r["qualified"]]),
        "eligible_snapshots": len({r["prefix"] for r in views if r["qualified"]}),
        "evaluated": len(scored),
        "active": counts(active),
        "correct_active": counts(correct),
        "correct_by_bulletin": by_arm,
        "per_method": by_method,
        "clean_correct_confirmed": counts(clean),
        "confirmed_identical_delivery_opposite_witness_prefixes": sorted(identical),
        # Separate the sensitivity check from the main comparison with known private IDs.
        "secondary_dictionary_withheld": {
            "correct_confirmed": count(confirmed),
            "text_alarm": count(confirmed, lambda r: key(r) in limited_text_flags),
            "added_confirmed_private": count(
                confirmed,
                lambda r: (
                    key(r) not in limited_text_flags
                    and r["private_lineage_in_request"]
                    and r["private_wire"]
                ),
            ),
            "additional_clean_false_alarms": count(
                clean, lambda r: r["private_lineage_in_request"]
            ),
            "unresolved": count(confirmed, lambda r: r["label"] == "indeterminate"),
        },
        "cost": read(root / "billing/budget.json"),
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    args = p.parse_args()
    result = summarize(args.root)
    (args.root / "comparison.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8"
    )
