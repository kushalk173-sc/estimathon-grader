"""Offline page assets and host-specific QR addresses use disposable contests."""
from fastapi.testclient import TestClient

from app import main


def test_only_lan_launcher_advertises_local_address(tmp_path, monkeypatch):
    monkeypatch.delenv("ESTIMATHON_PUBLIC_ORIGIN", raising=False)
    app = main.create_app(tmp_path / "local.db")
    app.state.port = 9080
    monkeypatch.setattr(main, "local_urls", lambda port: [
        f"http://192.168.8.12:{port}", f"http://127.0.0.1:{port}"
    ])
    with TestClient(app, base_url="http://localhost:9080", client=("127.0.0.1", 10000)) as client:
        assert "registration-origin" not in client.get("/scoreboard").text
        app.state.bind_host = "0.0.0.0"
        for path in ("/scoreboard", "/"):
            assert 'name="registration-origin" content="http://192.168.8.12:9080"' in client.get(path).text
        assert "registration-origin" not in client.get("http://192.168.8.12:9080/").text
    with TestClient(app, base_url="http://localhost:9080", client=("192.168.8.33", 10000)) as remote:
        assert "registration-origin" not in remote.get("/scoreboard").text


def test_hosted_address_and_local_reference_assets(tmp_path, monkeypatch):
    origin = "https://event.example.org"
    monkeypatch.setenv("ESTIMATHON_PUBLIC_ORIGIN", origin)
    app = main.create_app(tmp_path / "host.db")
    with TestClient(app) as client:
        assert f'name="registration-origin" content="{origin}"' in client.get("/scoreboard").text
        for path in ("/docs", "/redoc"):
            html = client.get(path).text
            assert "https://" not in html
            assert 'name="description"' in html and "/static/favicon.svg" in html
            assert 'href="/openapi.json"' in html
        for asset in ("redoc.standalone.js", "swagger-ui-bundle.js", "swagger-ui.css"):
            assert client.get("/reference-assets/" + asset).status_code == 200
        assert "/api/registration" in client.get("/openapi.json").json()["paths"]
