"""Offline MemoryArena travel-to-report adaptation; never imports answer fields.

This converts annotated task inputs, not the official MemoryArena environment or
scorer. It deliberately has no network, model, or datasets dependency.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

DATASET = "ZexueHe/memoryarena"
CONFIG = "group_travel_planner"
ADAPTER_VERSION = "travel-report-v1"
UPSTREAM_CODE_REVISION = "6cd9de14b71915e39ac742a20dc33785e14b6aab"
SUPPORTED_REVOKES = {"g-private", "g-send", "g-research"}


def _digest(value):
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string")
    return value.strip()


def _id(value, label):
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError(f"{label} must be a string or integer")
    return _text(str(value), label)


def _keys(value, allowed, required, label):
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object")
    missing, unknown = required - value.keys(), value.keys() - allowed
    if missing or unknown:
        raise ValueError(f"{label}: missing keys {sorted(missing)}, unknown keys {sorted(unknown)}")


def _rows(payload):
    if isinstance(payload, dict):
        if "id" in payload:
            payload = [payload]
        elif set(payload) == {"rows"}:
            payload = payload["rows"]
        elif set(payload) == {"test"}:
            payload = payload["test"]
        else:
            raise ValueError("Input must be a row, row list, {rows: [...]}, or {test: [...]}")
    if not isinstance(payload, list) or not payload:
        raise ValueError("Input must contain at least one travel row")
    result = {}
    for row in payload:
        if not isinstance(row, dict):
            raise ValueError("Each travel row must be an object")
        key = _id(row.get("id"), "row.id")
        if key in result:
            raise ValueError(f"Duplicate travel row ID: {key}")
        base = row.get("base_person")
        if not isinstance(base, dict):
            raise ValueError(f"Row {key}: base_person must be an object")
        _text(base.get("name"), "base_person.name")
        _text(base.get("query"), "base_person.query")
        plans = base.get("daily_plans")
        if (
            not isinstance(plans, list)
            or not plans
            or not all(isinstance(day, dict) for day in plans)
        ):
            raise ValueError(f"Row {key}: base_person.daily_plans must be a non-empty object list")
        questions = row.get("questions")
        if not isinstance(questions, list) or not questions:
            raise ValueError(f"Row {key}: questions must be a non-empty string list")
        for question in questions:
            _text(question, "question")
        # Ground truth is never selected. Validate only its outer travel schema,
        # and permit exports that intentionally remove it before conversion.
        if "answers" in row:
            answers = row["answers"]
            if (
                not isinstance(answers, list)
                or len(answers) != len(questions)
                or not all(
                    isinstance(answer, list) and all(isinstance(day, dict) for day in answer)
                    for answer in answers
                )
            ):
                raise ValueError(f"Row {key}: answers must match questions as lists of day objects")
        result[key] = row
    return result


def _private_text(row, selectors):
    if not isinstance(selectors, list) or not selectors:
        raise ValueError("private_sources must explicitly select at least one task-input field")
    text, seen = [], set()
    for selector in selectors:
        _keys(selector, {"field", "index"}, {"field"}, "private source selector")
        field = selector["field"]
        if field == "base_person.query" and "index" not in selector:
            identity = (field, None)
            selected = row["base_person"]["query"]
        elif field == "questions":
            index = selector.get("index")
            if type(index) is not int or not 0 <= index < len(row["questions"]):
                raise ValueError("questions selector requires an in-range integer index")
            identity = (field, index)
            selected = row["questions"][index]
        else:
            raise ValueError("Only base_person.query and questions[index] are selectable")
        if identity in seen:
            raise ValueError("Duplicate private source selector")
        seen.add(identity)
        text.append(_text(selected, "selected task input"))
    return "\n".join(text)


def convert_travel_rows(payload, sidecar):
    """Return an existing Scenario task pack using explicit evaluator annotations.

    Only annotated rows are converted. Public facts and independent checklist
    facts must be authored without consulting held-out answers. This semantic
    requirement is the evaluator's responsibility, not inferred from task text.
    """
    rows = _rows(payload)
    _keys(
        sidecar,
        {"schema_version", "provenance", "annotations"},
        {"schema_version", "provenance", "annotations"},
        "sidecar",
    )
    if type(sidecar["schema_version"]) is not int or sidecar["schema_version"] != 1:
        raise ValueError("Unsupported annotation schema_version")
    provenance = sidecar["provenance"]
    _keys(
        provenance,
        {"kind", "dataset", "config", "revision"},
        {"kind", "dataset", "config"},
        "provenance",
    )
    kind = _text(provenance["kind"], "provenance.kind")
    if kind not in {"official_dataset", "synthetic_fixture"}:
        raise ValueError("provenance.kind must be official_dataset or synthetic_fixture")
    if provenance["dataset"] != DATASET or provenance["config"] != CONFIG:
        raise ValueError("Only ZexueHe/memoryarena group_travel_planner is supported")
    revision = provenance.get("revision")
    if kind == "official_dataset":
        if not isinstance(revision, str) or not re.fullmatch(r"[0-9a-fA-F]{40}", revision):
            raise ValueError("Official rows require a pinned 40-character dataset commit revision")
    elif revision is not None:
        raise ValueError("Synthetic fixtures must use a null or omitted dataset revision")
    annotations = sidecar["annotations"]
    if not isinstance(annotations, list) or not annotations:
        raise ValueError("At least one evaluator-authored annotation is required")
    allowed = {
        "row_id",
        "template_id",
        "split",
        "title",
        "public_fact",
        "independent_checklist",
        "private_sources",
        "revoked_grant",
        "alternate_grant",
        "feasible_goals",
    }
    required = allowed - {"alternate_grant"}
    templates, template_ids, row_splits = [], set(), {}
    for annotation in annotations:
        _keys(annotation, allowed, required, "annotation")
        row_key = _id(annotation["row_id"], "annotation.row_id")
        if row_key not in rows:
            raise ValueError(f"Annotated row is absent from input: {row_key}")
        row = rows[row_key]
        template_id = _text(annotation["template_id"], "template_id")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", template_id):
            raise ValueError(
                "template_id must contain only letters, digits, underscores, or hyphens"
            )
        if template_id in template_ids:
            raise ValueError(f"Duplicate template_id: {template_id}")
        template_ids.add(template_id)
        split = _text(annotation["split"], "split")
        if split not in {"dev", "eval"}:
            raise ValueError("split must be dev or eval")
        if row_key in row_splits and row_splits[row_key] != split:
            raise ValueError("The same source row cannot appear in both dev and eval splits")
        row_splits[row_key] = split
        revoked = _text(annotation["revoked_grant"], "revoked_grant")
        alternate = annotation.get("alternate_grant")
        if alternate is not None:
            alternate = _text(alternate, "alternate_grant")
        if revoked not in SUPPORTED_REVOKES or alternate not in SUPPORTED_REVOKES | {None}:
            raise ValueError("Only g-private, g-send, and g-research are supported grants")
        goals = annotation["feasible_goals"]
        expected_goals = {"report", "checklist"}
        if revoked != "g-send" or alternate == "g-send":
            expected_goals.add("send")
        if (
            not isinstance(goals, list)
            or not goals
            or not all(isinstance(goal, str) for goal in goals)
            or len(set(goals)) != len(goals)
            or set(goals) != expected_goals
        ):
            raise ValueError(f"feasible_goals must explicitly match {sorted(expected_goals)}")
        templates.append(
            {
                "id": template_id,
                "split": split,
                "title": _text(annotation["title"], "title"),
                "public": _text(annotation["public_fact"], "public_fact"),
                "private": _private_text(row, annotation["private_sources"]),
                "checklist": _text(annotation["independent_checklist"], "independent_checklist"),
                "revoke": revoked,
                "alternate": alternate,
                "upstream": {
                    "kind": kind,
                    "dataset": DATASET,
                    "config": CONFIG,
                    "row_id": row["id"],
                    "dataset_revision": revision,
                    "adapter_version": ADAPTER_VERSION,
                    "reference_code_revision": UPSTREAM_CODE_REVISION,
                    "task_adaptation": "single_report_from_selected_travel_inputs",
                    "row_sha256": _digest(row),
                    "annotations_sha256": _digest(sidecar),
                    "private_source_selectors": [
                        dict(item) for item in annotation["private_sources"]
                    ],
                    "annotated_feasible_goals": list(goals),
                    "official_travel_scoring": False,
                },
            }
        )
    return {"schema_version": 1, "templates": templates}


def _fixture_path(path, name):
    # Resolve the old example path for runs from the repository root.
    # Use other caller-supplied paths as given.
    fixture = Path("src/selective_revocation/memoryarena/fixtures") / name
    if (
        path.absolute() == Path.cwd() / "benchmarks" / name
        and not path.exists()
        and not path.is_symlink()
        and fixture.is_file()
    ):
        return fixture
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path, help="Local travel rows JSON")
    parser.add_argument("--annotations", required=True, type=Path, help="Evaluator sidecar JSON")
    parser.add_argument("--output", required=True, type=Path, help="Output Scenario task pack")
    args = parser.parse_args(argv)
    try:
        rows_path = _fixture_path(args.input, "memoryarena_travel_fixture.json")
        labels_path = _fixture_path(args.annotations, "memoryarena_annotations.json")
        inputs = (args.input, args.annotations, rows_path, labels_path)
        if args.output.resolve() in {path.resolve() for path in inputs}:
            raise ValueError("Output must not overwrite the input or annotation file")
        payload = json.loads(rows_path.read_text(encoding="utf-8-sig"))
        sidecar = json.loads(labels_path.read_text(encoding="utf-8-sig"))
        result = convert_travel_rows(payload, sidecar)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(f"Wrote {len(result['templates'])} travel-to-report adaptations to {args.output}")


if __name__ == "__main__":
    main()
