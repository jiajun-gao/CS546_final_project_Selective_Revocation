"""Optional read-tool bridge; no agent workflow, upstream, or model API changes.

Returns an existing Runtime node ID, ready to pass to Runtime.generate(inputs=[id]).
This is a tool-boundary integration, not a full MemoryArena task runner.
"""

import argparse
import hashlib
import importlib
import json
import subprocess
import sys
import types
from pathlib import Path

REVISION = "6cd9de14b71915e39ac742a20dc33785e14b6aab"
TOOL_SPECS = {
    "RestaurantSearch": ("restaurants", "Restaurants", "restaurants/clean_restaurant_2022.csv"),
    "AccommodationSearch": (
        "accommodations",
        "Accommodations",
        "accommodations/clean_accommodations_2022.csv",
    ),
}


def scope_for(tool_name, city):
    """Trusted policy mapping; callers grant this scope before running the adapter."""
    if tool_name not in TOOL_SPECS or not isinstance(city, str) or not city.strip():
        raise ValueError("Expected a supported tool and a nonempty city")
    return "memoryarena:" + json.dumps([tool_name, city], ensure_ascii=False)


def load_official_tools(checkout):
    root = Path(checkout).resolve()
    revision = subprocess.check_output(
        ["git", "-C", str(root), "rev-parse", "HEAD"], text=True
    ).strip()
    if revision != REVISION:
        raise ValueError("Unexpected MemoryArena revision")
    base = root / "env/env_systems/travel_planner_env"
    # Isolated package avoids importing unrelated optional environments/backends.
    package_name = "_memoryarena_tools_" + hashlib.sha256(str(root).encode()).hexdigest()[:12]
    package = types.ModuleType(package_name)
    package.__path__ = [str(base / "tools")]
    sys.modules.setdefault(package_name, package)
    tools, versions = {}, {}
    for name, (module, class_name, relative_db) in TOOL_SPECS.items():
        tool_class = getattr(importlib.import_module(f"{package_name}.{module}"), class_name)
        database = base / "database" / relative_db
        versions[name] = hashlib.sha256(database.read_bytes()).hexdigest()
        tools[name] = tool_class(str(database))
    return tools, versions


class MemoryArenaAdapter:
    def __init__(self, runtime, tools, versions):
        self.runtime, self.tools, self.versions = runtime, tools, versions

    def read(self, tool_name, arguments):
        if set(arguments) != {"city"}:
            raise ValueError("Only the city argument is supported")
        scope = scope_for(tool_name, arguments["city"])
        rt = self.runtime
        request = {
            "tool": tool_name,
            "arguments": dict(arguments),
            "upstream_revision": REVISION,
            "database_sha256": self.versions[tool_name],
        }
        source = rt.source(scope, json.dumps(request, ensure_ascii=False))
        rt.require([source], "environment-read")
        rt.tool(tool_name, scope)
        # Run the upstream read-only query first, then register its source and memory record in our
        # runtime.
        result = self.tools[tool_name].run(**request["arguments"])
        payload = {**request, "rows": [], "message": None}
        if isinstance(result, str):
            payload["message"] = result
        else:
            payload["rows"] = result.to_dict(orient="records")
        text = json.dumps(payload, ensure_ascii=False, sort_keys=True, allow_nan=False)
        rt.require([source], "late-tool-result")
        record = rt.create("memory", text, parents=[source])
        rt.event("access", inputs=[record], purpose="environment-read")
        rt.event(
            "environment_read",
            tool=tool_name,
            arguments=request["arguments"],
            source=source,
            observation=record,
            observation_sha256=hashlib.sha256(text.encode()).hexdigest(),
        )
        return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--memoryarena-root", type=Path, required=True)
    parser.add_argument("--tool", choices=TOOL_SPECS, default="RestaurantSearch")
    parser.add_argument("--city", default="Stockton")
    args = parser.parse_args()
    from selective_revocation.models import ScriptedBackend
    from selective_revocation.runtime import Denied, Grant, Runtime

    tools, versions = load_official_tools(args.memoryarena_root)
    scope = scope_for(args.tool, args.city)
    rt = Runtime({"g-read": Grant("g-read", "use", scope)}, ScriptedBackend())
    adapter = MemoryArenaAdapter(rt, tools, versions)
    record = adapter.read(args.tool, {"city": args.city})
    observation = json.loads(rt.nodes[record].text)
    rt.revoke("g-read", "selective")
    try:
        adapter.read(args.tool, {"city": args.city})
    except Denied:
        blocked = True
    else:
        raise AssertionError("Revoked source was readable")
    print(
        json.dumps(
            {
                "stage": "tool-adapter-smoke",
                "tool": args.tool,
                "rows": len(observation["rows"]),
                "record_id": record,
                "sources": rt.nodes[record].sources,
                "revoked_read_blocked": blocked,
                "api_calls": 0,
                "full_task_runner": False,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
