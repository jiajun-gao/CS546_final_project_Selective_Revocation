from types import SimpleNamespace

import pytest
from unlearn import (
    GRANTS,
    WITHDRAWALS,
    Config,
    eligible,
    make_data,
    provenance_assign,
    random_assign,
    run_seed,
    sisa_fit,
)

from selective_revocation.runtime import Runtime

CFG = Config(epochs=3, shards=3, slices=3)


def small(seed=0):
    return make_data(seed, n_public=40, n_private=10, n_derived=10, n_test=20)


def split(train_set, condition):
    active = set(GRANTS) - set(WITHDRAWALS[condition])
    retain = [r for r in train_set if eligible(r["supports"], active)]
    return active, retain, {r["id"] for r in train_set} - {r["id"] for r in retain}


def test_eligibility_matches_the_runtime_rule():
    train_set, _ = small()
    for condition in WITHDRAWALS:
        active, _, _ = split(train_set, condition)
        for r in train_set:
            host = SimpleNamespace(
                nodes={"n": SimpleNamespace(supports=tuple(r["supports"]))}, active=active
            )
            assert Runtime.eligible(host, "n") == eligible(r["supports"], active)


def test_backup_keeps_everything_and_full_withdrawal_drops_derived_records():
    train_set, _ = small()
    assert split(train_set, "backup")[2] == set()
    _, _, forgotten = split(train_set, "source")
    assert forgotten == {r["id"] for r in train_set if r["kind"] != "public"}


@pytest.mark.parametrize("assignment", ["random", "provenance"])
def test_sisa_unlearning_is_exact(assignment):
    # Resuming from checkpoints must give the same parameters as training from scratch on the
    # retained records with the same shard and slice assignment.
    train_set, _ = small()
    assign = random_assign(0, CFG) if assignment == "random" else provenance_assign(CFG)
    _, checkpoints, _ = sisa_fit(train_set, 0, CFG, assign)
    _, retain, forgotten = split(train_set, "source")
    unlearned, _, cost = sisa_fit(train_set, 0, CFG, assign, frozenset(forgotten), checkpoints)
    scratch, _, scratch_cost = sisa_fit(retain, 0, CFG, assign)
    members = getattr(unlearned, "members", None) or [unlearned.params]
    expected = getattr(scratch, "members", None) or [scratch.params]
    assert members == expected
    assert cost <= scratch_cost


def test_one_seed_produces_every_method_and_condition():
    rows, setup = run_seed(0, CFG)
    assert {(r["condition"], r["method"]) for r in rows} >= {
        ("source", "retrain"),
        ("backup", "drop-all-private"),
    }
    assert len(rows) == 16
    assert setup["original_cost"] > 0


def test_report_builds_from_a_small_run(tmp_path):
    from report import report, wilson

    # Known Wilson interval: 8/20 gives about 21.9% to 61.3%.
    lo, hi = wilson(8, 20)
    assert (round(lo, 3), round(hi, 3)) == (0.219, 0.613)
    rows, setup = run_seed(0, CFG)
    data = {
        "rows": rows,
        "setups": [setup],
        "config": vars(CFG),
        "tuning": {"negative-gradient": "x", "finetune": "y", "dev_passes": {}},
    }
    text = report(data, "run.json", "0" * 64)
    assert (
        "## Condition `backup`" in text
        and "revoked knowledge kept" not in text.split("## Condition `backup`")[1]
    )
