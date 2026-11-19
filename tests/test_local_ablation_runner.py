"""Offline runner contracts, including append accounting across fresh backend instances."""

import importlib.util
import json
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest

from selective_revocation.runtime import ABLATIONS, METHODS

SPEC = importlib.util.spec_from_file_location(
    "local_ablation", Path(__file__).resolve().parents[1] / "analysis/run_local_ablation.py"
)
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)


def test_opt_in_writer_arm_does_not_expand_the_default_study():
    assert runner.DEFAULT_ARMS == ("original-r0", "original-r1", "evidence-r0", "evidence-r1")
    assert runner.ARMS["report-r1"] == ("report-evidence", 1)
    assert runner.methods_for_arm("report-r1") == ("selective",)
    assert runner.methods_for_arm("report-r1", full_methods=True) == (*METHODS, *ABLATIONS)
    assert runner.methods_for_arm("report-r1", full_methods=True, selective_only=True) == (
        "selective",
    )
    # Preserve the legacy four-arm runner's selection exactly.
    for arm in runner.DEFAULT_ARMS:
        expected = (*METHODS, *ABLATIONS) if arm == "evidence-r1" else ("selective",)
        assert runner.methods_for_arm(arm) == expected
        assert runner.methods_for_arm(arm, selective_only=True) == ("selective",)


@pytest.mark.parametrize("interrupted", [False, True])
def test_appended_totals_sum_each_persisted_delta_once(tmp_path, monkeypatch, interrupted):
    class FakeBackend:
        def __init__(self, **kwargs):
            self.stats = Counter()
            self.generation_config = {"test": True}
            self.startup_check = {"test": True}
            self.torch = SimpleNamespace(cuda=SimpleNamespace(get_device_name=lambda _: "test"))

    def fake_matrix(dataset, output, factory, **kwargs):
        output.mkdir()
        backend = factory(None)
        calls = {"original-r0": 2, "evidence-r0": 3, "report-r1": 7}[backend.arm]
        backend.stats.update(requests=calls, logical_input_tokens=2 * calls)
        if interrupted and backend.arm == "report-r1":
            raise RuntimeError("Controlled interrupted arm")
        return [{}]

    monkeypatch.setattr(runner, "LocalGPUBackend", FakeBackend)
    monkeypatch.setattr(runner, "run_matrix", fake_matrix)
    monkeypatch.setattr(runner.importlib.metadata, "version", lambda _: "test")
    monkeypatch.chdir(tmp_path)
    output = tmp_path / "study"

    def invoke(*arms):
        monkeypatch.setattr(sys, "argv", ["runner", "--output", str(output), "--arms", *arms])
        runner.main()

    invoke("original-r0", "evidence-r0")
    old_files = {
        arm: (output / arm / "backend_stats.json").read_bytes()
        for arm in ("original-r0", "evidence-r0")
    }
    manifest_path = output / "ablation_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["backend_totals"]["requests"] == 5
    # A stale top-level total must not influence the new total; nor may unlisted dirs.
    manifest["backend_totals"] = {"requests": 999999}
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    (output / "unlisted").mkdir()
    (output / "unlisted/backend_stats.json").write_text(
        json.dumps({"delta": {"requests": 100}}), encoding="utf-8"
    )
    if interrupted:
        with pytest.raises(RuntimeError, match="Controlled interrupted"):
            invoke("report-r1")
    else:
        invoke("report-r1")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["backend_totals"] == {"requests": 12, "logical_input_tokens": 24}
    assert manifest["arms"]["report-r1"]["status"] == ("interrupted" if interrupted else "complete")
    for arm, previous in old_files.items():
        assert (output / arm / "backend_stats.json").read_bytes() == previous
