"""Reusable organizer answer-key editing without replacing the team roster."""
import hashlib
import json
import sqlite3

from fastapi import Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictInt

from .database import event, get_meta, read, records, snapshot_before_change, transaction
from .scoring import numeric_text


class AnswerValue(BaseModel):
    model_config = ConfigDict(extra="forbid")
    number: StrictInt = Field(ge=1, le=100)
    answer: str = Field(strict=True, min_length=1, max_length=200)


class AnswerKey(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answers: list[AnswerValue] = Field(min_length=1, max_length=100)
    version: str = Field(pattern=r"^[a-f0-9]{64}$")


def answer_key_state(conn):
    questions = records(conn, "questions")
    count = get_meta(conn, "settings")["question_count"]
    encoded = json.dumps([count, questions], sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {"contest_id": get_meta(conn, "contest_id"), "question_count": count,
            "questions": questions, "version": hashlib.sha256(encoded).hexdigest()}


def install_answer_key_routes(app, db_path, admin, mutation_headers, prepare_mutation, finish_mutation):
    @app.get("/api/answers")
    def answers(session=Depends(admin)):
        with read(db_path) as conn:
            return answer_key_state(conn)

    @app.put("/api/answers")
    def save_answers(body: AnswerKey, session=Depends(admin), context=Depends(mutation_headers)):
        if context["contest_id"] is None or context["key"] is None:
            raise HTTPException(422, "Refresh the answer key before saving it.")
        with transaction(db_path) as conn:
            fingerprint, replay = prepare_mutation(conn, session, context, "answer_key", body.model_dump())
            if replay is not None:
                return replay
            previous = answer_key_state(conn)
            if body.version != previous["version"]:
                raise HTTPException(409, "The answer key or question count changed on another screen. Reload the saved answers before editing again.")
            numbers = [item.number for item in body.answers]
            if sorted(numbers) != list(range(1, previous["question_count"] + 1)):
                raise HTTPException(422, f"Enter exactly one answer for every question from 1 to {previous['question_count']}.")
            try:
                values = {item.number: numeric_text(item.answer) for item in body.answers}
            except ValueError as error:
                raise HTTPException(422, str(error)) from None
            old = {q["number"]: q for q in previous["questions"]}
            if any(number > previous["question_count"] for number in old):
                raise HTTPException(409, "The saved key has questions outside the contest rules. Review the question count first.")
            updated = [{"number": number, "answer": values[number], "text": old.get(number, {}).get("text", "")}
                       for number in sorted(values)]
            backup = None
            if updated != previous["questions"]:
                try:
                    backup = snapshot_before_change(db_path, conn, "answer-key")
                except (OSError, RuntimeError, sqlite3.Error) as error:
                    raise HTTPException(503, "The answer key was not changed because its backup could not be saved. Retry after the host checks storage.") from error
                conn.executemany("""INSERT INTO questions(number,answer,text) VALUES (:number,:answer,:text)
                    ON CONFLICT(number) DO UPDATE SET answer=excluded.answer""", updated)
                event(conn, "answer_key_updated", session["name"], before=previous["questions"], after=updated)
            result = {**answer_key_state(conn), "changed": updated != previous["questions"], "backed_up": backup is not None}
            return finish_mutation(conn, session, context, fingerprint, result)
