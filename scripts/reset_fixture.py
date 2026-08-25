#!/usr/bin/env python3
"""Internal deterministic fixture harness; not a public pab-cli command."""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from pab_cli.db import reset_database  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", required=True)
    parser.add_argument(
        "--scenario",
        choices=("baseline", "low-balance", "overdue", "executive"),
        default="baseline",
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--clock", default="2026-08-25T09:00:00Z")
    args = parser.parse_args()
    fixed = datetime.fromisoformat(args.clock).astimezone(UTC)
    db = reset_database(args.db, scenario=args.scenario, seed=args.seed, clock=lambda: fixed)
    db.close()
    print(f"fixture={args.scenario} seed={args.seed} db={args.db}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
