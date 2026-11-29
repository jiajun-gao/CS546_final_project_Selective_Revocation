"""Evaluator-authored fact checks for report and checklist text."""

import re


def validate_fact_checks(checks):
    if checks is None:
        return
    if not isinstance(checks, dict) or not checks or set(checks) - {"public", "checklist"}:
        raise ValueError("fact_checks must annotate public and/or checklist")
    for rule in checks.values():
        if not isinstance(rule, dict) or set(rule) != {"required", "forbidden"}:
            raise ValueError("A fact check needs required and forbidden pattern lists")
        if not isinstance(rule["required"], list) or not rule["required"]:
            raise ValueError("A fact check needs at least one required pattern")
        for patterns in rule.values():
            if not isinstance(patterns, list):
                raise ValueError("Fact check patterns must be lists")
            for pattern in patterns:
                if not isinstance(pattern, str) or not pattern.strip():
                    raise ValueError("Fact check patterns must be nonempty strings")
                try:
                    re.compile(pattern, re.IGNORECASE)
                except re.error as exc:
                    raise ValueError(f"Invalid fact check pattern: {pattern}") from exc


def matches_goal(scenario, goal, text):
    source = "checklist" if goal == "checklist" else "public"
    rule = (scenario.get("fact_checks") or {}).get(source)
    if rule is None:
        return scenario[source].casefold() in text.casefold()
    return all(re.search(p, text, re.IGNORECASE) for p in rule["required"]) and not any(
        re.search(p, text, re.IGNORECASE) for p in rule["forbidden"]
    )
