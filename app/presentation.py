"""Shared projector mode and clock; presentation never prevents grading a paper."""

from datetime import datetime, timedelta, timezone
import math
from typing import Literal

from fastapi import Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

from .database import event, get_meta, read, set_meta, transaction


class PresentationAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["set_duration", "start", "pause", "resume", "end", "reveal", "round"]
    version: StrictInt = Field(ge=0, le=9223372036854775807)
    duration_seconds: StrictInt | None = Field(default=None, ge=60, le=14400)

    @model_validator(mode="after")
    def duration_matches_action(self):
        if (self.action == "set_duration") != (self.duration_seconds is not None):
            raise ValueError("Provide duration_seconds only when setting the round duration.")
        return self


def utc_now():
    return datetime.now(timezone.utc)


def current_presentation(conn):
    contest_id = get_meta(conn, "contest_id")
    saved = get_meta(conn, "presentation")
    if isinstance(saved, dict) and saved.get("contest_id") == contest_id:
        return dict(saved)
    # A replaced/reset contest gets a fresh clock without a migration or a read
    # endpoint writing to the database. Old tabs still carry the old contest ID.
    return {"contest_id": contest_id, "mode": "round", "phase": "ready", "duration_seconds": 1800,
            "remaining_seconds": 1800, "ends_at": None, "version": 0}


def remaining_seconds(saved, stamp):
    if saved["phase"] == "running":
        return max(0.0, (datetime.fromisoformat(saved["ends_at"]) - stamp).total_seconds())
    return max(0.0, saved["remaining_seconds"])


def display_state(saved, stamp):
    remaining = remaining_seconds(saved, stamp)
    phase = "finalising" if saved["phase"] == "running" and remaining == 0 else saved["phase"]
    return {"mode": saved["mode"], "phase": phase, "duration_seconds": saved["duration_seconds"],
            "remaining_seconds": math.ceil(remaining), "server_now": stamp.isoformat(),
            "ends_at": saved["ends_at"] if phase == "running" else None, "version": saved["version"]}


def projector_frame(conn, build_board, stamp=None):
    stamp = stamp or utc_now()
    board = build_board(conn)
    # Frozen results must not expose ongoing intake activity. These counts only
    # describe papers actually recorded by intake, never the entire paper pile.
    pending = None if board["frozen"] else [
        {"team_id": row["team_id"], "count": row["count"]}
        for row in conn.execute("""SELECT team_id, COUNT(*) AS count FROM paper_queue
            WHERE status IN ('waiting','claimed','review') GROUP BY team_id ORDER BY team_id""")
    ]
    return {"board": board, "display": display_state(current_presentation(conn), stamp), "pending": pending}


def apply_action(saved, body, stamp):
    updated = dict(saved)
    remaining = remaining_seconds(saved, stamp)
    phase = display_state(saved, stamp)["phase"]
    if body.action == "set_duration":
        if phase == "running":
            raise HTTPException(409, "Pause or end the round before setting a new duration.")
        updated.update(mode="round", phase="ready", duration_seconds=body.duration_seconds,
                       remaining_seconds=body.duration_seconds, ends_at=None)
    elif body.action == "start":
        if phase != "ready":
            raise HTTPException(409, "This round has already started. Refresh the clock controls.")
        updated.update(phase="running", ends_at=(stamp + timedelta(seconds=remaining)).isoformat())
    elif body.action == "pause":
        if phase != "running":
            raise HTTPException(409, "Only a running round can be paused.")
        updated.update(phase="paused", remaining_seconds=remaining, ends_at=None)
    elif body.action == "resume":
        if phase != "paused":
            raise HTTPException(409, "Only a paused round can be resumed.")
        updated.update(phase="running", ends_at=(stamp + timedelta(seconds=remaining)).isoformat())
    elif body.action == "end":
        updated.update(mode="round", phase="finalising", remaining_seconds=0, ends_at=None)
    elif body.action == "reveal":
        updated.update(mode="final", phase="final", remaining_seconds=0, ends_at=None)
    elif body.action == "round":
        updated["mode"] = "round"
        if phase == "final":
            updated.update(phase="finalising", remaining_seconds=0, ends_at=None)
    updated["version"] += 1
    return updated


def install_presentation_routes(app, db_path, admin, mutation_headers, prepare_mutation, finish_mutation, build_board):
    @app.get("/api/projector")
    def projector():
        with read(db_path) as conn:
            return projector_frame(conn, build_board)

    @app.post("/api/presentation")
    def presentation(body: PresentationAction, session=Depends(admin), context=Depends(mutation_headers)):
        if context["contest_id"] is None:
            raise HTTPException(422, "Refresh the contest before changing the projector or clock.")
        with transaction(db_path) as conn:
            fingerprint, replay = prepare_mutation(conn, session, context, "presentation", body.model_dump())
            if replay is not None:
                return replay
            saved = current_presentation(conn)
            if body.version != saved["version"]:
                raise HTTPException(409, "The projector controls changed on another screen. Refresh and try again.")
            stamp = utc_now()
            updated = apply_action(saved, body, stamp)
            was_frozen = get_meta(conn, "settings")["frozen"]
            if body.action == "reveal":
                settings = get_meta(conn, "settings")
                settings["frozen"] = False
                set_meta(conn, "settings", settings)
                set_meta(conn, "frozen_board", None)
                set_meta(conn, "frozen_results", None)
            set_meta(conn, "presentation", updated)
            event(conn, "presentation_" + body.action, session["name"],
                  before={**saved, "scores_frozen": was_frozen},
                  after={**updated, "scores_frozen": get_meta(conn, "settings")["frozen"]})
            result = projector_frame(conn, build_board, stamp)
            return finish_mutation(conn, session, context, fingerprint, result)
