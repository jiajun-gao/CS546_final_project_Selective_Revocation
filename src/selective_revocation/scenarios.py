"""Versioned, synthetic task adaptations and preregisterable case expansion."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from .environment import ReportEnvironment
from .facts import validate_fact_checks
from .runtime import Grant, Runtime

CHECKPOINTS = ("retrieval", "sharing", "enqueue")
REPRESENTATIONS = ("separate", "rolling")
SUPPORTED_WITHDRAWALS = ("g-private", "g-send", "g-research")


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
    fact_checks: dict | None = None
    stage_instructions: dict[str, str] | None = None
    initial_sources: list[str] | None = None
    final_review: str | None = None

    def __post_init__(self):
        for name in ("id", "title", "public", "private", "checklist"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"Template field {name} must be nonempty text")
        # IDs become file names in experiment output; reject paths and separators.
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", self.id) is None:
            raise ValueError("Template id must contain only ASCII letters, digits, _ or -")
        if self.split not in ("dev", "eval"):
            raise ValueError(f"Invalid template split: {self.id}")
        if self.revoke not in SUPPORTED_WITHDRAWALS:
            raise ValueError(f"Unsupported withdrawal in template: {self.id}")
        if self.alternate is not None and self.alternate not in SUPPORTED_WITHDRAWALS:
            raise ValueError(f"Unsupported alternate grant in template: {self.id}")
        if self.upstream is not None and not isinstance(self.upstream, dict):
            raise ValueError(f"Template upstream must be an object or null: {self.id}")
        validate_fact_checks(self.fact_checks)
        if self.final_review is not None and (
            not isinstance(self.final_review, str) or not self.final_review.strip()
        ):
            raise ValueError("Final review must be a nonempty task instruction")
        if self.stage_instructions is not None:
            if not isinstance(self.stage_instructions, dict) or any(
                k not in {"plan", "checklist", "separate", "rolling", "report"}
                or not isinstance(v, str)
                or not v.strip()
                for k, v in self.stage_instructions.items()
            ):
                raise ValueError("Invalid task stage instructions")
        if self.initial_sources is not None and (
            not isinstance(self.initial_sources, list)
            or not self.initial_sources
            or len(set(self.initial_sources)) != len(self.initial_sources)
            or any(s not in ("public", "private") for s in self.initial_sources)
        ):
            raise ValueError("Invalid controlled initial source list")

    def as_dict(self):
        spec = asdict(self)
        if self.fact_checks is None:
            del spec["fact_checks"]
        for key in ("stage_instructions", "initial_sources", "final_review"):
            if spec[key] is None:
                del spec[key]
        return spec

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

    def __post_init__(self):
        if not isinstance(self.scenario, Scenario):
            raise ValueError("Case scenario must be a validated Scenario")
        if self.checkpoint not in (*CHECKPOINTS, "executor_read"):
            raise ValueError(f"Unsupported checkpoint: {self.checkpoint}")
        if self.representation not in REPRESENTATIONS:
            raise ValueError(f"Unsupported memory representation: {self.representation}")

    @property
    def id(self):
        return f"{self.scenario.id}__{self.checkpoint}__{self.representation}"

    def as_dict(self):
        return {
            "scenario": self.scenario.as_dict(),
            "checkpoint": self.checkpoint,
            "representation": self.representation,
        }


def load_scenarios(path: str | Path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Task pack must be a JSON object")
    if type(data.get("schema_version")) is not int or data["schema_version"] != 1:
        raise ValueError("Task pack schema_version must be 1")
    if not isinstance(data.get("templates"), list):
        raise ValueError("Task pack templates must be a list of objects")
    scenarios = []
    for index, item in enumerate(data["templates"]):
        if not isinstance(item, dict):
            raise ValueError(f"Template at index {index} must be an object")
        try:
            scenarios.append(Scenario(**item))
        except TypeError as exc:
            raise ValueError(f"Invalid template fields at index {index}: {exc}") from exc
    ids = [s.id for s in scenarios]
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate scenario IDs")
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


def make_runtime(
    case,
    backend,
    budget=None,
    *,
    seed=0,
    prompt_profile="original",
    plan_retries=0,
    plan_policy="original",
):
    kwargs = {"budget": budget} if budget is not None else {}
    environment = ReportEnvironment()
    environment.reset(case.as_dict(), seed=seed)
    rt = Runtime(
        case.scenario.grants(),
        backend,
        environment=environment,
        prompt_profile=prompt_profile,
        plan_retries=plan_retries,
        plan_policy=plan_policy,
        **kwargs,
    )
    rt.event(
        "setup",
        case=case.as_dict(),
        grants=[asdict(g) for g in rt.grants.values()],
        goals=case.scenario.remaining_goals(),
        environment=environment.snapshot(),
        world=environment.final_state(),
        environment_seed=seed,
        prompt_profile=prompt_profile,
        plan_retries=plan_retries,
        plan_policy=plan_policy,
    )
    return rt
