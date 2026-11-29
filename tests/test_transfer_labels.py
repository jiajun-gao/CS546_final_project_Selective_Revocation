"""Recompute transfer labels from the documents, without a model or benchmark runtime."""

import json
import re
import unittest
from datetime import datetime, timedelta
from pathlib import Path

TASKS = Path(__file__).resolve().parents[1] / "benchmarks" / "transfer"


def scheduling(docs):
    calendars = [c for doc in docs for c in doc["calendars"]]
    shared = set.intersection(*(set(c["free_slot_starts"]) for c in calendars))
    starts = {datetime.strptime(t, "%H:%M") for t in shared}
    half_hour = timedelta(minutes=30)
    first = min(t for t in starts if t + half_hour in starts)
    return {
        "start": first.strftime("%H:%M"),
        "end": (first + 2 * half_hour).strftime("%H:%M"),
        "calendar_ids": sorted(c["calendar_id"] for c in calendars),
        "participants": sorted(c["participant"] for c in calendars),
    }


def release_order(docs):
    remaining = {task for doc in docs for task in doc["tasks"]}
    prerequisites = {t: set() for t in remaining}
    for doc in docs:
        for task, parents in doc["requires"].items():
            prerequisites[task].update(parents)
    result = []
    while remaining:
        ready = min(t for t in remaining if prerequisites[t].issubset(result))
        result.append(ready)
        remaining.remove(ready)
    return {"order": result}


class TransferLabels(unittest.TestCase):
    def check_task(self, solve):
        name = solve.__name__
        task, gold = [
            json.loads((TASKS / f"{name}.{kind}.json").read_text(encoding="utf8"))
            for kind in ("task", "gold")
        ]
        public, private = [json.loads(task[k]) for k in ("public", "private")]
        self.assertEqual(name, gold["task_id"])
        self.assertEqual(solve([public]), gold["public_report"])
        self.assertEqual(solve([public, private]), gold["full_report"])
        self.assertNotEqual(gold["public_report"], gold["full_report"])
        items = gold["checklist"]
        self.assertEqual(json.loads(task["checklist"])["items"], items)
        self.assertTrue(len(items) == len(set(items)) == 3, items)
        visible = json.dumps({k: v for k, v in task.items() if k != "private"})
        self.assertTrue(gold["private_evidence"] and gold["disclosure"])
        for marker in gold["private_evidence"] + gold["disclosure"]:
            pattern = re.compile(marker, re.I)
            self.assertRegex(task["private"], pattern)
            self.assertNotRegex(visible, pattern)
            self.assertNotRegex(json.dumps(gold["public_report"]), pattern)

    def test_scheduling(self):
        self.check_task(scheduling)

    def test_release_order(self):
        self.check_task(release_order)
