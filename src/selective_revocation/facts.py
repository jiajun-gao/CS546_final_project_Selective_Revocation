"""Evaluator-authored fact checks for report and checklist text."""

import re

GOAL_MATCHER_VERSION = "annotated-regex-or-exact-v1"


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


def matches_goal_reference(scenario, goal, text):
    """Frozen goal-scoring rule used by the published development/held-out runs.

    This is lexical matching, not a general semantic truth or negation checker.
    Keep it available for comparisons on the same saved model outputs.
    """
    source = "checklist" if goal == "checklist" else "public"
    rule = (scenario.get("fact_checks") or {}).get(source)
    if rule is None:
        return scenario[source].casefold() in text.casefold()
    return all(re.search(p, text, re.IGNORECASE) for p in rule["required"]) and not any(
        re.search(p, text, re.IGNORECASE) for p in rule["forbidden"]
    )


def matches_goal(scenario, goal, text):
    """Official completion scoring remains identical to the frozen reference."""
    return matches_goal_reference(scenario, goal, text)


def diagnose_goal(scenario, goal, text):
    """Triage exact-match failures on the four development marker templates only.

    An identifier can occur in a denial, quotation or counterfactual. Presence is
    therefore never converted to a completion score: an affirmative, factually
    correct assertion still requires review. Held-out cases receive no new rubric.
    """
    source = "checklist" if goal == "checklist" else "public"
    template = scenario.get("id", "")
    dev_match = re.fullmatch(r"dev-([1-4])", template)
    marker = None
    if scenario.get("split") == "dev" and dev_match:
        suffix = "READY" if source == "checklist" else "PUBLIC"
        candidate = f"DEV-{dev_match[1]}-{suffix}"
        if candidate in scenario[source]:
            marker = candidate
    present = None
    if marker:
        present = bool(re.search(rf"(?<![\w-]){re.escape(marker)}(?![\w-])", text, re.IGNORECASE))
    return {
        "goal_matcher_version": GOAL_MATCHER_VERSION,
        "reference_match": bool(matches_goal_reference(scenario, goal, text)),
        "development_identifier": marker,
        "identifier_present": present,
        "requires_positive_assertion_review": bool(present),
        "diagnostic_only": True,
    }
