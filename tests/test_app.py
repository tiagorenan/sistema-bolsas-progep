from werkzeug.security import generate_password_hash

from app import create_app
import app.models.models as models


def build_app(tmp_path, monkeypatch, **environment):
    models.DB_PATH = str(tmp_path / "test.db")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("APP_ENV", raising=False)
    for key in ("ADMIN_USERNAME", "ADMIN_PASSWORD_HASH", "ORIGIN_TOKEN"):
        monkeypatch.delenv(key, raising=False)
    for key, value in environment.items():
        monkeypatch.setenv(key, value)

    app = create_app()
    app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    return app


def test_health_endpoint_is_available(tmp_path, monkeypatch):
    client = build_app(tmp_path, monkeypatch).test_client()
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.get_json() == {"status": "ok"}


def test_dashboard_works_with_local_sqlite(tmp_path, monkeypatch):
    client = build_app(tmp_path, monkeypatch).test_client()
    response = client.get("/")
    assert response.status_code == 200


def test_security_headers_are_present(tmp_path, monkeypatch):
    client = build_app(tmp_path, monkeypatch).test_client()
    response = client.get("/healthz")
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["Cache-Control"] == "no-store"


def test_admin_login_protects_dashboard(tmp_path, monkeypatch):
    password_hash = generate_password_hash("test-password")
    client = build_app(
        tmp_path,
        monkeypatch,
        ADMIN_USERNAME="operator",
        ADMIN_PASSWORD_HASH=password_hash,
    ).test_client()

    assert client.get("/").status_code == 302
    assert "/login" in client.get("/").headers["Location"]

    response = client.post(
        "/login",
        data={"username": "operator", "password": "test-password"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert client.get("/").status_code == 200
