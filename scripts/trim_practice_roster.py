"""One-off, guarded removal of teams 57–60 from an explicitly selected contest.

Run from the repository root with --db PATH --contest-id EXPECTED_ID. This does
not set a global roster limit, initialize a database, or replace the contest.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sqlite3
import sys

# Also supports execution of this source through SSH without a __file__ value.
sys.path.insert(0, str(Path.cwd()))
from app.roster import trim_roster

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, help="Explicit existing database path")
    parser.add_argument("--contest-id", required=True, help="Expected current contest ID")
    args = parser.parse_args()
    try:
        result = trim_roster(args.db, args.contest_id)
    except (RuntimeError, OSError, sqlite3.DatabaseError) as exc:
        parser.exit(1, f"Roster trim refused: {exc}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
