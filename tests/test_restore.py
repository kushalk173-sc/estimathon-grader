import sqlite3

import pytest

from run import restore_backup
from conftest import state, submit


def test_restore_to_new_database_preserves_all_data(contest, tmp_path):
    assert submit(contest, "1 1 1 100 100").status_code == 201
    snapshot = contest["client"].get("/api/backup", headers=contest["admin"])
    assert snapshot.status_code == 200
    source = tmp_path / "backup.db"
    source.write_bytes(snapshot.content)
    target = tmp_path / "restored.db"
    restore_backup(source, target)
    assert source.read_bytes() == snapshot.content
    with sqlite3.connect(target) as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert db.execute("SELECT COUNT(*) FROM slips").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 3


def test_restore_never_overwrites_existing_file(contest, tmp_path):
    target = tmp_path / "important.db"
    target.write_bytes(b"Do not overwrite")
    with pytest.raises(ValueError, match="new --db"):
        restore_backup(contest["app"].state.db_path, target)
    assert target.read_bytes() == b"Do not overwrite"


@pytest.mark.parametrize("kind", ["missing", "corrupt", "wrong_schema", "orphan_wal"])
def test_restore_rejects_unsafe_inputs(tmp_path, kind):
    source, target = tmp_path / "source.db", tmp_path / "target.db"
    if kind == "corrupt":
        source.write_bytes(b"not a database")
    elif kind in ("wrong_schema", "orphan_wal"):
        with sqlite3.connect(source) as db:
            db.execute("CREATE TABLE unrelated(value TEXT)")
        if kind == "orphan_wal":
            tmp_path.joinpath("target.db-wal").write_bytes(b"untouched")
    with pytest.raises(ValueError):
        restore_backup(source, target)
    assert not target.exists()
