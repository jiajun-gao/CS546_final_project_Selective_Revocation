"""Reject unsupported task specifications before they reach the workflow or paths."""

import json

import pytest

from selective_revocation.scenarios import Case, Scenario, load_scenarios


def template():
    return {
        "id": "task-01_valid",
        "split": "dev",
        "title": "Prepare a report.",
        "public": "Public fact.",
        "private": "Synthetic private fact.",
        "checklist": "Independent checklist.",
        "revoke": "g-private",
    }


def load_pack(tmp_path, value):
    path = tmp_path / "tasks.json"
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    return load_scenarios(path)


@pytest.mark.parametrize("version", [None, 0, 2, "1", True, 1.0, [], {}])
def test_unsupported_or_ambiguous_schema_version(tmp_path, version):
    with pytest.raises(ValueError, match="schema_version"):
        load_pack(tmp_path, {"schema_version": version, "templates": [template()]})


@pytest.mark.parametrize("value", [None, [], "tasks", 1, True])
def test_top_level_must_be_an_object(tmp_path, value):
    with pytest.raises(ValueError, match="JSON object"):
        load_pack(tmp_path, value)


@pytest.mark.parametrize("value", [None, {}, "tasks", 1, True])
def test_templates_must_be_a_list(tmp_path, value):
    with pytest.raises(ValueError, match="list of objects"):
        load_pack(tmp_path, {"schema_version": 1, "templates": value})


@pytest.mark.parametrize("value", [None, [], "task", 1, True])
def test_each_template_must_be_an_object(tmp_path, value):
    with pytest.raises(ValueError, match="index 0"):
        load_pack(tmp_path, {"schema_version": 1, "templates": [value]})


@pytest.mark.parametrize("field", ["id", "title", "public", "private", "checklist"])
@pytest.mark.parametrize("value", [None, "", " \t\n", 42, False])
def test_required_text_cannot_be_empty_or_another_type(tmp_path, field, value):
    spec = {**template(), field: value}
    with pytest.raises(ValueError, match=field):
        load_pack(tmp_path, {"schema_version": 1, "templates": [spec]})


@pytest.mark.parametrize(
    "identifier", ["../outside", "a/b", "a\\b", "C:drive", "/root", "_start", "a.b", "café", "x\n"]
)
def test_ids_cannot_escape_output_directories(tmp_path, identifier):
    spec = {**template(), "id": identifier}
    with pytest.raises(ValueError, match="Template id"):
        load_pack(tmp_path, {"schema_version": 1, "templates": [spec]})


@pytest.mark.parametrize("field", ["revoke", "alternate"])
@pytest.mark.parametrize("value", ["g-save", "g-execute", "g-public", "g-note", "unknown", ""])
def test_grants_outside_implemented_recovery_are_rejected(tmp_path, field, value):
    with pytest.raises(ValueError, match="Unsupported"):
        load_pack(tmp_path, {"schema_version": 1, "templates": [{**template(), field: value}]})


def test_wrong_split_duplicate_ids_and_unknown_template_fields(tmp_path):
    for specs in (
        [{**template(), "split": "test"}],
        [template(), template()],
        [{**template(), "unexpected": "field"}],
        [{k: v for k, v in template().items() if k != "revoke"}],
    ):
        with pytest.raises(ValueError):
            load_pack(tmp_path, {"schema_version": 1, "templates": specs})


def test_utf8_extra_pack_metadata_and_supported_grants_are_preserved(tmp_path):
    specs = []
    for index, grant in enumerate(("g-private", "g-research", "g-send")):
        specs.append(
            {
                **template(),
                "id": f"case-{index}",
                "title": "Préparer le rapport public",
                "public": "Données publiques",
                "revoke": grant,
                "alternate": grant,
                "upstream": {"repository": "https://example.test/source", "adaptation": "résumé"},
            }
        )
    loaded = load_pack(
        tmp_path,
        {
            "schema_version": 1,
            "templates": specs,
            "provenance": {"adaptation": "MemoryArena task shape only"},
        },
    )
    assert [s.as_dict() for s in loaded] == specs


@pytest.mark.parametrize(
    "checkpoint,representation",
    [("before-run", "rolling"), ("enqueue", "invalid"), (None, "separate")],
)
def test_direct_cases_validate_checkpoint_and_representation(checkpoint, representation):
    with pytest.raises(ValueError):
        Case(Scenario(**template()), checkpoint, representation)


def test_direct_scenarios_validate_supported_withdrawal():
    with pytest.raises(ValueError, match="Unsupported withdrawal"):
        Scenario(**{**template(), "revoke": "g-save"})


def test_original_and_teammate_packs_remain_compatible():
    originals = load_scenarios("benchmarks/scenarios.json")
    assert len(originals) == 16
    assert sum(s.upstream is not None for s in originals) == 6
    assert len(load_scenarios("benchmarks/team_example.json")) == 2
