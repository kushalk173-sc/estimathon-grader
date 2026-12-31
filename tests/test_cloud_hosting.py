"""Public-host boundaries, using disposable databases and synthetic requests."""
import asyncio
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.main import LoginThrottle, RequestBodyLimit, create_app


ADMIN = "Admin_bootstrap_test_code_123456"
GRADER = "Grader_bootstrap_test_code_12345"
ORIGIN = "https://estimathon-example.up.railway.app"


@pytest.fixture(autouse=True)
def clean_host_environment(monkeypatch):
    for key in ("ESTIMATHON_ADMIN_CODE", "ESTIMATHON_GRADER_CODE", "ESTIMATHON_PUBLIC_ORIGIN"):
        monkeypatch.delenv(key, raising=False)


def bootstrap(monkeypatch):
    monkeypatch.setenv("ESTIMATHON_ADMIN_CODE", ADMIN)
    monkeypatch.setenv("ESTIMATHON_GRADER_CODE", GRADER)


def auth(client, code):
    result = client.post("/api/login", json={"name": "Cloud rehearsal", "code": code})
    assert result.status_code == 200, result.text
    return {"Authorization": "Bearer " + result.json()["token"]}


def test_bootstrap_and_restart_preserve_original_codes_and_sessions(tmp_path, monkeypatch):
    bootstrap(monkeypatch)
    path = tmp_path / "cloud.db"
    application = create_app(path)
    with TestClient(application) as client:
        headers = auth(client, ADMIN)
        assert client.get("/api/connection", headers=auth(client, GRADER)).status_code == 403
    monkeypatch.setenv("ESTIMATHON_ADMIN_CODE", "Replacement_admin_code_123456789")
    monkeypatch.setenv("ESTIMATHON_GRADER_CODE", "Replacement_grader_code_12345678")
    restarted = create_app(path)
    assert restarted.state.admin_code == ADMIN
    assert restarted.state.grader_code == GRADER
    with TestClient(restarted) as client:
        assert client.get("/api/state", headers=headers).status_code == 200
        assert client.post("/api/login", json={"name": "Wrong replacement", "code": "Replacement_admin_code_123456789"}).status_code == 401


@pytest.mark.parametrize("admin,grader", [
    (ADMIN, None), (None, GRADER), ("", GRADER), ("a" * 23, GRADER),
    ("a" * 101, GRADER), ("a" * 24 + "!", GRADER), (ADMIN, ADMIN),
    ("a" * 24 + "\n", GRADER), ("陈" * 24, GRADER),
])
def test_invalid_bootstrap_fails_without_creating_database(tmp_path, monkeypatch, admin, grader):
    for key, value in (("ESTIMATHON_ADMIN_CODE", admin), ("ESTIMATHON_GRADER_CODE", grader)):
        if value is not None:
            monkeypatch.setenv(key, value)
    target = tmp_path / "must-not-exist.db"
    with pytest.raises(ValueError):
        create_app(target)
    assert not target.exists()


def test_cloud_invite_uses_only_configured_origin_and_private_code(tmp_path, monkeypatch):
    bootstrap(monkeypatch)
    monkeypatch.setenv("ESTIMATHON_PUBLIC_ORIGIN", ORIGIN + "/")
    application = create_app(tmp_path / "cloud.db")
    with TestClient(application) as client:
        assert client.get("/api/connection").status_code == 401
        result = client.get("/api/connection", headers=auth(client, ADMIN)).json()
        assert result == {"urls": [ORIGIN], "grader_code": GRADER, "hosted": True}
        for url in (ORIGIN, ORIGIN + "/", ORIGIN + "/register", ORIGIN + "/register/"):
            response = client.get("/api/qr", params={"url": url})
            assert response.status_code == 200
            assert response.content.startswith(b"\x89PNG")
        for url in (ORIGIN + "//", ORIGIN + "/evil", ORIGIN + "?token=secret", ORIGIN + ".evil.test", "https://example.com", "http://127.0.0.1:8000"):
            assert client.get("/api/qr", params={"url": url}).status_code == 422
        assert client.get("/api/health").json() == {"ok": True, "version": "1.0.0"}
        for path in ("/api/health", "/api/scoreboard", "/api/team-results"):
            text = client.get(path).text
            assert ADMIN not in text and GRADER not in text


@pytest.mark.parametrize("url", [
    ORIGIN + "/register?name=secret", ORIGIN + "/register#section",
    ORIGIN + "/register//", ORIGIN + "/register/extra", ORIGIN + "/registration",
    ORIGIN + "/Register", ORIGIN + "/register/../", ORIGIN + "/%72egister",
    ORIGIN + ".evil.test/register", "https://example.com/register",
    ORIGIN.replace("https://", "https://user:pass@") + "/register",
    ORIGIN.replace("https://", "http://") + "/register",
])
def test_hosted_registration_qr_rejects_non_allowlisted_urls(tmp_path, monkeypatch, url):
    monkeypatch.setenv("ESTIMATHON_PUBLIC_ORIGIN", ORIGIN)
    application = create_app(tmp_path / "registration-qr.db")
    with TestClient(application) as client:
        before = client.get("/api/registration").json()
        assert client.get("/api/qr", params={"url": url}).status_code == 422
        assert client.get("/api/registration").json() == before


@pytest.mark.parametrize("origin", [
    "", "http://example.com", "https://example.com/path", "https://example.com?x=y",
    "https://example.com#fragment", "https://user:pass@example.com", "https://example.com:99999",
    "https://example.com\n", "https://example.com\\evil", "https://[bad]",
])
def test_invalid_public_origin_fails_before_database_creation(tmp_path, monkeypatch, origin):
    monkeypatch.setenv("ESTIMATHON_PUBLIC_ORIGIN", origin)
    target = tmp_path / "must-not-exist.db"
    with pytest.raises(ValueError):
        create_app(target)
    assert not target.exists()


def test_local_invites_remain_local(tmp_path):
    application = create_app(tmp_path / "local.db")
    with TestClient(application) as client:
        result = client.get("/api/connection", headers=auth(client, application.state.admin_code)).json()
        assert result["hosted"] is False
        assert all(url.startswith("http://") for url in result["urls"])
        assert client.get("/api/qr", params={"url": "http://127.0.0.1:8000"}).status_code == 200


def run_body_request(chunks, headers=(), path="/api/login"):
    called, sent, consumed = [], [], []

    async def downstream(scope, receive, send):
        called.append((await receive())["body"])
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    messages = iter({"type": "http.request", "body": chunk, "more_body": i < len(chunks) - 1} for i, chunk in enumerate(chunks))

    async def receive():
        message = next(messages)
        consumed.append(len(message["body"]))
        return message

    async def send(message):
        sent.append(message)

    asyncio.run(RequestBodyLimit(downstream)({"type": "http", "path": path, "headers": list(headers)}, receive, send))
    return next(message["status"] for message in sent if message["type"] == "http.response.start"), called, consumed


@pytest.mark.parametrize("headers", [(), ((b"content-length", b"1"),), ((b"content-length", b"65536"),)])
def test_streamed_body_limit_cannot_be_bypassed_by_content_length(headers):
    status, called, consumed = run_body_request([b"x" * 32768, b"y" * 32768, b"z", b"never-read"], headers)
    assert status == 413 and called == []
    assert consumed == [32768, 32768, 1]


def test_declared_oversize_is_rejected_before_reading_and_invalid_lengths_are_rejected():
    assert run_body_request([b"unused"], [(b"content-length", b"65537")]) == (413, [], [])
    for value in (b"-1", b"not-a-number", b"9" * 100):
        assert run_body_request([b"unused"], [(b"content-length", value)]) == (400, [], [])


def test_body_is_forwarded_intact_at_limit_and_workbook_has_larger_budget():
    status, called, _ = run_body_request([b"a" * 32768, b"b" * 32768])
    assert status == 200 and called == [b"a" * 32768 + b"b" * 32768]
    status, called, _ = run_body_request([b"a" * (6 * 1024 * 1024)], path="/api/import")
    assert status == 200 and len(called[0]) == 6 * 1024 * 1024
    assert run_body_request([b"a" * (6 * 1024 * 1024), b"z"], path="/api/import")[0] == 413


def test_real_app_rejects_large_json_then_allows_normal_login(tmp_path):
    application = create_app(tmp_path / "cloud.db")
    with TestClient(application) as client:
        response = client.post("/api/login", content=b" " * 65537, headers={"Content-Type": "application/json"})
        assert response.status_code == 413
        assert response.headers["Cache-Control"] == "no-store"
        auth(client, application.state.admin_code)


def test_concurrent_login_failures_have_one_exact_limit():
    throttle = LoginThrottle()

    def fail(_):
        try:
            throttle.check("shared-address", False)
            return 401
        except HTTPException as error:
            assert error.headers == {"Retry-After": "60"}
            return error.status_code

    with ThreadPoolExecutor(max_workers=16) as pool:
        statuses = list(pool.map(fail, range(60)))
    assert statuses.count(401) == 20 and statuses.count(429) == 40
    throttle.check("different-address", True)


def test_login_buckets_are_bounded_and_expired_addresses_are_removed(monkeypatch):
    stamp = [1000.0]
    monkeypatch.setattr("app.main.time.monotonic", lambda: stamp[0])
    throttle = LoginThrottle()
    for number in range(1024):
        throttle.check(str(number), False)
    with pytest.raises(HTTPException) as error:
        throttle.check("overflow", False)
    assert error.value.status_code == 429 and len(throttle.attempts) == 1024
    stamp[0] += 60
    throttle.check("fresh", False)
    assert list(throttle.attempts) == ["fresh"]
