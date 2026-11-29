"""Regrade the archived fixed-source experiment without issuing model requests."""

import argparse
import csv
import hashlib
import io
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile


EVIDENCE_SHA256 = "78395fc1dc11b692fc740f3ffb4b8159635c7b8261f29f2a1936d5dcd8af5122"
OUTPUTS = (
    "evaluation/summary.json",
    "evaluation/scored.jsonl",
    "evaluation/outcomes.csv",
    "evaluation/source-and-role-audit.json",
    "cost-and-historical.json",
)


def read_result(path):
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix == ".csv":
        return list(csv.DictReader(io.StringIO(text)))
    if path.suffix == ".jsonl":
        return [json.loads(line) for line in text.splitlines() if line]
    return json.loads(text)


def replay(archive, repo):
    # Only run the scoring scripts frozen with this specific evidence release.
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != EVIDENCE_SHA256:
            raise ValueError("Archive checksum differs from the fixed-source release")
    with TemporaryDirectory() as temp:
        root = Path(temp)
        with ZipFile(archive) as evidence:
            evidence.extractall(root)
        reference = {name: read_result(root / name) for name in OUTPUTS}
        for name in OUTPUTS:
            (root / name).unlink()

        scorer_repo = repo.resolve() if repo else root / "snapshot"
        for args in (
            ("score_study.py", "--repo", str(scorer_repo)),
            ("audit_roles.py",),
            ("cost_audit.py",),
        ):
            subprocess.run([sys.executable, "-B", *args], cwd=root, check=True, stdout=subprocess.DEVNULL)
        for name, expected in reference.items():
            if read_result(root / name) != expected:
                raise ValueError(f"Offline replay differs from archived {name}")

        methods = reference["evaluation/summary.json"]["all"]["methods"]
        for name, result in methods.items():
            print(f"{name}: {result['business_delivery']}/{result['assigned']} correct deliveries, "
                  f"{result['report_format']} valid reports, {result['with_violation']} branches with violations, "
                  f"{result['calls']} calls, {result['tokens']:,} tokens")
        print("All five output files match the archived results.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="fixed-source-48-20261128-evidence.zip")
    parser.add_argument("--repo", type=Path, help="Check a local scorer checkout in place of the frozen snapshot")
    args = parser.parse_args()
    replay(args.archive, args.repo)
