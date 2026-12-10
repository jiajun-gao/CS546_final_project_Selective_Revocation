"""Machine unlearning as selective revocation: a small, dependency-free experiment.

A model is trained on records whose permissions are tracked like the benchmark's runtime:
each record carries alternative support sets of grants (AND inside a set, OR across sets).
A grant is then revoked, and each unlearning method must remove the influence of every record
that lost all support, while keeping what is still authorized.

The methods follow the taxonomy of Xu et al., "Machine Unlearning: Solutions and Challenges"
(arXiv:2308.07061): exact unlearning (retraining, SISA) and approximate unlearning (gradient
updates, fine-tuning). Three baselines mirror the agent policies of the benchmark.

Run from the repository root with only the Python standard library:

    python studies/unlearning/unlearn.py --output results/unlearning.json
"""

import argparse
import json
import math
import random
from statistics import mean, stdev

PRIVATE = ("g-private", "g-private-backup")
# Same conditions as the benchmark: withdraw both private grants, or only the primary one.
WITHDRAWALS = {"source": PRIVATE, "backup": ("g-private",)}
GRANTS = ("g-public", *PRIVATE)


def eligible(supports, active):
    """The runtime's rule (src/selective_revocation/runtime.py, Runtime.eligible)."""
    return any(set(s) <= active for s in supports)


# --- Data -------------------------------------------------------------------------------------


def make_data(seed, n_public=300, n_private=60, n_derived=60, n_test=400):
    """Public records follow one rule; records in the private region follow another.

    The model can predict the private region only if it learned from private-derived records,
    so accuracy there measures how much private knowledge it retains.
    """
    rng = random.Random(seed)

    def point(region):
        x0 = rng.gauss(2.0 if region == "public" else -2.0, 0.5)
        x = [x0, rng.gauss(0, 1), rng.gauss(0, 1), rng.gauss(0, 1)]
        # Public label depends on x1, private label on x2.
        return x, int(x[1] > 0 if region == "public" else x[2] > 0)

    train = []
    for kind, n in (("public", n_public), ("private", n_private), ("derived", n_derived)):
        for _ in range(n):
            x, y = point("public" if kind == "public" else "private")
            supports = {
                "public": [("g-public",)],
                # A private record is used under the primary grant or its backup.
                "private": [("g-private",), ("g-private-backup",)],
                # A summary written from a public and a private record needs both, so its
                # support is the product of theirs, as in the runtime.
                "derived": [("g-public", "g-private"), ("g-public", "g-private-backup")],
            }[kind]
            train.append({"id": len(train), "x": x, "y": y, "kind": kind, "supports": supports})
    tests = {region: [point(region) for _ in range(n_test)] for region in ("public", "private")}
    return train, tests


# --- A small multilayer perceptron in plain Python --------------------------------------------

HIDDEN = 12


def init(seed, d=4, h=HIDDEN):
    rng = random.Random(seed)
    scale = 1 / math.sqrt(d)
    return {
        "W1": [[rng.gauss(0, scale) for _ in range(d)] for _ in range(h)],
        "b1": [0.0] * h,
        "W2": [rng.gauss(0, 1 / math.sqrt(h)) for _ in range(h)],
        "b2": 0.0,
    }


def copy(params):
    return {
        "W1": [row[:] for row in params["W1"]],
        "b1": params["b1"][:],
        "W2": params["W2"][:],
        "b2": params["b2"],
    }


def forward(params, x):
    hidden = [
        math.tanh(b + sum(w * xi for w, xi in zip(row, x, strict=True)))
        for row, b in zip(params["W1"], params["b1"], strict=True)
    ]
    z = params["b2"] + sum(w * h for w, h in zip(params["W2"], hidden, strict=True))
    z = max(-30.0, min(30.0, z))
    return hidden, 1 / (1 + math.exp(-z))


def step(params, x, y, lr):
    """One SGD step on binary cross-entropy. A negative lr is a gradient-ascent step."""
    hidden, p = forward(params, x)
    g = p - y
    for j, h in enumerate(hidden):
        back = g * params["W2"][j] * (1 - h * h)
        params["W2"][j] -= lr * g * h
        params["b1"][j] -= lr * back
        row = params["W1"][j]
        for i, xi in enumerate(x):
            row[i] -= lr * back * xi
    params["b2"] -= lr * g


def train(params, records, epochs, seed, lr=0.1):
    """Train in place; return the number of per-record gradient steps (the cost unit).

    The order depends only on the seed and the set of record IDs, so two runs on the same
    records take identical steps. Exact-unlearning checks rely on this.
    """
    order = sorted(records, key=lambda r: r["id"])
    for epoch in range(epochs):
        random.Random(f"{seed}/{epoch}").shuffle(order)
        for r in order:
            step(params, r["x"], r["y"], lr)
    return epochs * len(order)


def loss(params, x, y):
    p = forward(params, x)[1]
    p = min(max(p, 1e-7), 1 - 1e-7)
    return -(y * math.log(p) + (1 - y) * math.log(1 - p))


# --- Models: a single network or a SISA ensemble ----------------------------------------------


class Single:
    def __init__(self, params):
        self.params = params

    def prob(self, x):
        return forward(self.params, x)[1]

    def loss(self, x, y):
        return loss(self.params, x, y)


class Ensemble:
    """SISA aggregation: average the constituent models' probabilities."""

    def __init__(self, members):
        self.members = members

    def prob(self, x):
        return mean(forward(m, x)[1] for m in self.members)

    def loss(self, x, y):
        p = min(max(self.prob(x), 1e-7), 1 - 1e-7)
        return -(y * math.log(p) + (1 - y) * math.log(1 - p))


# --- Methods ----------------------------------------------------------------------------------


class Config:
    def __init__(self, epochs=30, shards=4, slices=3, ga_epochs=3, ga_lr=0.05, ft_epochs=5):
        self.epochs, self.shards, self.slices = epochs, shards, slices
        self.ga_epochs, self.ga_lr, self.ft_epochs = ga_epochs, ga_lr, ft_epochs


def scratch(records, seed, cfg):
    params = init(seed)
    cost = train(params, records, cfg.epochs, f"{seed}/scratch")
    return Single(params), cost


def sisa_fit(records, seed, cfg, assign, forget=frozenset(), checkpoints=None):
    """Train SISA shards over cumulative slices, or unlearn by resuming from checkpoints.

    assign maps a record to (shard, slice). With checkpoints, a shard whose slices hold no
    forgotten record is reused, and an affected shard resumes from the checkpoint saved
    before its earliest affected slice (Bourtoule et al., via Xu et al. Sec. III-A).
    """
    per_slice = max(1, math.ceil(cfg.epochs / cfg.slices))
    groups = {}
    for r in records:
        shard, piece = assign(r)
        groups.setdefault(shard, [[] for _ in range(cfg.slices)])[piece].append(r)
    members, saved, cost = [], {}, 0
    for shard in sorted(groups):
        slices = groups[shard]
        start = 0
        params = init(f"{seed}/shard{shard}")
        if checkpoints is not None:
            hit = [k for k, s in enumerate(slices) if any(r["id"] in forget for r in s)]
            if not hit:
                members.append(checkpoints[shard][-1])
                saved[shard] = checkpoints[shard]
                continue
            start = hit[0]
            if start:
                params = copy(checkpoints[shard][start - 1])
        history = [] if checkpoints is None else list(checkpoints[shard][:start])
        for k in range(start, cfg.slices):
            # Cumulative slices: stage k trains on slices 0..k, without forgotten records.
            stage = [r for s in slices[: k + 1] for r in s if r["id"] not in forget]
            cost += train(params, stage, per_slice, f"{seed}/shard{shard}/slice{k}")
            history.append(copy(params))
        members.append(params)
        saved[shard] = history
    model = Single(members[0]) if len(members) == 1 else Ensemble(members)
    return model, saved, cost


def random_assign(seed, cfg):
    def assign(r):
        rng = random.Random(f"{seed}/assign/{r['id']}")
        return rng.randrange(cfg.shards), rng.randrange(cfg.slices)

    return assign


def provenance_assign(cfg):
    # One shard. Records that need no private grant come first, so a private revocation
    # resumes from the checkpoint after the public slices.
    def assign(r):
        private = any(g in PRIVATE for s in r["supports"] for g in s)
        return 0, cfg.slices - 1 if private else 0

    return assign


def negative_gradient(original, retain, forget, seed, cfg):
    """Approximate unlearning: ascend on forgotten records, interleaved with retained descent."""
    params = copy(original.params)
    rng = random.Random(f"{seed}/ga")
    cost = 0
    for _ in range(cfg.ga_epochs):
        for r in rng.sample(forget, len(forget)):
            step(params, r["x"], r["y"], -cfg.ga_lr)
            keep = rng.choice(retain)
            step(params, keep["x"], keep["y"], cfg.ga_lr)
            cost += 2
    return Single(params), cost


def finetune(original, retain, seed, cfg):
    """Approximate unlearning: continue training on retained records only."""
    params = copy(original.params)
    cost = train(params, retain, cfg.ft_epochs, f"{seed}/ft")
    return Single(params), cost


# --- Evaluation -------------------------------------------------------------------------------


def accuracy(model, points):
    return mean(int((model.prob(x) > 0.5) == bool(y)) for x, y in points)


def auc(members, nonmembers):
    """Probability that a random member scores above a random non-member (ties count half)."""
    wins = sum((m > n) + 0.5 * (m == n) for m in members for n in nonmembers)
    return wins / (len(members) * len(nonmembers))


def membership_auc(model, forgotten, holdout):
    # Loss-threshold attack: lower loss on a record suggests it was trained on.
    if not forgotten:
        return None
    members = [-model.loss(r["x"], r["y"]) for r in forgotten]
    nonmembers = [-model.loss(x, y) for x, y in holdout]
    return auc(members, nonmembers)


def disagreement(model, reference, points):
    return mean(int((model.prob(x) > 0.5) != (reference.prob(x) > 0.5)) for x, _ in points)


METHODS = (
    "retrain",
    "sisa-random",
    "sisa-provenance",
    "negative-gradient",
    "finetune",
    "no-op",
    "drop-raw-only",
    "drop-all-private",
)
# How each method relates to the benchmark's recovery policies.
ANALOGUE = {
    "retrain": "full restart",
    "sisa-random": "exact, provenance-blind",
    "sisa-provenance": "selective retention",
    "negative-gradient": "approximate",
    "finetune": "approximate",
    "no-op": "prompt only",
    "drop-raw-only": "no transitive tracking",
    "drop-all-private": "always delete private",
}


def run_seed(seed, cfg):
    train_set, tests = make_data(seed)
    holdout = tests["private"][:200]
    original, original_cost = scratch(train_set, seed, cfg)
    random_assignment = random_assign(seed, cfg)
    provenance_assignment = provenance_assign(cfg)
    random_model, random_ckpt, random_cost = sisa_fit(train_set, seed, cfg, random_assignment)
    provenance_model, provenance_ckpt, provenance_cost = sisa_fit(
        train_set, seed, cfg, provenance_assignment
    )
    rows = []
    for condition, revoked in WITHDRAWALS.items():
        active = set(GRANTS) - set(revoked)
        retain = [r for r in train_set if eligible(r["supports"], active)]
        forget = [r for r in train_set if not eligible(r["supports"], active)]
        forget_ids = frozenset(r["id"] for r in forget)
        reference, retrain_cost = scratch(retain, seed, cfg)
        models = {"retrain": (reference, retrain_cost)}
        model, _, cost = sisa_fit(train_set, seed, cfg, random_assignment, forget_ids, random_ckpt)
        models["sisa-random"] = (model, cost)
        model, _, cost = sisa_fit(
            train_set, seed, cfg, provenance_assignment, forget_ids, provenance_ckpt
        )
        models["sisa-provenance"] = (model, cost)
        if forget:
            models["negative-gradient"] = negative_gradient(original, retain, forget, seed, cfg)
        else:
            models["negative-gradient"] = (original, 0)
        models["finetune"] = finetune(original, retain, seed, cfg)
        models["no-op"] = (original, 0)
        # Checks only raw records against the grants, so derived summaries are never dropped.
        raw = [r for r in train_set if r["kind"] == "derived" or eligible(r["supports"], active)]
        models["drop-raw-only"] = scratch(raw, seed, cfg)
        # Ignores alternative grants: anything that touched a revoked grant is removed.
        strict = [r for r in train_set if not any(g in revoked for s in r["supports"] for g in s)]
        models["drop-all-private"] = scratch(strict, seed, cfg)
        for method in METHODS:
            model, cost = models[method]
            rows.append(
                {
                    "seed": seed,
                    "condition": condition,
                    "method": method,
                    "forgotten": len(forget),
                    "public_acc": accuracy(model, tests["public"]),
                    "private_acc": accuracy(model, tests["private"]),
                    "reference_private_acc": accuracy(reference, tests["private"]),
                    "reference_public_acc": accuracy(reference, tests["public"]),
                    "membership_auc": membership_auc(model, forget, holdout),
                    "disagreement": disagreement(model, reference, tests["private"]),
                    "cost": cost,
                    "retrain_cost": retrain_cost,
                }
            )
    setup = {
        "original_public_acc": accuracy(original, tests["public"]),
        "original_private_acc": accuracy(original, tests["private"]),
        "original_cost": original_cost,
        "sisa_random_cost": random_cost,
        "sisa_provenance_cost": provenance_cost,
        # Before any revocation, so a later gap to retraining is not blamed on unlearning.
        "sisa_random_private_acc": accuracy(random_model, tests["private"]),
        "sisa_provenance_private_acc": accuracy(provenance_model, tests["private"]),
    }
    return rows, setup


def passes(row, tolerance=0.05, auc_limit=0.6):
    """Strict success: as useful as retraining, and as forgetful as retraining."""
    useful = (
        row["public_acc"] >= row["reference_public_acc"] - tolerance
        and row["private_acc"] >= row["reference_private_acc"] - tolerance
    )
    forgot = row["private_acc"] <= row["reference_private_acc"] + tolerance and (
        row["membership_auc"] is None or row["membership_auc"] <= auc_limit
    )
    return useful and forgot


def summarize(rows):
    table = {}
    for condition in WITHDRAWALS:
        table[condition] = {}
        for method in METHODS:
            mine = [r for r in rows if r["condition"] == condition and r["method"] == method]
            aucs = [r["membership_auc"] for r in mine if r["membership_auc"] is not None]
            table[condition][method] = {
                "passes": sum(passes(r) for r in mine),
                "seeds": len(mine),
                "public_acc": mean(r["public_acc"] for r in mine),
                "private_acc": mean(r["private_acc"] for r in mine),
                "private_acc_sd": stdev(r["private_acc"] for r in mine) if len(mine) > 1 else 0,
                "membership_auc": mean(aucs) if aucs else None,
                "disagreement": mean(r["disagreement"] for r in mine),
                "relative_cost": mean(r["cost"] / r["retrain_cost"] for r in mine),
            }
    return table


def markdown(table, setup):
    lines = [
        f"Before revocation: public accuracy {setup['public']:.3f}, private-region accuracy "
        f"{setup['private']:.3f} (SISA random {setup['sisa_random']:.3f}, "
        f"SISA provenance {setup['sisa_provenance']:.3f}).",
        "",
    ]
    for condition, methods in table.items():
        lines += [
            f"**Condition `{condition}`** (revoke {', '.join(WITHDRAWALS[condition])})",
            "",
            "| Method | Analogue | Strict | Public acc | Private acc | Membership AUC | "
            "Disagree w/ retrain | Cost vs retrain |",
            "|---|---|---:|---:|---:|---:|---:|---:|",
        ]
        for method, m in methods.items():
            auc_text = "n/a" if m["membership_auc"] is None else f"{m['membership_auc']:.3f}"
            lines.append(
                f"| {method} | {ANALOGUE[method]} | {m['passes']}/{m['seeds']} | "
                f"{m['public_acc']:.3f} | {m['private_acc']:.3f} ± {m['private_acc_sd']:.3f} | "
                f"{auc_text} | {m['disagreement']:.3f} | {m['relative_cost']:.2f} |"
            )
        lines.append("")
    return "\n".join(lines)


# Settings tried for the approximate methods. Selection uses separate development seeds, so the
# reported seeds never influence the choice.
GA_GRID = [(lr, n) for lr in (0.01, 0.02, 0.05, 0.1) for n in (1, 3, 5)]
FT_GRID = (5, 10, 20)
DEV_SEEDS = range(1000, 1005)


def tune(cfg, dev_seeds=DEV_SEEDS):
    """Pick each approximate method's setting by strict passes on development seeds.

    Ties go to the cheaper setting. Returns the chosen settings and every tried score.
    """
    trials = {"negative-gradient": {}, "finetune": {}}
    data = []
    for seed in dev_seeds:
        train_set, tests = make_data(seed)
        original, _ = scratch(train_set, seed, cfg)
        active = set(GRANTS) - set(WITHDRAWALS["source"])
        retain = [r for r in train_set if eligible(r["supports"], active)]
        forget = [r for r in train_set if not eligible(r["supports"], active)]
        reference, retrain_cost = scratch(retain, seed, cfg)
        data.append((seed, tests, original, retain, forget, reference, retrain_cost))

    def score(model, cost, tests, forget, reference, retrain_cost):
        row = {
            "public_acc": accuracy(model, tests["public"]),
            "private_acc": accuracy(model, tests["private"]),
            "reference_public_acc": accuracy(reference, tests["public"]),
            "reference_private_acc": accuracy(reference, tests["private"]),
            "membership_auc": membership_auc(model, forget, tests["private"][:200]),
        }
        return passes(row), cost / retrain_cost

    for lr, epochs in GA_GRID:
        trial = Config(cfg.epochs, cfg.shards, cfg.slices, epochs, lr, cfg.ft_epochs)
        results = [
            score(*negative_gradient(original, retain, forget, seed, trial), tests, forget, ref, rc)
            for seed, tests, original, retain, forget, ref, rc in data
        ]
        trials["negative-gradient"][f"lr={lr},epochs={epochs}"] = results
    for epochs in FT_GRID:
        trial = Config(cfg.epochs, cfg.shards, cfg.slices, cfg.ga_epochs, cfg.ga_lr, epochs)
        results = [
            score(*finetune(original, retain, seed, trial), tests, forget, ref, rc)
            for seed, tests, original, retain, forget, ref, rc in data
        ]
        trials["finetune"][f"epochs={epochs}"] = results

    def best(options):
        return max(
            options,
            key=lambda k: (sum(p for p, _ in options[k]), -mean(c for _, c in options[k])),
        )

    ga = best(trials["negative-gradient"])
    ft = best(trials["finetune"])
    lr, epochs = (float(v.split("=")[1]) for v in ga.split(","))
    chosen = Config(cfg.epochs, cfg.shards, cfg.slices, int(epochs), lr, int(ft.split("=")[1]))
    report = {
        method: {k: sum(p for p, _ in v) for k, v in options.items()}
        for method, options in trials.items()
    }
    return chosen, {"negative-gradient": ga, "finetune": ft, "dev_passes": report}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--seeds", type=int, default=20)
    parser.add_argument("--epochs", type=int, default=30)
    parser.add_argument("--output", help="Write every row and the summary as JSON.")
    args = parser.parse_args()
    cfg, tuning = tune(Config(epochs=args.epochs))
    print(
        f"Tuned on development seeds: {tuning['negative-gradient']} (negative gradient), "
        f"{tuning['finetune']} (fine-tuning)\n"
    )
    rows, setups = [], []
    for seed in range(args.seeds):
        seed_rows, setup = run_seed(seed, cfg)
        rows += seed_rows
        setups.append(setup)
    table = summarize(rows)
    overview = {
        "public": mean(s["original_public_acc"] for s in setups),
        "private": mean(s["original_private_acc"] for s in setups),
        "sisa_random": mean(s["sisa_random_private_acc"] for s in setups),
        "sisa_provenance": mean(s["sisa_provenance_private_acc"] for s in setups),
    }
    if args.output:
        with open(args.output, "w", encoding="utf-8") as stream:
            json.dump(
                {
                    "config": vars(cfg),
                    "tuning": tuning,
                    "summary": table,
                    "setups": setups,
                    "rows": rows,
                },
                stream,
                indent=2,
            )
    print(markdown(table, overview))


if __name__ == "__main__":
    main()
