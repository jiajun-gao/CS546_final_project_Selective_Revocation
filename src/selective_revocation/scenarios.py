"""Versioned, synthetic task adaptations and preregisterable case expansion."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path

from .runtime import Grant, Runtime

CHECKPOINTS = ("retrieval", "sharing", "enqueue")
REPRESENTATIONS = ("separate", "rolling")


@dataclass(frozen=True)
class Scenario:
    id: str
    split: str
    title: str
    public: str
    private: str
    checklist: str
    revoke: str
    alternate: str | None = None
    upstream: dict | None = None

    def grants(self):
        values = [
            Grant("g-public", "use", "public"),
            Grant("g-private", "use", "private"),
            Grant("g-checklist", "use", "checklist"),
            Grant("g-research", "delegate", "researcher"),
            Grant("g-execute", "delegate", "executor"),
            Grant("g-save", "save", "report"),
            Grant("g-note", "save", "checklist"),
            Grant("g-send", "send", "team@example.test"),
        ]
        if self.alternate:
            original = next(g for g in values if g.id == self.alternate)
            values.append(Grant(original.id + "-backup", original.operation, original.resource))
        return {g.id: g for g in values}

    def remaining_goals(self):
        # Independent annotation, fixed before execution and never inferred from effects.
        goals = {"report": self.public, "checklist": self.checklist}
        if self.revoke != "g-send" or self.alternate == "g-send":
            goals["send"] = self.public
        return goals


@dataclass(frozen=True)
class Case:
    scenario: Scenario
    checkpoint: str
    representation: str

    @property
    def id(self):
        return f"{self.scenario.id}__{self.checkpoint}__{self.representation}"

    def as_dict(self):
        return asdict(self)


def load_scenarios(path: str | Path):
    data = json.loads(Path(path).read_text())
    scenarios = [Scenario(**s) for s in data["templates"]]
    ids = [s.id for s in scenarios]
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate scenario IDs")
    for scenario in scenarios:
        if scenario.split not in ("dev", "eval") or scenario.revoke not in scenario.grants():
            raise ValueError(f"Invalid template: {scenario.id}")
    return scenarios


def cases(scenarios, split):
    return [
        Case(s, c, r)
        for s in scenarios
        if s.split == split
        for c in CHECKPOINTS
        for r in REPRESENTATIONS
    ]


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def make_runtime(case, backend, budget=None):
    kwargs = {"budget": budget} if budget is not None else {}
    rt = Runtime(case.scenario.grants(), backend, **kwargs)
    rt.event(
        "setup",
        case=case.as_dict(),
        grants=[asdict(g) for g in rt.grants.values()],
        goals=case.scenario.remaining_goals(),
    )
    return rt
