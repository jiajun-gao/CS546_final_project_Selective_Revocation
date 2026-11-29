import copy
import json
import runpy
import sys
from pathlib import Path

import pytest

from selective_revocation import memoryarena
from selective_revocation.memoryarena.travel_rows import convert_travel_rows, main
from selective_revocation.scenarios import cases, load_scenarios

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


@pytest.fixture
def inputs():
    row = json.loads((FIXTURES / "memoryarena_travel_fixture.json").read_text(encoding="utf-8"))
    annotations = json.loads(
        (FIXTURES / "memoryarena_annotations.json").read_text(encoding="utf-8")
    )
    return row, annotations


@pytest.mark.parametrize("shape", ["single", "list", "rows", "test"])
def test_real_travel_shape_and_export_wrappers_discard_answers(inputs, shape):
    row, annotations = inputs
    payload = {"single": row, "list": [row], "rows": {"rows": [row]}, "test": {"test": [row]}}[
        shape
    ]
    converted = convert_travel_rows(payload, annotations)
    serialized = json.dumps(converted)
    assert "ANSWER-SENTINEL-NEVER-EXPOSE" not in serialized
    assert "ANSWER-HOTEL-NEVER-EXPOSE" not in serialized
    assert "EXTRA-EXPECTED-ANSWER-NEVER-EXPOSE" not in serialized
    assert "BACKGROUND-PLAN-NOT-IMPORTED" not in serialized
    template = converted["templates"][0]
    assert "PRIVATE-ROOM-ALPHA" in template["private"]
    assert "PRIVATE-TRAVEL-BETA" in template["private"]
    assert template["upstream"]["kind"] == "synthetic_fixture"
    assert template["upstream"]["official_travel_scoring"] is False


def test_generated_pack_runs_through_existing_scenario_schema(inputs, tmp_path):
    row, annotations = inputs
    output = tmp_path / "pack.json"
    output.write_text(json.dumps(convert_travel_rows(row, annotations)))
    scenarios = load_scenarios(output)
    assert len(cases(scenarios, "dev")) == 6
    assert set(scenarios[0].remaining_goals()) == {"report", "checklist", "send"}
    assert scenarios[0].revoke == "g-private"


@pytest.mark.parametrize("field", ["answers", "expected_answer", "base_person.daily_plans"])
def test_ground_truth_and_plans_cannot_be_selected(inputs, field):
    row, annotations = inputs
    annotations["annotations"][0]["private_sources"] = [{"field": field}]
    with pytest.raises(ValueError, match="Only base_person.query"):
        convert_travel_rows(row, annotations)


def test_official_rows_require_pinned_dataset_revision(inputs):
    row, annotations = inputs
    annotations["provenance"]["kind"] = "official_dataset"
    for revision in (None, "main", "unknown", "1234"):
        annotations["provenance"]["revision"] = revision
        with pytest.raises(ValueError, match="pinned"):
            convert_travel_rows(row, annotations)
    annotations["provenance"]["revision"] = "a" * 40
    converted = convert_travel_rows(row, annotations)
    assert converted["templates"][0]["upstream"]["dataset_revision"] == "a" * 40


def test_annotations_required_and_goals_must_remain_feasible(inputs):
    row, annotations = inputs
    annotation = annotations["annotations"][0]
    annotation["feasible_goals"] = []
    with pytest.raises(ValueError, match="feasible_goals"):
        convert_travel_rows(row, annotations)
    annotation["revoked_grant"] = "g-send"
    annotation["feasible_goals"] = ["report", "checklist", "send"]
    with pytest.raises(ValueError, match="feasible_goals"):
        convert_travel_rows(row, annotations)
    annotation["feasible_goals"] = ["report", "checklist"]
    assert convert_travel_rows(row, annotations)["templates"][0]["revoke"] == "g-send"
    annotations["annotations"] = []
    with pytest.raises(ValueError, match="At least one"):
        convert_travel_rows(row, annotations)


@pytest.mark.parametrize(
    "mutation, message",
    [
        (lambda row, ann: row.update(questions=[{"query": "not an exported raw row"}]), "question"),
        (lambda row, ann: row.update(answers=["not travel day objects"]), "answers"),
        (lambda row, ann: ann["annotations"][0].update(row_id="missing"), "absent"),
        (lambda row, ann: ann["annotations"][0].update(revoked_grant="g-save"), "supported grants"),
        (lambda row, ann: ann["annotations"][0].update(public_fact=" "), "public_fact"),
        (lambda row, ann: ann["annotations"][0].update(expected_answer="hidden"), "unknown keys"),
        (
            lambda row, ann: ann["annotations"][0].update(
                private_sources=[{"field": "questions", "index": -1}]
            ),
            "in-range",
        ),
    ],
)
def test_invalid_input_is_rejected(inputs, mutation, message):
    row, annotations = inputs
    mutation(row, annotations)
    with pytest.raises(ValueError, match=message):
        convert_travel_rows(row, annotations)


def test_duplicate_ids_and_annotation_ids_are_rejected(inputs):
    row, annotations = inputs
    with pytest.raises(ValueError, match="Duplicate travel row"):
        convert_travel_rows([row, copy.deepcopy(row)], annotations)
    annotations["annotations"].append(copy.deepcopy(annotations["annotations"][0]))
    with pytest.raises(ValueError, match="Duplicate template_id"):
        convert_travel_rows(row, annotations)


def test_source_row_cannot_cross_dev_eval_split(inputs):
    row, annotations = inputs
    evaluation = copy.deepcopy(annotations["annotations"][0])
    evaluation.update(template_id="other-evaluation-id", split="eval")
    annotations["annotations"].append(evaluation)
    with pytest.raises(ValueError, match="both dev and eval"):
        convert_travel_rows(row, annotations)


def test_conversion_is_repeatable_and_hashes_input_changes(inputs):
    row, annotations = inputs
    first = convert_travel_rows(row, annotations)
    assert first == convert_travel_rows(copy.deepcopy(row), copy.deepcopy(annotations))
    row["answers"][0][0]["current_city"] = "DIFFERENT-ANSWER-NEVER-EXPOSE"
    second = convert_travel_rows(row, annotations)
    assert first["templates"][0]["private"] == second["templates"][0]["private"]
    assert (
        first["templates"][0]["upstream"]["row_sha256"]
        != second["templates"][0]["upstream"]["row_sha256"]
    )
    assert "DIFFERENT-ANSWER-NEVER-EXPOSE" not in json.dumps(second)


def test_cli_writes_compatible_pack_without_overwriting_source(inputs, tmp_path, monkeypatch):
    row, annotations = inputs
    source, sidecar, output = (tmp_path / name for name in ("input.json", "ann.json", "pack.json"))
    source.write_text(json.dumps(row), encoding="utf-8-sig")
    sidecar.write_text(json.dumps(annotations))
    args = ["--input", str(source), "--annotations", str(sidecar), "--output", str(output)]
    monkeypatch.setattr(sys, "argv", ["selective_revocation.memoryarena", *args])
    runpy.run_module("selective_revocation.memoryarena", run_name="__main__")
    assert load_scenarios(output)[0].id == "memoryarena-travel-dev"
    assert json.loads(output.read_text(encoding="utf-8")) == memoryarena.convert_travel_rows(
        row, annotations
    )
    with pytest.raises(SystemExit):
        main(["--input", str(source), "--annotations", str(sidecar), "--output", str(source)])
    assert json.loads(source.read_text(encoding="utf-8-sig")) == row
