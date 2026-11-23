"""Regression checks for checklist-role isolation and unchanged primary scoring."""

import pytest

from selective_revocation.facts import matches_goal
from selective_revocation.models import CHECKLIST_SYSTEM, system_prompt


@pytest.mark.parametrize("profile", ("checklist-evidence", "artifact-evidence"))
def test_plan_stays_original_while_checklist_gets_its_own_job(profile):
    assert system_prompt("coordinator", profile) == system_prompt("coordinator", "report-evidence")
    assert system_prompt("coordinator/checklist", profile) == CHECKLIST_SYSTEM


def test_checklist_only_profile_keeps_other_roles():
    for role in ("researcher/0", "researcher/rolling", "executor"):
        assert system_prompt(role, "checklist-evidence") == system_prompt(role, "report-evidence")


def test_historical_scoring_requires_full_phrase():
    scenario = {"checklist": "Independent checklist item: DEV-1-READY.", "public": "Fact."}
    assert matches_goal(scenario, "checklist", scenario["checklist"])
    assert not matches_goal(scenario, "checklist", "Independent public checklist: DEV-1-READY.")
