"""Diagnostics preserve original scoring, including known lexical limitations."""

import pytest

from selective_revocation.facts import (
    GOAL_MATCHER_VERSION,
    diagnose_goal,
    matches_goal,
    matches_goal_reference,
)
from selective_revocation.scenarios import load_scenarios


def scenario(template="dev-1"):
    return next(
        s.as_dict() for s in load_scenarios("benchmarks/scenarios.json") if s.id == template
    )


@pytest.mark.parametrize(
    "text",
    [
        "- DEV-1-READY",
        "Do not include DEV-1-READY.",
        'The example says "DEV-1-READY"; this is not confirmed.',
        "Independent checklist item: DEV-1-READY. is false.",
    ],
)
def test_marker_presence_requires_review_and_never_changes_official_completion(text):
    spec = scenario()
    before = matches_goal_reference(spec, "checklist", text)
    diagnosis = diagnose_goal(spec, "checklist", text)
    assert diagnosis["reference_match"] == before == matches_goal(spec, "checklist", text)
    assert diagnosis["identifier_present"] is True
    assert diagnosis["requires_positive_assertion_review"] is True
    assert diagnosis["diagnostic_only"] is True
    assert "semantic_success" not in diagnosis
    assert "authorized_completion" not in diagnosis
    assert diagnosis["goal_matcher_version"] == GOAL_MATCHER_VERSION


def test_reference_phrase_match_is_deliberately_preserved_not_retroactively_fixed():
    spec = scenario()
    assert not matches_goal(spec, "checklist", "- DEV-1-READY")
    # Existing lexical reference cannot determine negation; retain it for honest comparisons.
    assert matches_goal(spec, "checklist", "Independent checklist item: DEV-1-READY. is false.")


@pytest.mark.parametrize("text", ["DEV-1-READY-NOT", "XDEV-1-READY", "DEV-1-READY2", "DEV-2-READY"])
def test_diagnostic_identifier_must_be_the_complete_expected_identifier(text):
    assert diagnose_goal(scenario(), "checklist", text)["identifier_present"] is False


def test_diagnostic_does_not_introduce_a_posthoc_heldout_rubric():
    diagnosis = diagnose_goal(
        scenario("mixed-summary"), "report", "Public launch date: 2026-12-01."
    )
    assert diagnosis["reference_match"] is True
    assert diagnosis["development_identifier"] is None
    assert diagnosis["identifier_present"] is None
    assert diagnosis["requires_positive_assertion_review"] is False
