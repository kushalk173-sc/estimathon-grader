import json
import os
import re
import secrets
import sqlite3
import threading
import uuid
import weakref
from contextlib import closing, contextmanager
from pathlib import Path
from datetime import datetime, timezone

DEFAULT_SETTINGS = {"contest_name": "Estimathon", "question_count": 13, "slip_limit": 18,
                    "base_score": 10, "miss_multiplier": 2, "frozen": False, "numbered_slips": True,
                    "ratio_rule": "floor"}

_write_locks = weakref.WeakValueDictionary()
_write_locks_guard = threading.Lock()


def _write_lock(path):
    key = os.path.normcase(str(Path(path).resolve()))
    with _write_locks_guard:
        lock = _write_locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _write_locks[key] = lock
        return lock


def now():
    return datetime.now(timezone.utc).isoformat()


def connect(path):
    conn = sqlite3.connect(str(path), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def initialize(path):
    bootstrap = {key: os.environ.get("ESTIMATHON_" + key.upper()) for key in ("admin_code", "grader_code")}
    if any(value is not None for value in bootstrap.values()):
        if not all(value and re.fullmatch(r"[A-Za-z0-9_-]{24,100}", value) for value in bootstrap.values()):
            raise ValueError("Provide both ESTIMATHON_ADMIN_CODE and ESTIMATHON_GRADER_CODE as 24 to 100 URL-safe characters.")
        if bootstrap["admin_code"] == bootstrap["grader_code"]:
            raise ValueError("Admin and grader bootstrap codes must be different.")
    else:
        bootstrap = {"admin_code": secrets.token_urlsafe(9), "grader_code": secrets.token_urlsafe(6)}
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(path)) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS teams(id INTEGER PRIMARY KEY, name TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS questions(number INTEGER PRIMARY KEY, answer TEXT NOT NULL, text TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS slips(
          id INTEGER PRIMARY KEY AUTOINCREMENT, team_id INTEGER NOT NULL REFERENCES teams(id),
          slip_number INTEGER NOT NULL, question INTEGER NOT NULL REFERENCES questions(number),
          low TEXT NOT NULL, high TEXT NOT NULL, grader TEXT NOT NULL, session_token TEXT NOT NULL,
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1,
          deleted INTEGER NOT NULL DEFAULT 0);
        CREATE UNIQUE INDEX IF NOT EXISTS unique_active_slip ON slips(team_id,slip_number) WHERE deleted=0;
        CREATE INDEX IF NOT EXISTS active_team_question ON slips(team_id,question) WHERE deleted=0;
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT NOT NULL,
          slip_id INTEGER, actor TEXT NOT NULL, created_at TEXT NOT NULL, before_json TEXT, after_json TEXT);
        CREATE TABLE IF NOT EXISTS idempotency(
          session_token TEXT NOT NULL, request_key TEXT NOT NULL, payload_hash TEXT NOT NULL,
          contest_id TEXT NOT NULL, response_json TEXT NOT NULL, created_at TEXT NOT NULL,
          PRIMARY KEY(session_token, request_key));
        CREATE TABLE IF NOT EXISTS paper_queue(
          id INTEGER PRIMARY KEY AUTOINCREMENT, team_id INTEGER NOT NULL REFERENCES teams(id),
          slip_number INTEGER NOT NULL, status TEXT NOT NULL, source TEXT NOT NULL DEFAULT 'intake',
          received_at TEXT, received_by TEXT, claimed_by TEXT, claim_session TEXT,
          version INTEGER NOT NULL DEFAULT 1, reason TEXT NOT NULL DEFAULT '',
          graded_slip_id INTEGER REFERENCES slips(id), created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE UNIQUE INDEX IF NOT EXISTS unique_active_paper ON paper_queue(team_id,slip_number) WHERE status!='void';
        CREATE UNIQUE INDEX IF NOT EXISTS one_claim_per_session ON paper_queue(claim_session) WHERE status='claimed';
        CREATE INDEX IF NOT EXISTS queue_fifo ON paper_queue(status,received_at,id);
        """)
        if "invalid_reason" not in {row["name"] for row in conn.execute("PRAGMA table_info(slips)")}:
            conn.execute("ALTER TABLE slips ADD COLUMN invalid_reason TEXT")
        for key, value in {"settings": DEFAULT_SETTINGS, "revision": 0, "contest_id": str(uuid.uuid4()),
                           **bootstrap}.items():
            # Bootstrap only: changing environment variables must never rotate
            # the codes or invalidate existing staff access on a restart.
            conn.execute("INSERT OR IGNORE INTO metadata VALUES (?,?)", (key, json.dumps(value)))
        settings = get_meta(conn, "settings")
        migrated_settings = {**DEFAULT_SETTINGS, **settings}
        if migrated_settings != settings:
            set_meta(conn, "settings", migrated_settings)
            changed(conn)
        if migrated_settings["numbered_slips"]:
            # Existing grades are not evidence of when a paper reached intake.
            # Preserve their history without fabricating a receipt timestamp.
            backfill_papers(conn)
        conn.commit()


def get_meta(conn, key, default=None):
    row = conn.execute("SELECT value FROM metadata WHERE key=?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default


def backfill_papers(conn):
    conn.execute("""INSERT INTO paper_queue(team_id,slip_number,status,source,graded_slip_id,created_at,updated_at)
        SELECT s.team_id,s.slip_number,'graded','legacy',s.id,s.created_at,s.updated_at
        FROM slips s WHERE s.deleted=0 AND NOT EXISTS
          (SELECT 1 FROM paper_queue p WHERE p.graded_slip_id=s.id AND p.status!='void')""")


def set_meta(conn, key, value):
    conn.execute("INSERT INTO metadata(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, json.dumps(value)))


def changed(conn):
    set_meta(conn, "revision", get_meta(conn, "revision", 0) + 1)
    set_meta(conn, "updated_at", now())


def event(conn, action, actor, before=None, after=None, slip_id=None):
    conn.execute("INSERT INTO events(action,slip_id,actor,created_at,before_json,after_json) VALUES (?,?,?,?,?,?)",
                 (action, slip_id, actor, now(), json.dumps(before) if before else None, json.dumps(after) if after else None))
    changed(conn)


@contextmanager
def transaction(path):
    # Queue writers in this process before entering SQLite's busy-retry loop.
    # SQLite still enforces transactions across processes; readers remain free
    # to use WAL concurrently. Weak references discard idle database locks.
    lock = _write_lock(path)
    with lock:
        conn = connect(path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


@contextmanager
def read(path):
    conn = connect(path)
    try:
        conn.execute("BEGIN")
        yield conn
    finally:
        conn.rollback()
        conn.close()


def records(conn, table):
    queries = {"teams": "SELECT * FROM teams ORDER BY id", "questions": "SELECT * FROM questions ORDER BY number",
               "slips": "SELECT * FROM slips WHERE deleted=0 ORDER BY id"}
    return [dict(row) for row in conn.execute(queries[table])]


def backup_database(path, destination=None):
    """Create a consistent standalone snapshot using SQLite's backup API.

    Callers may hold BEGIN IMMEDIATE on a *different* connection, before changing
    any rows, to make an exact pre-operation snapshot while blocking writers.
    """
    with closing(connect(path)) as source:
        with closing(sqlite3.connect(str(destination) if destination else ":memory:")) as target:
            source.backup(target)
            target.execute("PRAGMA journal_mode=DELETE")
            if target.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise sqlite3.DatabaseError("Backup integrity check failed.")
            target.commit()
            if destination is None:
                return target.serialize()


def snapshot_before_change(path, conn, action):
    """Save the current contest before clearing or replacing meaningful data."""
    if not conn.execute("SELECT 1 FROM teams UNION ALL SELECT 1 FROM questions UNION ALL SELECT 1 FROM slips UNION ALL SELECT 1 FROM events UNION ALL SELECT 1 FROM paper_queue LIMIT 1").fetchone():
        return None
    directory = Path(path).parent / "backups"
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    destination = directory / f"{Path(path).stem}-before-{action}-{stamp}-{uuid.uuid4().hex[:8]}.db"
    # Exclusive creation guarantees that a backup never replaces an existing file.
    with destination.open("xb"):
        pass
    try:
        backup_database(path, destination)
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    return str(destination.resolve())
