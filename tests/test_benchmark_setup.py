"""Offline checks for portable credentials and non-resetting cost accounting."""

import json
from pathlib import Path

import pytest


@pytest.fixture
def session_type(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "analysis"))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "offline-fixture-never-a-real-key")
    from bridge_api import BridgeSession

    return BridgeSession


def test_new_ledger_requires_explicit_initialization(tmp_path, session_type):
    root = tmp_path / "ledger"
    with pytest.raises(ValueError, match="No spending ledger"):
        session_type(root, tmp_path / "output")
    assert not (root / "budget.lock").exists()
    assert not (root / "budget-ledger.json").exists()


def test_environment_key_never_written_to_artifacts(tmp_path, session_type):
    session = session_type(tmp_path / "ledger", tmp_path / "output", initialize_ledger=True)
    try:
        assert session.initial_upper == 0
        assert session.key == "offline-fixture-never-a-real-key"
        assert session.summary()["new_requests"] == 0
    finally:
        session.close()
    assert session.key is None
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert "offline-fixture-never-a-real-key" not in path.read_text(encoding="utf-8")


def test_initialize_never_erases_existing_spending(tmp_path, session_type):
    root = tmp_path / "ledger"
    root.mkdir()
    history = {"calls": [{"status": "reserved", "reserved_usd": 1.25}]}
    ledger = root / "budget-ledger.json"
    ledger.write_text(json.dumps(history), encoding="utf-8")
    session = session_type(root, tmp_path / "output", initialize_ledger=True)
    try:
        assert session.initial_upper == 1.25
        assert session.start_index == 1
        assert session.ledger["calls"] == history["calls"]
    finally:
        session.close()
    assert json.loads(ledger.read_text(encoding="utf-8")) == history


def test_missing_credentials_does_not_initialize_ledger(tmp_path, session_type, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY")
    root = tmp_path / "ledger"
    with pytest.raises(ValueError, match="Set DEEPSEEK_API_KEY"):
        session_type(root, tmp_path / "output", initialize_ledger=True)
    assert not (root / "budget.lock").exists()
    assert not (root / "budget-ledger.json").exists()


def test_existing_ledger_location_is_preserved(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "analysis"))
    from formal_api import ledger_root

    repository = tmp_path / "repo"
    assert ledger_root(repository) == repository / "results" / "api-ledger"
    legacy = tmp_path / "revocation_api_pilot"
    legacy.mkdir()
    assert ledger_root(repository) == legacy
    assert ledger_root(repository, tmp_path / "explicit") == (tmp_path / "explicit").resolve()
