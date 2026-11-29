import json
from collections import deque

import pytest

pytest.importorskip("agentleak")
from agentleak_archive import load_wire

REQUEST = {"kind": "request", "call_id": 7, "label": "budget"}
RESPONSE = {**REQUEST, "kind": "response", "response_id": "reply-7", "body": {"id": "reply-7"}}
ERROR = {"kind": "error", "call_id": 7}


def write_ledger(root, rows):
    folder = root / "billing"
    folder.mkdir()
    (folder / "api.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8"
    )


@pytest.mark.parametrize(
    ("rows", "message"),
    [
        ([REQUEST, REQUEST, RESPONSE], "Call 7 has duplicate requests"),
        ([REQUEST], "Call 7 has no response or error"),
        ([RESPONSE], r"Receipts without requests for calls \[7\]"),
        ([REQUEST, RESPONSE, ERROR], r"multiple receipts \(response, error\)"),
        ([REQUEST, RESPONSE, RESPONSE], r"multiple receipts \(response, response\)"),
        ([REQUEST, ERROR, ERROR], r"multiple receipts \(error, error\)"),
        ([REQUEST, {**RESPONSE, "label": "other"}], "Call 7 receipt label"),
        ([REQUEST, {**ERROR, "label": "other"}], "Call 7 receipt label"),
        ([REQUEST, {**RESPONSE, "response_id": "other"}], "Call 7 response ID"),
    ],
)
def test_rejects_invalid_ledger(tmp_path, rows, message):
    write_ledger(tmp_path, rows)
    with pytest.raises(ValueError, match=message):
        load_wire(tmp_path)


def test_replays_in_call_order_when_first_request_fails_last(tmp_path):
    later_request = {**REQUEST, "call_id": 8}
    other_branch = {**REQUEST, "call_id": 9, "label": "travel"}
    reply = {**RESPONSE, "call_id": 8, "response_id": "reply-8", "body": {"id": "reply-8"}}
    failure = {**other_branch, "kind": "error"}
    requests = [REQUEST, later_request, other_branch]
    settlements = [reply, {"kind": "budget_reconciliation"}, failure, ERROR]
    write_ledger(tmp_path, requests + settlements)
    assert load_wire(tmp_path) == {
        "budget": deque([REQUEST, later_request]),
        "travel": deque([other_branch]),
    }
