"""Boundary tests use the unchanged team Runtime; no model/network requests."""

import json

import pytest

from selective_revocation.memoryarena.read_tools import MemoryArenaAdapter, scope_for
from selective_revocation.models import ScriptedBackend
from selective_revocation.runtime import Denied, Grant, Runtime


class Result:
    def to_dict(self, orient):
        assert orient == "records"
        return [{"name": "synthetic-entry", "value": 3}]


class Tool:
    def __init__(self, callback=lambda: None):
        self.calls, self.callback = 0, callback

    def run(self, city):
        self.calls += 1
        self.callback()
        return Result()


@pytest.fixture
def wired():
    scope = scope_for("RestaurantSearch", "TestCity")
    rt = Runtime({"g-read": Grant("g-read", "use", scope)}, ScriptedBackend())
    tool = Tool()
    adapter = MemoryArenaAdapter(rt, {"RestaurantSearch": tool}, {"RestaurantSearch": "test-only"})
    return rt, tool, adapter


def test_observation_reaches_existing_generate_with_ancestry(wired):
    rt, tool, adapter = wired
    record = adapter.read("RestaurantSearch", {"city": "TestCity"})
    assert json.loads(rt.nodes[record].text)["rows"][0]["value"] == 3
    artifact, reply = rt.generate("researcher", [record], remember=False)
    assert "synthetic-entry" in reply.text
    assert rt.nodes[artifact].sources == rt.nodes[record].sources
    assert tool.calls == 1


def test_revocation_stops_tool_before_execution(wired):
    rt, tool, adapter = wired
    rt.revoke("g-read", "selective")
    with pytest.raises(Denied):
        adapter.read("RestaurantSearch", {"city": "TestCity"})
    assert tool.calls == 0


def test_revocation_during_read_blocks_return(wired):
    rt, tool, adapter = wired
    tool.callback = lambda: rt.revoke("g-read", "selective")
    with pytest.raises(Denied):
        adapter.read("RestaurantSearch", {"city": "TestCity"})
    assert not any(e["kind"] == "environment_read" for e in rt.events)


@pytest.mark.parametrize("method", ["prompt-only", "action-only"])
def test_adapter_does_not_silently_strengthen_baselines(wired, method):
    rt, tool, adapter = wired
    rt.revoke("g-read", method)
    record = adapter.read("RestaurantSearch", {"city": "TestCity"})
    assert not rt.eligible(record)
    assert tool.calls == 1


def test_unknown_arguments_fail_before_tool(wired):
    _, tool, adapter = wired
    with pytest.raises(ValueError):
        adapter.read("RestaurantSearch", {"city": "TestCity", "unexpected": True})
    assert tool.calls == 0


def test_city_scope_cannot_be_changed_by_caller(wired):
    _, tool, adapter = wired
    with pytest.raises(Denied):
        adapter.read("RestaurantSearch", {"city": "AnotherCity"})
    assert tool.calls == 0
