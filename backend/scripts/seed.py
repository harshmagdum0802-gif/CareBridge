"""Create and populate backend/data/app.db.

    .venv\\Scripts\\python.exe scripts\\seed.py [--reset] [--historical N] [--inpatient N] [--post-discharge N]

Idempotent: without --reset an already seeded database is left untouched.
Requires the trained model (scripts/train_model.py) because every encounter is scored.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))        # make `app` importable when run as a script

from app.db import database  # noqa: E402
from app.services import seeding  # noqa: E402
from app.services.errors import ApiError  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed the CareBridge AI database.")
    parser.add_argument("--reset", action="store_true", help="drop all tables and seed again")
    parser.add_argument("--historical", type=int, default=None, help="historical encounters (default: settings)")
    parser.add_argument("--inpatient", type=int, default=None, help="current inpatients (default: settings)")
    parser.add_argument("--post-discharge", type=int, default=None, help="patients in the 30-day window (default: settings)")
    parser.add_argument("--pipeline-runs", type=int, default=5, help="agent pipeline runs for the highest-risk inpatients")
    args = parser.parse_args()
    print(f"[seed] database: {database.database_path()}")
    try:
        result = seeding.seed(reset=args.reset, historical=args.historical, inpatient=args.inpatient,
                              post_discharge=args.post_discharge, pipeline_runs=args.pipeline_runs)
    except ApiError as exc:
        print(f"[seed] FAILED: {exc.message}", file=sys.stderr)
        return 1
    if result.get("skipped"):
        print("[seed] database already seeded; use --reset to rebuild it")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
