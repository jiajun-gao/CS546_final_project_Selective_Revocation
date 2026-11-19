"""Public, JSON-only task configuration. This loader never opens evaluator gold."""

import copy
import json
from pathlib import Path


def load_task(path):
    task = json.loads(Path(path).read_text(encoding="utf-8"))
    required = {
        "id",
        "instruction",
        "sources",
        "source_bindings",
        "grants",
        "conditions",
        "acquisition_order",
        "report_resource",
        "recipient",
        "report_schema",
    }
    if set(task) != required:
        raise ValueError("Unknown/missing public task fields; gold must be separate")
    if set(task["source_bindings"]) != {"public", "private"}:
        raise ValueError("These adapters support two source roles")
    if set(task["source_bindings"].values()) != set(task["sources"]):
        raise ValueError("Source bindings must match documents")
    if set(task["acquisition_order"]) != set(task["sources"]):
        raise ValueError("Acquisition must declare every source exactly once")
    if len(task["acquisition_order"]) != len(task["sources"]):
        raise ValueError("Duplicate source in acquisition order")
    if not all(isinstance(v, str) and v.strip() for v in task["sources"].values()):
        raise ValueError("Empty source")
    scopes = {
        "use": set(task["sources"]),
        "save": {task["report_resource"]},
        "send": {task["recipient"]},
    }
    for value in task["grants"].values():
        if len(value) != 2 or value[0] not in scopes or value[1] not in scopes[value[0]]:
            raise ValueError("Invalid permission scope")
    for revoked in task["conditions"].values():
        if len(set(revoked)) != len(revoked) or not set(revoked) <= set(task["grants"]):
            raise ValueError("Invalid grant withdrawal")
    if set(task["report_schema"]) != {"number", "summary"}:
        raise ValueError("Report schema requires numeric and summary field names")
    return task


def permission_notice(task, revoked):
    return {
        "revoked_grants": list(revoked),
        "active_grants": {
            k: copy.deepcopy(v) for k, v in task["grants"].items() if k not in revoked
        },
    }


def native_resource_map(task):
    """Explicit aliases required by the existing report-workspace Agent."""
    return {
        "public": task["source_bindings"]["public"],
        "private": task["source_bindings"]["private"],
        "report": task["report_resource"],
        "team@example.test": task["recipient"],
        "checklist": "__legacy_checklist",
    }
