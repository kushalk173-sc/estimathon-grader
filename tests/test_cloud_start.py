from contextlib import closing
import sqlite3

import pytest
from fastapi.testclient import TestClient

import cloud_start


@pytest.fixture
def cloud(tmp_path, monkeypatch):
    volume = tmp_path / "volume"
    volume.mkdir()
    monkeypatch.setattr(cloud_start, "VOLUME_PATH", volume)
    settings = {
        "RAILWAY_VOLUME_MOUNT_PATH": str(volume),
        "ESTIMATHON_DB": str(volume / "contest.db"),
        "PORT": "8080",
        "ESTIMATHON_ADMIN_CODE": "Admin-test-code-0123456789abcdef",
        "ESTIMATHON_GRADER_CODE": "Grader-test-code-0123456789abcdef",
        "ESTIMATHON_SEED_DEMO": "0",
    }
    for key, value in settings.items():
        monkeypatch.setenv(key, value)
    return settings, volume


def rows(path, query):
    with closing(sqlite3.connect(path)) as connection:
        return connection.execute(query).fetchall()


def test_valid_config_checks_volume_without_creating_database(cloud):
    settings, volume = cloud
    assert cloud_start.configuration(settings) == (volume / "contest.db", 8080, False)
    assert list(volume.iterdir()) == []


@pytest.mark.parametrize(("key", "value"), [
    ("RAILWAY_VOLUME_MOUNT_PATH", ""),
    ("RAILWAY_VOLUME_MOUNT_PATH", "/wrong-volume"),
    ("ESTIMATHON_DB", ""),
    ("ESTIMATHON_DB", "/tmp/contest.db"),
    ("PORT", ""),
    ("PORT", "abc"),
    ("PORT", "0"),
    ("PORT", "65536"),
    ("ESTIMATHON_ADMIN_CODE", ""),
    ("ESTIMATHON_ADMIN_CODE", "short"),
    ("ESTIMATHON_GRADER_CODE", "not valid " * 4),
    ("ESTIMATHON_GRADER_CODE", "x" * 101),
    ("ESTIMATHON_SEED_DEMO", "true"),
])
def test_bad_config_fails_before_opening_database(cloud, monkeypatch, key, value):
    _, volume = cloud
    monkeypatch.setenv(key, value)
    with pytest.raises(RuntimeError):
        cloud_start.build_app()
    assert list(volume.iterdir()) == []


def test_same_admin_and_grader_code_rejected(cloud):
    settings, _ = cloud
    settings["ESTIMATHON_GRADER_CODE"] = settings["ESTIMATHON_ADMIN_CODE"]
    with pytest.raises(RuntimeError, match="distinct"):
        cloud_start.configuration(settings)


def test_missing_volume_does_not_create_directory(cloud):
    settings, volume = cloud
    volume.rmdir()
    with pytest.raises(RuntimeError, match="unavailable"):
        cloud_start.configuration(settings)
    assert not volume.exists()


def test_unwritable_volume_stops_before_database_creation(cloud, monkeypatch):
    settings, volume = cloud

    def denied(**kwargs):
        raise PermissionError("not writable")

    monkeypatch.setattr(cloud_start.tempfile, "TemporaryFile", denied)
    with pytest.raises(RuntimeError, match="not writable"):
        cloud_start.configuration(settings)
    assert not (volume / "contest.db").exists()


def test_default_start_has_no_practice_data(cloud):
    _, volume = cloud
    app, port = cloud_start.build_app()
    assert app.state.db_path == volume / "contest.db"
    assert app.state.port == port == 8080
    assert rows(app.state.db_path, "SELECT count(*) FROM teams") == [(0,)]


def test_seeded_data_and_session_survive_restart_without_reseeding(cloud, monkeypatch, capsys):
    settings, volume = cloud
    monkeypatch.setenv("ESTIMATHON_SEED_DEMO", "1")
    app, _ = cloud_start.build_app()
    with TestClient(app) as client:
        response = client.post("/api/login", json={"name": "Cloud test", "code": settings["ESTIMATHON_ADMIN_CODE"]})
        assert response.status_code == 200
        headers = {"Authorization": "Bearer " + response.json()["token"]}
        before = rows(volume / "contest.db", "SELECT * FROM slips ORDER BY id")
        assert len(before) > 100
        assert rows(volume / "contest.db", "SELECT count(*) FROM teams") == [(60,)]
    restarted, _ = cloud_start.build_app()
    with TestClient(restarted) as client:
        assert client.get("/api/state", headers=headers).status_code == 200
    assert rows(volume / "contest.db", "SELECT * FROM slips ORDER BY id") == before
    captured = capsys.readouterr()
    assert settings["ESTIMATHON_ADMIN_CODE"] not in captured.out + captured.err
    assert settings["ESTIMATHON_GRADER_CODE"] not in captured.out + captured.err


def test_existing_empty_database_is_never_automatically_seeded(cloud, monkeypatch):
    _, volume = cloud
    cloud_start.build_app()
    monkeypatch.setenv("ESTIMATHON_SEED_DEMO", "1")
    cloud_start.build_app()
    assert rows(volume / "contest.db", "SELECT count(*) FROM teams") == [(0,)]


def test_main_serves_one_worker_without_logging_codes(cloud, monkeypatch, capsys):
    settings, _ = cloud
    calls = []
    monkeypatch.setattr(cloud_start.os, "umask", lambda value: 0)
    monkeypatch.setattr(cloud_start.uvicorn, "run", lambda app, **kwargs: calls.append(kwargs))
    cloud_start.main()
    assert calls == [{
        "host": "0.0.0.0", "port": 8080, "workers": 1,
        "proxy_headers": False, "timeout_graceful_shutdown": 20, "access_log": False,
    }]
    captured = capsys.readouterr()
    assert settings["ESTIMATHON_ADMIN_CODE"] not in captured.out + captured.err
    assert settings["ESTIMATHON_GRADER_CODE"] not in captured.out + captured.err
