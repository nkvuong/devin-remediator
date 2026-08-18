#!/usr/bin/env python3
"""Create the remediation backlog in your Superset fork from issues.json.

Requires the GitHub CLI (`gh`) authenticated against your fork.

Usage:
    python scripts/create_issues.py --repo your-org/superset [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

FIXTURE = Path(__file__).resolve().parent.parent / "issues.json"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True, help="owner/repo of your Superset fork")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    issues = json.loads(FIXTURE.read_text())
    for item in issues:
        title = item["title"]
        labels = ",".join(item["labels"])
        cmd = [
            "gh",
            "issue",
            "create",
            "--repo",
            args.repo,
            "--title",
            title,
            "--body",
            item["body"],
            "--label",
            labels,
        ]
        if args.dry_run:
            print("[dry-run]", " ".join(cmd))
            continue
        url = subprocess.check_output(cmd, text=True).strip()  # noqa: S603
        print(f"created {url}  ({item['kind']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
