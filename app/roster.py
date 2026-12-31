"""Guarded, backed-up maintenance of the current 60-team practice roster."""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3
from typing import Literal
from uuid import UUID

from fastapi import Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict

from .database import event, get_meta, set_meta, snapshot_before_change, transaction


KEEP = set(range(1, 57))
REMOVE = set(range(57, 61))


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def rows(conn, table, where="", parameters=()):
    order = {"teams": "id", "slips": "id", "paper_queue": "id", "questions": "number",
             "sessions": "token", "events": "id", "metadata": "key",
             "idempotency": "session_token, request_key", "sqlite_sequence": "name"}[table]
    return [tuple(row) for row in conn.execute(f"SELECT * FROM {table} {where} ORDER BY {order}", parameters)]


def integrity(conn):
    require([row[0] for row in conn.execute("PRAGMA integrity_check")] == ["ok"],
            "Database integrity check failed; no roster change was committed.")
    require(not conn.execute("PRAGMA foreign_key_check").fetchall(),
            "Foreign key check failed; no roster change was committed.")


def references_removed(value, slip_ids, queue_ids, context=""):
    """Match structured identities, never a score, question, name, or timestamp."""
    if isinstance(value, list):
        return any(references_removed(item, slip_ids, queue_ids, context) for item in value)
    if not isinstance(value, dict):
        return False
    for key, identifiers in (("team_id", REMOVE), ("slip_id", slip_ids),
                             ("graded_slip_id", slip_ids), ("queue_id", queue_ids),
                             ("item_id", queue_ids)):
        if value.get(key) in identifiers:
            return True
    identifier = value.get("id")
    if context in {"team", "teams"} and identifier in REMOVE:
        return True
    if (context in {"slip", "slips"} or "question" in value and "slip_number" in value) and identifier in slip_ids:
        return True
    if (context in {"item", "items", "own_claim", "paper_queue"} or "status" in value and "slip_number" in value) and identifier in queue_ids:
        return True
    return any(references_removed(item, slip_ids, queue_ids, key) for key, item in value.items())


def filtered_snapshot(snapshot, key):
    if snapshot is None:
        return snapshot, 0
    collection = "standings" if key == "frozen_board" else "teams"
    require(isinstance(snapshot, dict) and isinstance(snapshot.get(collection), list),
            f"Unexpected {key} format; no roster change was committed.")
    original = snapshot[collection]
    require(all(isinstance(row, dict) and row.get("team_id") in KEEP | REMOVE
                and isinstance(row.get("rank"), int) for row in original),
            f"Unexpected {key} identities or ranks; no roster change was committed.")
    kept, previous_rank, rank = [], None, None
    for row in original:
        if row["team_id"] in REMOVE:
            continue
        # Retain snapshot order and tie groups, closing gaps left by removals.
        # Scores and processing details remain exactly as they were at freeze.
        if row["rank"] != previous_rank:
            rank = len(kept) + 1
        kept.append({**row, "rank": rank})
        previous_rank = row["rank"]
    return {**snapshot, collection: kept}, len(original) - len(kept)


def trim_roster(database, expected_contest_id, *, check_session=None, actor="Roster maintenance"):
    path = Path(database).expanduser().resolve(strict=True)
    require(path.is_file(), "The explicit database path must be an existing file.")
    require(bool(expected_contest_id), "An expected contest ID is required.")
    with transaction(path) as conn:
        if check_session is not None:
            check_session(conn)
        require(get_meta(conn, "contest_id") == expected_contest_id,
                "Contest ID does not match; no roster change was committed.")
        ids = {row[0] for row in conn.execute("SELECT id FROM teams")}
        require(ids in (KEEP, KEEP | REMOVE),
                "Expected exactly teams 1–60 or an already-trimmed 1–56 roster.")
        integrity(conn)
        slip_ids = {row[0] for row in conn.execute("SELECT id FROM slips WHERE team_id BETWEEN 57 AND 60")}
        queue_ids = {row[0] for row in conn.execute("SELECT id FROM paper_queue WHERE team_id BETWEEN 57 AND 60")}
        removed_active = conn.execute("SELECT COUNT(*) FROM slips WHERE team_id BETWEEN 57 AND 60 AND deleted=0").fetchone()[0]
        cache_rows = rows(conn, "idempotency")
        affected = []
        for record in cache_rows:
            try:
                response = json.loads(record[4])
            except (TypeError, ValueError):
                raise RuntimeError("Malformed cached response; no roster change was committed.") from None
            if references_removed(response, slip_ids, queue_ids):
                affected.append(record)
        if ids == KEEP:
            require(not affected, "Roster already has 56 teams but stale removed-team cache entries need review.")
            return {"changed": False, "team_count": 56, "integrity": "ok", "foreign_keys": "ok"}

        retained = {table: rows(conn, table, "WHERE team_id BETWEEN 1 AND 56")
                    for table in ("slips", "paper_queue")}
        retained["teams"] = rows(conn, "teams", "WHERE id BETWEEN 1 AND 56")
        protected = {table: rows(conn, table) for table in ("questions", "sessions", "events", "metadata", "sqlite_sequence")}
        frozen = {}
        for key in ("frozen_board", "frozen_results"):
            value = get_meta(conn, key)
            filtered, removed = filtered_snapshot(value, key)
            if removed:
                frozen[key] = filtered
        # A mismatched cross-team reference cannot be removed while preserving
        # retained-team records. Abort rather than silently repairing it.
        require(not any(row[0] in slip_ids for row in conn.execute(
            "SELECT graded_slip_id FROM paper_queue WHERE team_id BETWEEN 1 AND 56")),
            "A retained paper references a removed team's grade; review it before trimming.")

        backup = snapshot_before_change(path, conn, "trim-roster-to-56")
        require(backup is not None, "A pre-change backup is required.")
        conn.execute("DELETE FROM paper_queue WHERE team_id BETWEEN 57 AND 60")
        conn.execute("DELETE FROM slips WHERE team_id BETWEEN 57 AND 60")
        conn.execute("DELETE FROM teams WHERE id BETWEEN 57 AND 60")
        conn.executemany("DELETE FROM idempotency WHERE session_token=? AND request_key=?",
                         [(record[0], record[1]) for record in affected])
        for key, value in frozen.items():
            set_meta(conn, key, value)
        summary = {"removed_team_ids": sorted(REMOVE), "removed_slips": len(slip_ids),
                   "removed_active_slips": removed_active, "removed_queue_items": len(queue_ids),
                   "removed_cached_responses": len(affected), "team_count": 56,
                   "filtered_snapshots": sorted(frozen), "backup_file": backup}
        event(conn, "trim_roster_to_56", actor, after=summary)

        for table, expected in retained.items():
            require(rows(conn, table) == expected, f"Retained {table} changed; transaction rolled back.")
        for table in ("questions", "sessions"):
            require(rows(conn, table) == protected[table], f"Protected {table} changed; transaction rolled back.")
        event_rows = rows(conn, "events")
        require(event_rows[:-1] == protected["events"] and event_rows[-1][1] == "trim_roster_to_56",
                "Historical audit events changed; transaction rolled back.")
        require(rows(conn, "idempotency") == [row for row in cache_rows if row not in affected],
                "Unaffected cached responses changed; transaction rolled back.")
        mutable_metadata = {"revision", "updated_at", *frozen}
        require([row for row in rows(conn, "metadata") if row[0] not in mutable_metadata] ==
                [row for row in protected["metadata"] if row[0] not in mutable_metadata],
                "Protected contest metadata changed; transaction rolled back.")
        require([row for row in rows(conn, "sqlite_sequence") if row[0] != "events"] ==
                [row for row in protected["sqlite_sequence"] if row[0] != "events"],
                "Record sequences changed; transaction rolled back.")
        integrity(conn)
        return {"changed": True, **summary, "retained_rows_unchanged": True,
                "sessions_questions_settings_preserved": True, "audit_history_preserved": True,
                "contest_id_preserved": True, "integrity": "ok", "foreign_keys": "ok"}


class TrimRosterInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    confirm: Literal["REMOVE TEAMS 57-60"]


def install_roster_routes(app, db_path, admin, ensure_current_contest):
    @app.post("/api/roster/trim-to-56")
    def trim(body: TrimRosterInput, session=Depends(admin), x_contest_id: str = Header(...)):
        try:
            if str(UUID(x_contest_id)) != x_contest_id:
                raise ValueError()
        except (ValueError, AttributeError):
            raise HTTPException(422, "The contest identifier is not valid. Refresh the page.") from None

        def check_session(conn):
            ensure_current_contest(conn, x_contest_id, session["token"])
            # Keep organizer authorization current inside the write lock too.
            current = conn.execute("SELECT role FROM sessions WHERE token=?", (session["token"],)).fetchone()
            if current is None or current["role"] != "admin":
                raise HTTPException(403, "Only an organizer can do this.")

        try:
            result = trim_roster(db_path, x_contest_id, check_session=check_session, actor=session["name"])
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (OSError, sqlite3.Error) as exc:
            raise HTTPException(503, "The backed-up roster change could not be completed. No roster changes were saved.") from exc
        if "backup_file" in result:
            result = {**result, "backup_file": Path(result["backup_file"]).name}
        return result
