from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from werkzeug.security import generate_password_hash

from app import create_app
import app.models.models as models


ROLE_KEYS = (
    "ESTAGIO_USERNAME", "ESTAGIO_PASSWORD_HASH",
    "BOLSA_USERNAME", "BOLSA_PASSWORD_HASH",
    "GESTOR_USERNAME", "GESTOR_PASSWORD_HASH",
)


def build_app(tmp_path, monkeypatch, **environment):
    models.DB_PATH = str(tmp_path / "test.db")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("ORIGIN_TOKEN", raising=False)
    for key in ROLE_KEYS:
        monkeypatch.delenv(key, raising=False)
    for key, value in environment.items():
        monkeypatch.setenv(key, value)
    app = create_app()
    app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    return app


def login(client, role, username, password="test-password"):
    return client.post(
        f"/login?role={role}",
        data={"role": role, "username": username, "password": password},
        follow_redirects=True,
    )


def test_health_endpoint_is_available(tmp_path, monkeypatch):
    client = build_app(tmp_path, monkeypatch).test_client()
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.get_json() == {"status": "ok"}


def test_local_dashboard_works_with_sqlite(tmp_path, monkeypatch):
    client = build_app(tmp_path, monkeypatch).test_client()
    assert client.get("/").status_code == 200


def test_security_headers_are_present(tmp_path, monkeypatch):
    client = build_app(tmp_path, monkeypatch).test_client()
    response = client.get("/healthz")
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["Cache-Control"] == "no-store"


def test_estagio_user_cannot_open_bolsa_workspace(tmp_path, monkeypatch):
    client = build_app(
        tmp_path, monkeypatch,
        ESTAGIO_USERNAME="estagio",
        ESTAGIO_PASSWORD_HASH=generate_password_hash("test-password"),
    ).test_client()
    assert client.get("/").status_code == 302
    response = login(client, "ESTAGIO", "estagio")
    assert response.status_code == 200
    assert client.get("/contratos?modalidade=BOLSA").status_code == 403
    assert client.get("/contratos?modalidade=ESTAGIO").status_code == 200


def test_manager_is_limited_to_aggregate_dashboard(tmp_path, monkeypatch):
    client = build_app(
        tmp_path, monkeypatch,
        GESTOR_USERNAME="gestor",
        GESTOR_PASSWORD_HASH=generate_password_hash("test-password"),
    ).test_client()
    response = login(client, "GESTOR", "gestor")
    assert response.status_code == 200
    assert b"Vis" in client.get("/").data
    assert client.get("/candidatos").status_code == 403
    assert client.get("/contratos").status_code == 403
    assert client.get("/unidades").status_code == 403


def test_role_credentials_are_not_interchangeable(tmp_path, monkeypatch):
    client = build_app(
        tmp_path, monkeypatch,
        ESTAGIO_USERNAME="estagio",
        ESTAGIO_PASSWORD_HASH=generate_password_hash("estagio-pass"),
        BOLSA_USERNAME="bolsa",
        BOLSA_PASSWORD_HASH=generate_password_hash("bolsa-pass"),
    ).test_client()
    response = client.post(
        "/login?role=BOLSA",
        data={"role": "BOLSA", "username": "estagio", "password": "estagio-pass"},
    )
    assert b"Usu" in response.data
    assert client.get("/").status_code == 302
