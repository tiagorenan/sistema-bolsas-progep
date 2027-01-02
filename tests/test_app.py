from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from werkzeug.security import generate_password_hash

import app as app_module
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


def seed_records():
    conn = models.get_conn()
    conn.execute(
        "INSERT INTO unidades (centro, nome, teto_estagios, teto_bolsas) VALUES (?,?,?,?)",
        ("CCEN", "Setor de Testes", 5, 4),
    )
    conn.execute(
        """INSERT INTO candidatos (nome, cpf, curso, modalidade, data_inscricao)
           VALUES (?,?,?,?,?)""",
        ("Candidato Estágio", "11111111111", "Computação", "ESTAGIO", "2026-01-10"),
    )
    conn.execute(
        """INSERT INTO candidatos (nome, cpf, curso, modalidade, data_inscricao)
           VALUES (?,?,?,?,?)""",
        ("Candidato Bolsa", "22222222222", "Sistemas", "BOLSA", "2026-01-11"),
    )
    conn.execute(
        """INSERT INTO contratos
           (candidato_id, unidade_id, modalidade, data_inicio, status, valor_bolsa)
           VALUES (1,1,'ESTAGIO','2026-02-01','ATIVO',900)"""
    )
    conn.commit()
    conn.close()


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


def test_security_headers_are_present(tmp_path, monkeypatch):
    client = build_app(tmp_path, monkeypatch).test_client()
    response = client.get("/healthz")
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["Cache-Control"] == "no-store"


def test_all_staff_screens_render_locally(tmp_path, monkeypatch):
    app = build_app(tmp_path, monkeypatch)
    seed_records()
    client = app.test_client()

    paths = [
        "/", "/login", "/candidatos", "/candidatos/novo",
        "/candidatos/1/editar", "/contratos", "/contratos/novo",
        "/contratos/1", "/convocacoes", "/convocacoes?unidade_id=1",
        "/unidades", "/api/cpf_check/11111111111/ESTAGIO",
        "/api/vagas/1/ESTAGIO",
    ]
    for path in paths:
        response = client.get(path)
        assert response.status_code == 200, f"{path}: {response.status_code}"


def test_contract_detail_declaration_and_attendance_work(tmp_path, monkeypatch):
    app = build_app(tmp_path, monkeypatch)
    seed_records()
    client = app.test_client()

    pdf = client.get("/contratos/1/declaracao/vinculo")
    assert pdf.status_code == 200
    assert pdf.mimetype == "application/pdf"

    attendance = client.post(
        "/frequencia/1",
        data={"mes_ref": "DEZEMBRO/2026", "status_freq": "ENVIOU", "oficio": "001"},
    )
    assert attendance.status_code == 302
    conn = models.get_conn()
    row = conn.execute("SELECT status_freq FROM frequencias WHERE contrato_id=1").fetchone()
    conn.close()
    assert row["status_freq"] == "ENVIOU"


def test_local_dashboard_works_with_sqlite(tmp_path, monkeypatch):
    client = build_app(tmp_path, monkeypatch).test_client()
    assert client.get("/").status_code == 200


def test_estagio_user_cannot_open_bolsa_workspace(tmp_path, monkeypatch):
    app = build_app(
        tmp_path, monkeypatch,
        ESTAGIO_USERNAME="estagio",
        ESTAGIO_PASSWORD_HASH=generate_password_hash("test-password"),
    )
    seed_records()
    client = app.test_client()
    assert client.get("/").status_code == 302
    assert login(client, "ESTAGIO", "estagio").status_code == 200
    assert client.get("/contratos?modalidade=BOLSA").status_code == 403
    assert client.get("/api/vagas/1/BOLSA").status_code == 403
    assert client.get("/contratos/1").status_code == 200
    assert client.get("/contratos/2").status_code == 404


def test_bolsa_user_sees_only_bolsa_candidates(tmp_path, monkeypatch):
    app = build_app(
        tmp_path, monkeypatch,
        BOLSA_USERNAME="bolsa",
        BOLSA_PASSWORD_HASH=generate_password_hash("test-password"),
    )
    seed_records()
    client = app.test_client()
    assert login(client, "BOLSA", "bolsa").status_code == 200
    response = client.get("/candidatos")
    assert b"Candidato Bolsa" in response.data
    assert b"Candidato Est" not in response.data
    assert client.get("/contratos/1").status_code == 404


def test_manager_is_limited_to_aggregate_dashboard(tmp_path, monkeypatch):
    app = build_app(
        tmp_path, monkeypatch,
        GESTOR_USERNAME="gestor",
        GESTOR_PASSWORD_HASH=generate_password_hash("test-password"),
    )
    seed_records()
    client = app.test_client()
    assert login(client, "GESTOR", "gestor").status_code == 200
    response = client.get("/")
    assert b"Vis" in response.data
    assert b"11111111111" not in response.data
    assert b"Candidato Est" not in response.data
    for path in ("/candidatos", "/contratos", "/unidades", "/convocacoes"):
        assert client.get(path).status_code == 403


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



def test_user_can_update_own_profile_and_password(tmp_path, monkeypatch):
    app = build_app(
        tmp_path, monkeypatch,
        ESTAGIO_USERNAME="estagio",
        ESTAGIO_PASSWORD_HASH=generate_password_hash("current-password"),
    )
    client = app.test_client()
    assert login(client, "ESTAGIO", "estagio", "current-password").status_code == 200

    page = client.get("/perfil")
    assert page.status_code == 200
    assert b"Dados da conta" in page.data

    updated = client.post("/perfil", data={
        "display_name": "Fernanda Silva",
        "username": "fernanda.silva",
        "current_password": "current-password",
        "new_password": "nova-senha-segura-2026",
        "confirm_password": "nova-senha-segura-2026",
    }, follow_redirects=True)
    assert updated.status_code == 200
    assert b"Fernanda Silva" in updated.data

    client.post("/logout")
    assert client.post("/login?role=ESTAGIO", data={
        "role": "ESTAGIO", "username": "fernanda.silva",
        "password": "nova-senha-segura-2026",
    }).status_code == 302


def test_profile_requires_current_password_and_preserves_role(tmp_path, monkeypatch):
    app = build_app(
        tmp_path, monkeypatch,
        BOLSA_USERNAME="bolsa",
        BOLSA_PASSWORD_HASH=generate_password_hash("current-password"),
    )
    client = app.test_client()
    login(client, "BOLSA", "bolsa", "current-password")

    rejected = client.post("/perfil", data={
        "display_name": "Responsável Bolsa",
        "username": "bolsa",
        "current_password": "wrong-password",
        "new_password": "",
        "confirm_password": "",
    }, follow_redirects=True)
    assert b"A senha atual n" in rejected.data

    conn = models.get_conn()
    row = conn.execute("SELECT role, display_name FROM usuarios_sistema").fetchone()
    conn.close()
    assert row["role"] == "BOLSA"
    assert row["display_name"] == "bolsa"



def test_verified_email_can_reset_password(tmp_path, monkeypatch):
    app = build_app(
        tmp_path, monkeypatch,
        ESTAGIO_USERNAME="estagio",
        ESTAGIO_PASSWORD_HASH=generate_password_hash("current-password"),
        PUBLIC_BASE_URL="https://sugeb.example",
    )
    sent = []
    monkeypatch.setattr(
        app_module, "_send_account_email",
        lambda to, subject, html_body, text_body: sent.append((to, subject, html_body, text_body)) or True,
    )
    client = app.test_client()
    login(client, "ESTAGIO", "estagio", "current-password")

    client.post("/perfil", data={
        "display_name": "Responsável Estágio",
        "username": "estagio",
        "email": "responsavel@example.com",
        "current_password": "current-password",
    })
    assert sent[-1][0] == "responsavel@example.com"
    verify_match = re.search(r"https://sugeb\.example(/confirmar-email/[^ .]+)", sent[-1][3])
    assert verify_match
    verify_path = verify_match.group(1)
    verify_page = client.get(verify_path)
    assert verify_page.status_code == 200
    assert b"Confirmar meu e-mail" in verify_page.data
    assert client.post(verify_path).status_code == 200

    client.post("/esqueci-senha", data={"email": "responsavel@example.com"})
    reset_match = re.search(r"https://sugeb\.example(/redefinir-senha/[^ .]+)", sent[-1][3])
    assert reset_match
    reset_path = reset_match.group(1)
    assert b"Criar nova senha" in client.get(reset_path).data

    changed = client.post(reset_path, data={
        "new_password": "senha-nova-segura-2026",
        "confirm_password": "senha-nova-segura-2026",
    })
    assert changed.status_code == 302
    login_response = client.post("/login?role=ESTAGIO", data={
        "role": "ESTAGIO",
        "username": "estagio",
        "password": "senha-nova-segura-2026",
    })
    assert login_response.status_code == 302
    assert b"Link inv" in client.get(reset_path).data



def test_account_email_uses_authenticated_smtp_when_resend_not_configured(monkeypatch):
    import smtplib

    sent = {}

    class FakeSMTP:
        def __init__(self, host, port, timeout, context):
            sent["connection"] = (host, port, timeout)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def login(self, username, password):
            sent["login"] = (username, password)

        def send_message(self, message):
            sent["message"] = message

    monkeypatch.delenv("RESEND_API_KEY", raising=False)
    monkeypatch.delenv("MAIL_FROM", raising=False)
    monkeypatch.setenv("SMTP_HOST", "smtp.gmail.com")
    monkeypatch.setenv("SMTP_PORT", "465")
    monkeypatch.setenv("SMTP_USERNAME", "demo.sender@gmail.com")
    monkeypatch.setenv("SMTP_PASSWORD", "test-app-password")
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)

    assert app_module._send_account_email(
        "recipient@example.com", "Teste", "<p>HTML</p>", "Texto"
    )
    assert sent["connection"] == ("smtp.gmail.com", 465, 12)
    assert sent["login"] == ("demo.sender@gmail.com", "test-app-password")
    assert sent["message"]["To"] == "recipient@example.com"


def test_staff_can_create_department_and_vacancy(tmp_path, monkeypatch):
    app = build_app(tmp_path, monkeypatch,
        ESTAGIO_USERNAME="estagio",
        ESTAGIO_PASSWORD_HASH=generate_password_hash("test-password"))
    client = app.test_client()
    login(client, "ESTAGIO", "estagio")
    response = client.post("/unidades", data={
        "centro": "cin", "nome": "Departamento de Testes", "teto_modalidade": "3"
    }, follow_redirects=True)
    assert response.status_code == 200
    conn = models.get_conn()
    unit = conn.execute("SELECT * FROM unidades WHERE nome=?", ("Departamento de Testes",)).fetchone()
    assert unit["centro"] == "CIN" and unit["teto_estagios"] == 3
    conn.close()
    response = client.post("/vagas/novo", data={
        "unidade_id": str(unit["id"]), "descricao": "Vaga de demonstração"
    }, follow_redirects=True)
    assert response.status_code == 200
    conn = models.get_conn()
    vacancy = conn.execute("SELECT * FROM vagas WHERE unidade_id=?", (unit["id"],)).fetchone()
    assert vacancy["modalidade"] == "ESTAGIO" and vacancy["status"] == "ABERTA"
    conn.close()
    response = client.post(f"/vagas/{vacancy['id']}/editar", data={
        "status": "EM_SELECAO", "descricao": "Vaga em triagem"
    })
    assert response.status_code == 302
    conn = models.get_conn()
    updated = conn.execute("SELECT status FROM vagas WHERE id=?", (vacancy["id"],)).fetchone()
    assert updated["status"] == "EM_SELECAO"
    conn.close()


def test_bolsa_user_cannot_update_estagio_vacancy(tmp_path, monkeypatch):
    app = build_app(tmp_path, monkeypatch,
        BOLSA_USERNAME="bolsa",
        BOLSA_PASSWORD_HASH=generate_password_hash("test-password"))
    seed_records()
    conn = models.get_conn()
    conn.execute("INSERT INTO vagas (unidade_id, modalidade, status) VALUES (1,'ESTAGIO','ABERTA')")
    conn.commit()
    conn.close()
    client = app.test_client()
    login(client, "BOLSA", "bolsa")
    assert client.post("/vagas/1/editar", data={
        "status": "OCUPADA", "descricao": "Alteração indevida"
    }).status_code == 404
    conn = models.get_conn()
    row = conn.execute("SELECT status FROM vagas WHERE id=1").fetchone()
    assert row["status"] == "ABERTA"
    conn.close()


def test_csv_import_maps_google_forms_headers_and_skips_duplicates(tmp_path, monkeypatch):
    from io import BytesIO
    app = build_app(tmp_path, monkeypatch,
        ESTAGIO_USERNAME="estagio",
        ESTAGIO_PASSWORD_HASH=generate_password_hash("test-password"))
    client = app.test_client()
    login(client, "ESTAGIO", "estagio")
    payload = (
        "Carimbo de data/hora,Nome completo,CPF,Curso,Modalidade de concorrência\n"
        "2026-01-02 09:30:00,Candidata Importada,12345678901,Administração,PPI\n"
        "2026-01-02 09:30:00,Candidata Importada,12345678901,Administração,PPI\n"
    ).encode("utf-8")
    response = client.post("/candidatos/importar", data={
        "arquivo": (BytesIO(payload), "inscricoes.csv")
    }, content_type="multipart/form-data", follow_redirects=True)
    assert response.status_code == 200
    assert b"1 inserido(s)" in response.data
    assert b"1 duplicado(s)" in response.data
    conn = models.get_conn()
    rows = conn.execute("SELECT * FROM candidatos WHERE cpf='12345678901'").fetchall()
    assert len(rows) == 1
    assert rows[0]["data_inscricao"].startswith("2026-01-02")
    assert rows[0]["modalidade_cota"] == "PPI"
    conn.close()


def test_active_contract_blocks_same_cpf_even_in_same_unit(tmp_path, monkeypatch):
    build_app(tmp_path, monkeypatch)
    seed_records()
    assert models.cpf_ativo_em_outro_setor("11111111111", "ESTAGIO", 1) is True


def test_bolsa_recommendation_returns_two_chronological_candidates_and_excludes_rejected_unit(tmp_path, monkeypatch):
    app = build_app(tmp_path, monkeypatch,
        BOLSA_USERNAME="bolsa",
        BOLSA_PASSWORD_HASH=generate_password_hash("test-password"))
    seed_records()
    conn = models.get_conn()
    conn.execute("""INSERT INTO candidatos (nome, cpf, curso, modalidade, data_inscricao)
                    VALUES ('Candidata Rejeitada', '33333333333', 'Sistemas', 'BOLSA', '2026-01-01')""")
    conn.execute("""INSERT INTO candidatos (nome, cpf, curso, modalidade, data_inscricao)
                    VALUES ('Candidata Prioridade 2', '44444444444', 'Sistemas', 'BOLSA', '2026-01-02')""")
    conn.execute("""INSERT INTO candidatos (nome, cpf, curso, modalidade, data_inscricao)
                    VALUES ('Candidata Prioridade 3', '55555555555', 'Sistemas', 'BOLSA', '2026-01-03')""")
    rejected_id = conn.execute("SELECT id FROM candidatos WHERE cpf='33333333333'").fetchone()["id"]
    conn.execute("""INSERT INTO rejeicoes (candidato_id, unidade_id, motivo, data_rejeicao)
                    VALUES (?, 1, 'Perfil não aderente', '2026-01-04')""", (rejected_id,))
    conn.commit()
    conn.close()
    client = app.test_client()
    login(client, "BOLSA", "bolsa")
    response = client.get("/convocacoes?unidade_id=1&curso=Sistemas")
    assert response.status_code == 200
    assert b"Candidata Rejeitada" not in response.data
    assert b"Candidata Prioridade 2" in response.data
    assert b"Candidata Prioridade 3" in response.data
    assert b"Candidato Bolsa" not in response.data


def test_bolsa_queue_requires_course_to_avoid_global_top_two(tmp_path, monkeypatch):
    app = build_app(tmp_path, monkeypatch,
        BOLSA_USERNAME="bolsa",
        BOLSA_PASSWORD_HASH=generate_password_hash("test-password"))
    seed_records()
    conn = models.get_conn()
    conn.execute("""INSERT INTO candidatos (nome, cpf, curso, modalidade, data_inscricao)
                    VALUES ('Candidata 1', '66666666666', 'Administração', 'BOLSA', '2026-01-01')""")
    conn.execute("""INSERT INTO candidatos (nome, cpf, curso, modalidade, data_inscricao)
                    VALUES ('Candidata 2', '77777777777', 'Administração', 'BOLSA', '2026-01-02')""")
    conn.commit()
    conn.close()
    client = app.test_client()
    login(client, "BOLSA", "bolsa")
    response = client.get("/convocacoes?unidade_id=1")
    assert response.status_code == 200
    assert b"Candidata 1" not in response.data
    assert b"Candidata 2" not in response.data


def test_quota_prevents_extra_active_allocation(tmp_path, monkeypatch):
    app = build_app(tmp_path, monkeypatch,
        ESTAGIO_USERNAME="estagio",
        ESTAGIO_PASSWORD_HASH=generate_password_hash("test-password"))
    seed_records()
    conn = models.get_conn()
    conn.execute("UPDATE unidades SET teto_estagios=1 WHERE id=1")
    conn.execute(
        "INSERT INTO candidatos (nome, cpf, curso, modalidade, data_inscricao) VALUES (?,?,?,?,?)",
        ("Candidata extra", "88888888888", "Computação", "ESTAGIO", "2026-02-01"),
    )
    conn.commit()
    conn.close()
    client = app.test_client()
    login(client, "ESTAGIO", "estagio")
    response = client.post("/contratos/novo", data={
        "cpf_busca": "88888888888", "unidade_id": "1",
        "data_inicio": "2026-03-01", "data_fim": "",
    }, follow_redirects=True)
    assert response.status_code == 200
    assert b"teto de vagas" in response.data


def test_legal_milestones_use_calendar_months_and_clamp_month_end():
    from datetime import date
    assert models._adicionar_meses(date(2025, 1, 31), 1) == date(2025, 2, 28)
    assert models._adicionar_meses(date(2024, 1, 31), 1) == date(2024, 2, 29)
    assert models._adicionar_meses(date(2026, 3, 15), 11) == date(2027, 2, 15)
    assert models._adicionar_meses(date(2026, 3, 15), 23) == date(2028, 2, 15)


def test_legal_alerts_ignore_invalid_start_dates_without_crashing(tmp_path, monkeypatch):
    build_app(tmp_path, monkeypatch)
    conn = models.get_conn()
    conn.execute("INSERT INTO unidades (centro,nome,teto_estagios,teto_bolsas) VALUES ('CCEN','Setor',2,2)")
    conn.execute("INSERT INTO candidatos (nome,cpf,curso,modalidade,data_inscricao) VALUES ('Pessoa','99999999999','Computação','ESTAGIO','2026-01-01')")
    conn.execute("""INSERT INTO contratos (candidato_id,unidade_id,modalidade,data_inicio,status)
                    VALUES (1,1,'ESTAGIO','data-invalida','ATIVO')""")
    conn.commit()
    conn.close()
    assert models.calcular_alertas() == []


def test_contract_deadline_colors_are_calculated_automatically(tmp_path, monkeypatch):
    from datetime import date as real_date

    class Today(real_date):
        @classmethod
        def today(cls):
            return cls(2026, 1, 1)

    build_app(tmp_path, monkeypatch)
    monkeypatch.setattr(models, "date", Today)
    conn = models.get_conn()
    conn.execute("INSERT INTO unidades (centro,nome,teto_estagios,teto_bolsas) VALUES ('CCEN','Prazos',10,10)")
    samples = [
        ("Regular", "30000000001", "2025-12-15", None, "NAO"),
        ("Renovar", "30000000002", "2025-01-15", None, "NAO"),
        ("Prorrogado", "30000000003", "2025-01-01", "2026-12-31", "SIM"),
        ("Limite", "30000000004", "2024-01-15", "2026-01-15", "SIM"),
        ("Vencido", "30000000005", "2024-12-31", None, "NAO"),
    ]
    for nome, cpf, inicio, fim, renovacao in samples:
        conn.execute(
            "INSERT INTO candidatos (nome,cpf,curso,modalidade,data_inscricao) VALUES (?,?,?,'ESTAGIO','2025-01-01')",
            (nome, cpf, "Computação"),
        )
        candidato_id = conn.execute("SELECT id FROM candidatos WHERE cpf=?", (cpf,)).fetchone()[0]
        conn.execute(
            """INSERT INTO contratos
               (candidato_id,unidade_id,modalidade,data_inicio,data_fim,renovacao,status)
               VALUES (?,1,'ESTAGIO',?,?,?,'ATIVO')""",
            (candidato_id, inicio, fim, renovacao),
        )
    conn.commit()
    conn.close()

    por_nome = {item["nome"]: item for item in models.calcular_prazos("ESTAGIO")}
    assert por_nome["Regular"]["cor_prazo"] == "VERDE"
    assert por_nome["Renovar"]["cor_prazo"] == "AMARELO"
    assert por_nome["Prorrogado"]["cor_prazo"] == "AZUL"
    assert por_nome["Limite"]["cor_prazo"] == "LARANJA"
    assert por_nome["Vencido"]["cor_prazo"] == "VERMELHO"


def test_prorrogacao_records_actual_end_date_and_rejects_more_than_24_months(tmp_path, monkeypatch):
    app = build_app(tmp_path, monkeypatch)
    seed_records()
    client = app.test_client()

    ok = client.post(
        "/contratos/1/prorrogar",
        data={"modo": "automatico", "documento_aditivo": "Aditivo fictício 01"},
        follow_redirects=True,
    )
    assert ok.status_code == 200
    conn = models.get_conn()
    contrato = conn.execute("SELECT renovacao,data_fim,observacoes FROM contratos WHERE id=1").fetchone()
    assert contrato["renovacao"] == "SIM"
    assert contrato["data_fim"] == "2028-02-01"
    assert "Aditivo fictício 01" in contrato["observacoes"]
    conn.close()

    invalido = client.post(
        "/contratos/1/prorrogar",
        data={"modo": "manual", "data_fim": "2028-02-02"},
        follow_redirects=True,
    )
    assert invalido.status_code == 200
    conn = models.get_conn()
    contrato = conn.execute("SELECT data_fim FROM contratos WHERE id=1").fetchone()
    assert contrato["data_fim"] == "2028-02-01"
    conn.close()


def test_renewal_pending_notice_cycle_and_confirmation(tmp_path, monkeypatch):
    app = build_app(tmp_path, monkeypatch,
        ESTAGIO_USERNAME="estagio",
        ESTAGIO_PASSWORD_HASH=generate_password_hash("test-password"))
    seed_records()
    conn = models.get_conn()
    conn.execute("UPDATE contratos SET data_inicio='2025-12-27',data_fim=NULL WHERE id=1")
    conn.execute("UPDATE unidades SET responsavel_email='responsavel@ufpe.br' WHERE id=1")
    conn.commit()
    conn.close()
    client = app.test_client()
    login(client, "ESTAGIO", "estagio")

    page = client.get("/estagios/pendencias-renovacao")
    assert page.status_code == 200
    assert "Renovação (12 meses)".encode("utf-8") in page.data
    assert "Solicitação de Confirmação de Renovação de Estágio".encode("utf-8") in page.data

    sent = client.post("/estagios/pendencias-renovacao/1/registrar-envio", follow_redirects=True)
    assert sent.status_code == 200
    conn = models.get_conn()
    notice = conn.execute("SELECT quantidade,ciclo,ultimo_envio_em FROM avisos_renovacao WHERE contrato_id=1").fetchone()
    assert notice["quantidade"] == 1
    assert notice["ciclo"] == "12"
    assert notice["ultimo_envio_em"]

    confirmed = client.post("/estagios/pendencias-renovacao/1/confirmar",
        data={"confirmacao":"RENOVACAO"}, follow_redirects=True)
    assert confirmed.status_code == 200
    contract = conn.execute("SELECT renovacao,data_fim FROM contratos WHERE id=1").fetchone()
    notice = conn.execute("SELECT quantidade,ciclo,confirmacao FROM avisos_renovacao WHERE contrato_id=1").fetchone()
    assert contract["renovacao"] == "SIM"
    assert contract["data_fim"] == "2027-12-27"
    assert notice["quantidade"] == 0
    assert notice["ciclo"] == "24"
    assert notice["confirmacao"] is None
    conn.close()
    assert "Nenhuma pendência de renovação".encode("utf-8") in confirmed.data


def test_renewal_closure_confirmation_changes_active_color(tmp_path, monkeypatch):
    from datetime import date as real_date
    import app.routes.main as main_routes

    class Today(real_date):
        @classmethod
        def today(cls):
            # Um dia antes do fim da vigência: deve permanecer na lista com a cor de encerramento confirmado.
            return cls(2026, 12, 26)

    app = build_app(tmp_path, monkeypatch,
        ESTAGIO_USERNAME="estagio",
        ESTAGIO_PASSWORD_HASH=generate_password_hash("test-password"))
    seed_records()
    monkeypatch.setattr(models, "date", Today)
    monkeypatch.setattr(main_routes, "date", Today)
    conn = models.get_conn()
    conn.execute("UPDATE contratos SET data_inicio='2025-12-27',data_fim=NULL WHERE id=1")
    conn.commit()
    conn.close()
    client = app.test_client()
    login(client, "ESTAGIO", "estagio")
    result = client.post("/estagios/pendencias-renovacao/1/confirmar",
        data={"confirmacao":"ENCERRAMENTO"}, follow_redirects=True)
    assert result.status_code == 200
    prazo = {x["id"]:x for x in models.calcular_prazos("ESTAGIO")}[1]
    assert prazo["cor_prazo"] == "CINZA_AZULADO"
    assert prazo["confirmacao_centro"] == "ENCERRAMENTO"


def test_confirmed_closure_auto_ends_contract_and_releases_active_quota(tmp_path, monkeypatch):
    from datetime import date as real_date
    import app.routes.main as main_routes

    class Today(real_date):
        @classmethod
        def today(cls):
            return cls(2027, 12, 28)

    app = build_app(tmp_path, monkeypatch,
        ESTAGIO_USERNAME="estagio",
        ESTAGIO_PASSWORD_HASH=generate_password_hash("test-password"))
    seed_records()
    monkeypatch.setattr(models, "date", Today)
    monkeypatch.setattr(main_routes, "date", Today)
    conn = models.get_conn()
    conn.execute("UPDATE unidades SET teto_estagios=5 WHERE id=1")
    conn.execute("UPDATE contratos SET data_inicio='2025-12-27',data_fim='2027-12-27' WHERE id=1")
    conn.execute("""INSERT INTO avisos_renovacao
                    (contrato_id,ciclo,quantidade,confirmacao,confirmada_em)
                    VALUES (1,'24',1,'ENCERRAMENTO','2027-01-01')""")
    conn.commit()
    conn.close()

    client = app.test_client()
    login(client, "ESTAGIO", "estagio")
    response = client.get("/vinculos/ativos", follow_redirects=True)
    assert response.status_code == 200
    conn = models.get_conn()
    contract = conn.execute("SELECT status,data_termino,motivo_termino FROM contratos WHERE id=1").fetchone()
    assert contract["status"] == "ENCERRADO"
    assert contract["data_termino"] == "2027-12-27"
    assert "prazo atingido" in contract["motivo_termino"]
    conn = models.get_conn()
    assert conn.execute("SELECT COUNT(*) FROM contratos WHERE unidade_id=1 AND modalidade='ESTAGIO' AND status='ATIVO'").fetchone()[0] == 0
    conn.close()
    conn.close()




def test_estagio_dashboard_compact_cards_and_deadline_filters(tmp_path, monkeypatch):
    app = build_app(
        tmp_path, monkeypatch,
        ESTAGIO_USERNAME="estagio",
        ESTAGIO_PASSWORD_HASH=generate_password_hash("test-password"),
    )
    seed_records()
    conn = models.get_conn()
    conn.execute(
        """INSERT INTO candidatos (nome, cpf, curso, modalidade, data_inscricao)
           VALUES ('Candidate In Queue', '33333333333', 'Administration', 'ESTAGIO', '2026-12-01')"""
    )
    conn.execute(
        """INSERT INTO candidatos (nome, cpf, curso, modalidade, data_inscricao)
           VALUES ('Renewed Intern', '44444444444', 'Law', 'ESTAGIO', '2025-12-01')"""
    )
    conn.execute(
        """INSERT INTO contratos
           (candidato_id, unidade_id, modalidade, data_inicio, data_fim, renovacao, status)
           VALUES (4, 1, 'ESTAGIO', '2025-12-27', '2026-12-30', 'SIM', 'ATIVO')"""
    )
    conn.execute(
        "INSERT INTO unidades (centro, nome, teto_estagios, teto_bolsas) VALUES (?,?,?,?)",
        ("EMPTY CENTER", "Empty unit", 0, 0),
    )
    conn.commit()
    conn.close()

    client = app.test_client()
    assert login(client, "ESTAGIO", "estagio").status_code == 200
    dashboard = client.get("/")
    assert dashboard.status_code == 200
    assert b"Candidatos na fila" in dashboard.data
    assert b"Unidades cadastradas" not in dashboard.data
    assert b"Candidate In Queue" not in dashboard.data
    assert b"Renewed Intern" not in dashboard.data
    assert b"Daily calculation" not in dashboard.data
    assert b"Mostrar todos os centros" in dashboard.data
    assert b"EMPTY CENTER" not in dashboard.data
    assert b"prazo=regulares" in dashboard.data
    assert b"prazo=prorrogados" in dashboard.data
    assert b"prazo=renovacao" in dashboard.data
    assert b"prazo=encerramento" in dashboard.data

    all_centers = client.get("/?todos=1")
    assert b"EMPTY CENTER" in all_centers.data

    renewed = client.get("/contratos?status=ATIVO&prazo=encerramento")
    assert renewed.status_code == 200
    assert b"Renewed Intern" in renewed.data
    assert b"Candidate In Queue" not in renewed.data


def test_fake_cpf_candidate_can_be_pre_forwarded_and_rejected_back_to_queue(tmp_path, monkeypatch):
    app = build_app(
        tmp_path, monkeypatch,
        ESTAGIO_USERNAME="estagio",
        ESTAGIO_PASSWORD_HASH=generate_password_hash("test-password"),
    )
    seed_records()
    conn = models.get_conn()
    candidate = conn.execute(
        """INSERT INTO candidatos (nome,cpf,curso,periodo,email,modalidade,data_inscricao)
           VALUES ('Candidato Teste','00000000000','Computação','3º','teste@example.com','ESTAGIO','2026-12-01')"""
    )
    candidate_id = candidate.lastrowid
    unit = conn.execute(
        "SELECT id FROM unidades WHERE centro='CCEN' AND nome='Setor de Testes' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    vacancy = conn.execute(
        "INSERT INTO vagas (unidade_id,modalidade,status,descricao) VALUES (?,'ESTAGIO','ABERTA','Vaga de testes')",
        (unit["id"],),
    )
    vacancy_id = vacancy.lastrowid
    conn.commit()
    conn.close()

    client = app.test_client()
    login(client, "ESTAGIO", "estagio")
    page = client.get("/candidatos")
    assert b"Candidato Teste" in page.data
    assert f"[#{vacancy_id}] CCEN".encode() in page.data
    assert b"Selecione uma vaga" in page.data
    forwarded = client.post("/candidatos/encaminhar", data={
        "candidato_id": str(candidate_id), "vaga_id": str(vacancy_id),
    })
    assert forwarded.status_code == 302
    assert client.get("/candidatos").data.find(b"Candidato Teste") == -1
    assert b"Candidato Teste" in client.get("/encaminhamentos").data

    conn = models.get_conn()
    encaminhamento = conn.execute(
        "SELECT id,status FROM encaminhamentos WHERE candidato_id=?", (candidate_id,)
    ).fetchone()
    vacancy = conn.execute("SELECT status FROM vagas WHERE id=?", (vacancy_id,)).fetchone()
    conn.close()
    assert encaminhamento["status"] == "ENVIADO"
    assert vacancy["status"] == "EM_SELECAO"

    rejected = client.post(f"/encaminhamentos/{encaminhamento['id']}/status", data={
        "status": "REJEITADO", "observacao": "Sem vaga neste momento",
    })
    assert rejected.status_code == 302
    assert b"Candidato Teste" in client.get("/candidatos").data
    conn = models.get_conn()
    assert conn.execute("SELECT COUNT(*) FROM rejeicoes WHERE candidato_id=3").fetchone()[0] == 1
    conn.close()


def test_approval_requires_start_date_and_creates_active_contract(tmp_path, monkeypatch):
    app = build_app(
        tmp_path, monkeypatch,
        ESTAGIO_USERNAME="estagio",
        ESTAGIO_PASSWORD_HASH=generate_password_hash("test-password"),
    )
    seed_records()
    conn = models.get_conn()
    conn.execute(
        """INSERT INTO candidatos (nome,cpf,curso,modalidade,data_inscricao)
           VALUES ('Candidata Aprovada','00000000000','Computação','ESTAGIO','2026-12-01')"""
    )
    conn.execute(
        """INSERT INTO encaminhamentos (candidato_id,unidade_id,modalidade,status,data_envio)
           VALUES (3,1,'ESTAGIO','ENVIADO','2026-12-01')"""
    )
    conn.commit()
    conn.close()

    client = app.test_client()
    login(client, "ESTAGIO", "estagio")
    missing = client.post("/encaminhamentos/1/status", data={"status": "APROVADO"}, follow_redirects=True)
    assert "Informe a data de início".encode() in missing.data
    conn = models.get_conn()
    assert conn.execute("SELECT COUNT(*) FROM contratos WHERE candidato_id=3").fetchone()[0] == 0
    conn.close()

    approved = client.post("/encaminhamentos/1/status", data={
        "status": "APROVADO", "data_inicio": "2027-01-05", "valor_bolsa": "900",
    }, follow_redirects=True)
    assert approved.status_code == 200
    assert "Candidata Aprovada".encode() in approved.data
    assert "000.000.000-00".encode() in approved.data
    conn = models.get_conn()
    contrato = conn.execute(
        "SELECT status,data_inicio,valor_bolsa FROM contratos WHERE candidato_id=3"
    ).fetchone()
    assert contrato["status"] == "ATIVO"
    assert contrato["data_inicio"] == "2027-01-05"
    assert contrato["valor_bolsa"] == 900
    conn.close()


def test_auto_extension_uses_configured_period_and_caps_at_maximum(tmp_path, monkeypatch):
    app = build_app(tmp_path, monkeypatch)
    seed_records()
    conn = models.get_conn()
    conn.execute("""UPDATE regras_prazo SET vigencia_inicial_meses=6,
        prorrogacao_meses=3, limite_maximo_meses=12, alerta_dias_1=30, alerta_dias_2=15
        WHERE modalidade='ESTAGIO'""")
    conn.execute("UPDATE contratos SET data_inicio='2026-08-01',data_fim='2027-02-01' WHERE id=1")
    conn.commit()
    conn.close()

    client = app.test_client()
    with client.session_transaction() as sess:
        sess["role"] = "ESTAGIO"
    response = client.post("/contratos/1/prorrogar", data={
        "modo": "automatico", "documento_aditivo": "Aditivo teste",
    })
    assert response.status_code == 302
    conn = models.get_conn()
    row = conn.execute("SELECT data_fim,renovacao,observacoes FROM contratos WHERE id=1").fetchone()
    conn.close()
    assert row["data_fim"] == "2027-05-01"
    assert row["renovacao"] == "SIM"
    assert "Aditivo teste" in row["observacoes"]
    prazo = next(x for x in models.calcular_prazos("ESTAGIO") if x["id"] == 1)
    assert prazo["data_limite_inicial"] == "2027-02-01"
    assert prazo["data_limite_maximo"] == "2027-08-01"
    assert prazo["cor_prazo"] == "AZUL"


def test_auto_extension_is_blocked_when_contract_reaches_configured_cap(tmp_path, monkeypatch):
    app = build_app(tmp_path, monkeypatch)
    seed_records()
    conn = models.get_conn()
    conn.execute("""UPDATE regras_prazo SET vigencia_inicial_meses=6,
        prorrogacao_meses=3, limite_maximo_meses=12 WHERE modalidade='ESTAGIO'""")
    conn.execute("""UPDATE contratos SET data_inicio='2026-08-01',
        data_fim='2027-08-01',renovacao='SIM' WHERE id=1""")
    conn.commit()
    conn.close()
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["role"] = "ESTAGIO"
    page = client.get("/contratos/1")
    assert page.status_code == 200
    assert "Não há mais prorrogação permitida".encode("utf-8") in page.data
    result = client.post("/contratos/1/prorrogar", data={"modo":"automatico"}, follow_redirects=True)
    assert result.status_code == 200
    assert "já atingiu o limite máximo".encode("utf-8") in result.data
    conn = models.get_conn()
    row = conn.execute("SELECT data_fim FROM contratos WHERE id=1").fetchone()
    conn.close()
    assert row["data_fim"] == "2027-08-01"


def test_contract_edit_updates_fields_and_recalculates_limits_from_new_start(tmp_path, monkeypatch):
    app = build_app(tmp_path, monkeypatch)
    seed_records()
    conn = models.get_conn()
    conn.execute("""UPDATE regras_prazo SET vigencia_inicial_meses=6,
        prorrogacao_meses=3, limite_maximo_meses=12 WHERE modalidade='ESTAGIO'""")
    conn.commit()
    conn.close()
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["role"] = "ESTAGIO"
    response = client.post("/contratos/1/editar", data={
        "data_inicio":"2026-08-15", "unidade_id":"1", "data_fim":"",
        "valor_bolsa":"1250", "aux_transporte":"180", "retroativo":"50",
        "banco":"001", "agencia":"1234", "conta":"12345-6", "processo":"PROC-TESTE",
        "email":"pessoa@example.com", "contatos":"81999990000",
        "obs_retroativo":"Acerto", "observacoes":"Atualização cadastral",
    })
    assert response.status_code == 302
    conn = models.get_conn()
    row = conn.execute("""SELECT ct.data_inicio,ct.data_fim,ct.valor_bolsa,ct.aux_transporte,
        ct.retroativo,ct.banco,ct.agencia,ct.conta,ct.processo,cd.email,cd.contatos
        FROM contratos ct JOIN candidatos cd ON cd.id=ct.candidato_id WHERE ct.id=1""").fetchone()
    conn.close()
    assert row["data_inicio"] == "2026-08-15"
    assert row["data_fim"] == "2027-02-15"
    assert row["valor_bolsa"] == 1250
    assert row["aux_transporte"] == 180
    assert row["retroativo"] == 50
    assert row["banco"] == "001"
    assert row["agencia"] == "1234"
    assert row["conta"] == "12345-6"
    assert row["processo"] == "PROC-TESTE"
    assert row["email"] == "pessoa@example.com"
    assert row["contatos"] == "81999990000"
    prazo = next(x for x in models.calcular_prazos("ESTAGIO") if x["id"] == 1)
    assert prazo["data_limite_inicial"] == "2027-02-15"
    assert prazo["data_limite_maximo"] == "2027-08-15"


def test_manager_can_update_both_modality_deadline_rules(tmp_path, monkeypatch):
    app = build_app(tmp_path, monkeypatch)
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["role"] = "GESTOR"
    page = client.get("/configuracoes/regras-prazo")
    assert page.status_code == 200
    response = client.post("/configuracoes/regras-prazo", data={
        "estagio_vigencia_inicial_meses":"10",
        "estagio_prorrogacao_meses":"5",
        "estagio_limite_maximo_meses":"20",
        "estagio_alerta_dias_1":"30",
        "estagio_alerta_dias_2":"15",
        "bolsa_vigencia_inicial_meses":"12",
        "bolsa_prorrogacao_meses":"6",
        "bolsa_limite_maximo_meses":"24",
        "bolsa_alerta_dias_1":"45",
        "bolsa_alerta_dias_2":"20",
    })
    assert response.status_code == 200
    conn = models.get_conn()
    estagio = conn.execute("SELECT * FROM regras_prazo WHERE modalidade='ESTAGIO'").fetchone()
    bolsa = conn.execute("SELECT * FROM regras_prazo WHERE modalidade='BOLSA'").fetchone()
    conn.close()
    assert estagio["vigencia_inicial_meses"] == 10
    assert estagio["prorrogacao_meses"] == 5
    assert estagio["limite_maximo_meses"] == 20
    assert bolsa["prorrogacao_meses"] == 6
    assert bolsa["alerta_dias_1"] == 45


def test_second_alert_threshold_is_read_from_database(tmp_path, monkeypatch):
    app = build_app(tmp_path, monkeypatch)
    seed_records()
    conn = models.get_conn()
    conn.execute("""UPDATE regras_prazo SET vigencia_inicial_meses=12,
        alerta_dias_1=30, alerta_dias_2=15 WHERE modalidade='ESTAGIO'""")
    conn.execute("UPDATE contratos SET data_inicio='2026-01-16',data_fim=NULL WHERE id=1")
    conn.execute("""INSERT INTO candidatos (nome,cpf,curso,modalidade,data_inscricao)
        VALUES ('Alerta crítico','55555555555','Direito','ESTAGIO','2026-01-01')""")
    conn.execute("""INSERT INTO contratos (candidato_id,unidade_id,modalidade,data_inicio,status)
        VALUES (3,1,'ESTAGIO','2026-01-11','ATIVO')""")
    conn.commit()
    conn.close()
    prazos = {x["nome"]: x for x in models.calcular_prazos("ESTAGIO")}
    assert prazos["Candidato Estágio"]["cor_prazo"] == "AMARELO"
    assert prazos["Candidato Estágio"]["alerta_critico"] is False
    assert prazos["Alerta crítico"]["cor_prazo"] == "AMARELO"
    assert prazos["Alerta crítico"]["alerta_critico"] is True


def test_estagio_list_is_renamed_and_quick_edit_cancels_and_releases_capacity(tmp_path, monkeypatch):
    app = build_app(tmp_path, monkeypatch,
        ESTAGIO_USERNAME="estagio",
        ESTAGIO_PASSWORD_HASH=generate_password_hash("test-password"))
    seed_records()
    conn = models.get_conn()
    conn.execute("UPDATE unidades SET teto_estagios=5 WHERE id=1")
    conn.execute("INSERT INTO vagas (unidade_id,modalidade,status,descricao) VALUES (1,'ESTAGIO','OCUPADA','Vaga ocupada')")
    conn.commit()
    conn.close()
    client = app.test_client()
    login(client, "ESTAGIO", "estagio")
    page = client.get("/contratos")
    assert page.status_code == 200
    assert "Estagiários".encode() in page.data
    assert b"Editar" in page.data
    response = client.post("/contratos/1/editar-estagiario", data={
        "data_inicio":"2026-03-01", "status_vinculo":"CANCELADO",
        "data_termino":"2026-11-15", "motivo_termino":"Solicitação da pessoa estagiária",
        "unidade_id":"1", "curso":"Ciência da Computação",
        "valor_bolsa":"1100", "aux_transporte":"200",
    })
    assert response.status_code == 302
    assert response.location.endswith("/contratos/encerrados")
    conn = models.get_conn()
    contract = conn.execute("SELECT status,data_termino,motivo_termino,valor_bolsa,aux_transporte FROM contratos WHERE id=1").fetchone()
    candidate = conn.execute("SELECT curso FROM candidatos WHERE id=1").fetchone()
    vacancy = conn.execute("SELECT status FROM vagas WHERE unidade_id=1").fetchone()
    conn.close()
    assert contract["status"] == "ENCERRADO"
    assert contract["data_termino"] == "2026-11-15"
    assert contract["motivo_termino"].startswith("Cancelado:")
    assert contract["valor_bolsa"] == 1100
    assert contract["aux_transporte"] == 200
    assert candidate["curso"] == "Ciência da Computação"
    assert vacancy["status"] == "ABERTA"
    conn = models.get_conn()
    teto = conn.execute("SELECT teto_estagios FROM unidades WHERE id=1").fetchone()[0]
    ativos = conn.execute("SELECT COUNT(*) FROM contratos WHERE unidade_id=1 AND modalidade='ESTAGIO' AND status='ATIVO'").fetchone()[0]
    conn.close()
    assert teto - ativos == 5
    assert b"Candidato Est" in client.get("/contratos/encerrados").data


def test_quick_edit_prorogated_status_recalculates_using_configured_rules(tmp_path, monkeypatch):
    app = build_app(tmp_path, monkeypatch)
    seed_records()
    conn = models.get_conn()
    conn.execute("""UPDATE regras_prazo SET vigencia_inicial_meses=6,
        prorrogacao_meses=3, limite_maximo_meses=12 WHERE modalidade='ESTAGIO'""")
    conn.commit()
    conn.close()
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["role"] = "ESTAGIO"
    response = client.post("/contratos/1/editar-estagiario", data={
        "data_inicio":"2026-08-15", "status_vinculo":"PRORROGADO",
        "unidade_id":"1", "curso":"Computação", "valor_bolsa":"900", "aux_transporte":"100",
    })
    assert response.status_code == 302
    conn = models.get_conn()
    contract = conn.execute("SELECT data_inicio,data_fim,renovacao,status FROM contratos WHERE id=1").fetchone()
    conn.close()
    assert contract["data_inicio"] == "2026-08-15"
    assert contract["data_fim"] == "2027-05-15"
    assert contract["renovacao"] == "SIM"
    assert contract["status"] == "ATIVO"
    prazo = {x["id"]:x for x in models.calcular_prazos("ESTAGIO")}[1]
    assert prazo["data_limite_inicial"] == "2027-02-15"
    assert prazo["data_limite_maximo"] == "2027-08-15"
    assert prazo["cor_prazo"] == "AZUL"


def test_import_legacy_active_estagio_xlsx_with_header_after_institutional_rows(tmp_path, monkeypatch):
    from datetime import datetime
    from io import BytesIO
    from openpyxl import Workbook

    app = build_app(tmp_path, monkeypatch)
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["role"] = "ESTAGIO"
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Plan1"
    for row in range(1, 7):
        sheet.cell(row=row, column=1, value=f"Informação institucional {row}")
    headers = ["Índice", "Nome", "Centro", "Unidade", "CPF", "Início", "Bolsa",
               "Auxílio transporte", "Banco", "Agência", "Conta Corrente",
               "Retroativo", "Observação retroativo", "Processo", "Curso"]
    sheet.append(headers)
    sheet.append(["", "Estagiária Histórica", "CCEN", "Departamento Antigo", "00123456789",
                  datetime(2025, 1, 15), 1200, 180, "001", "1234", "123456-7",
                  50, "Acerto", "PROC-ANTIGO", "Matemática"])
    stream = BytesIO()
    workbook.save(stream)
    stream.seek(0)
    response = client.post("/contratos/importar", data={
        "destino":"ATIVO", "arquivo":(stream, "controle_antigo.xlsx"),
    }, content_type="multipart/form-data", follow_redirects=True)
    assert response.status_code == 200
    assert "1 contrato(s) incluído(s)".encode() in response.data
    conn = models.get_conn()
    row = conn.execute("""SELECT ct.data_inicio,ct.data_fim,ct.valor_bolsa,ct.aux_transporte,
        ct.banco,ct.agencia,ct.conta,ct.retroativo,ct.obs_retroativo,ct.processo,
        cd.nome,cd.cpf,cd.curso,u.centro,u.nome AS unidade
        FROM contratos ct JOIN candidatos cd ON cd.id=ct.candidato_id
        JOIN unidades u ON u.id=ct.unidade_id WHERE cd.cpf='00123456789'""").fetchone()
    conn.close()
    assert row["data_inicio"] == "2025-01-15"
    assert row["data_fim"] == "2026-01-15"
    assert row["valor_bolsa"] == 1200
    assert row["aux_transporte"] == 180
    assert row["banco"] == "001"
    assert row["agencia"] == "1234"
    assert row["conta"] == "123456-7"
    assert row["retroativo"] == 50
    assert row["obs_retroativo"] == "Acerto"
    assert row["processo"] == "PROC-ANTIGO"
    assert row["nome"] == "Estagiária Histórica"
    assert row["curso"] == "Matemática"
    assert row["centro"] == "CCEN"
    assert row["unidade"] == "Departamento Antigo"


def test_import_legacy_ended_estagio_xlsx_requires_and_stores_termination_date(tmp_path, monkeypatch):
    from datetime import datetime
    from io import BytesIO
    from openpyxl import Workbook

    app = build_app(tmp_path, monkeypatch)
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["role"] = "ESTAGIO"
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Nome", "CPF", "Curso", "Centro", "Unidade", "Data de início", "Data de término", "Motivo do término"])
    sheet.append(["Ex-estagiário", "98765432100", "Direito", "CCJ", "Setor Jurídico",
                  datetime(2024, 2, 1), datetime(2025, 1, 31), "Conclusão do estágio"])
    stream = BytesIO()
    workbook.save(stream)
    stream.seek(0)
    response = client.post("/contratos/importar", data={
        "destino":"ENCERRADO", "arquivo":(stream, "historico.xlsx"),
    }, content_type="multipart/form-data", follow_redirects=True)
    assert response.status_code == 200
    assert "1 contrato(s) incluído(s)".encode() in response.data
    conn = models.get_conn()
    row = conn.execute("""SELECT ct.status,ct.data_inicio,ct.data_termino,ct.motivo_termino,
        cd.cpf FROM contratos ct JOIN candidatos cd ON cd.id=ct.candidato_id
        WHERE cd.cpf='98765432100'""").fetchone()
    conn.close()
    assert row["status"] == "ENCERRADO"
    assert row["data_inicio"] == "2024-02-01"
    assert row["data_termino"] == "2025-01-31"
    assert row["motivo_termino"] == "Conclusão do estágio"


def test_unit_edit_updates_center_department_and_contact_fields(tmp_path, monkeypatch):
    app = build_app(tmp_path, monkeypatch,
        ESTAGIO_USERNAME="estagio",
        ESTAGIO_PASSWORD_HASH=generate_password_hash("test-password"))
    seed_records()
    client = app.test_client()
    login(client, "ESTAGIO", "estagio")
    response = client.post("/unidades/1/editar-dados", data={
        "centro":"CTG", "nome":"Novo Departamento", "responsavel_nome":"Maria Responsável",
        "responsavel_email":"maria@example.com",
    }, follow_redirects=True)
    assert response.status_code == 200
    conn = models.get_conn()
    unit = conn.execute("SELECT centro,nome,responsavel_nome,responsavel_email FROM unidades WHERE id=1").fetchone()
    conn.close()
    assert unit["centro"] == "CTG"
    assert unit["nome"] == "Novo Departamento"
    assert unit["responsavel_nome"] == "Maria Responsável"
    assert unit["responsavel_email"] == "maria@example.com"


def test_estagiarios_list_uses_cpf_and_deadline_filters_for_all_active_links(tmp_path, monkeypatch):
    from datetime import date, timedelta

    app = build_app(tmp_path, monkeypatch)
    seed_records()
    inicio_amarelo = models._adicionar_meses(date.today() + timedelta(days=20), -12)
    conn = models.get_conn()
    conn.execute(
        """INSERT INTO candidatos (nome,cpf,curso,modalidade,data_inscricao)
           VALUES ('Vínculo em renovação','444.444.444-44','Computação','ESTAGIO','2026-01-01')"""
    )
    conn.execute(
        """INSERT INTO contratos (candidato_id,unidade_id,modalidade,data_inicio,status)
           VALUES (3,1,'ESTAGIO',?,'ATIVO')""",
        (inicio_amarelo.isoformat(),),
    )
    conn.execute(
        """INSERT INTO contratos (candidato_id,unidade_id,modalidade,data_inicio,status)
           VALUES (2,1,'ESTAGIO','2025-01-01','ENCERRADO')"""
    )
    conn.commit()
    conn.close()

    client = app.test_client()
    with client.session_transaction() as sess:
        sess["role"] = "ESTAGIO"

    all_active = client.get("/contratos?modalidade=ESTAGIO&status=ENCERRADO")
    assert "Vínculo em renovação".encode() in all_active.data
    assert b"Amarelo" in all_active.data
    assert b"Nome..." not in all_active.data
    assert b"Todos ativos" in all_active.data
    assert b"Encerrados" not in all_active.data

    by_cpf = client.get("/contratos?modalidade=ESTAGIO&cpf=444.444.444-44")
    assert "Vínculo em renova".encode() in by_cpf.data
    assert "Candidato Estágio".encode() not in by_cpf.data

    by_deadline = client.get("/contratos?modalidade=ESTAGIO&prazo=renovacao")
    assert "Vínculo em renovação".encode() in by_deadline.data
    assert "Candidato Estágio".encode() not in by_deadline.data


def test_rehire_is_allowed_after_only_ended_contracts_but_active_duplicate_is_blocked(tmp_path, monkeypatch):
    from datetime import date

    app = build_app(tmp_path, monkeypatch)
    seed_records()
    conn = models.get_conn()
    conn.execute(
        """INSERT INTO candidatos (nome,cpf,curso,modalidade,data_inscricao)
           VALUES ('Pessoa Recontratada','333.333.333-33','Computação','ESTAGIO','2024-01-01')"""
    )
    conn.execute(
        """INSERT INTO contratos
           (candidato_id,unidade_id,modalidade,data_inicio,data_termino,status,motivo_termino)
           VALUES (3,1,'ESTAGIO','2024-01-01','2024-12-31','ENCERRADO','Fim de vínculo anterior')"""
    )
    conn.execute("UPDATE unidades SET teto_estagios=5 WHERE id=1")
    conn.commit()
    conn.close()

    client = app.test_client()
    with client.session_transaction() as sess:
        sess["role"] = "ESTAGIO"
    first = client.post("/contratos/novo", data={
        "cpf_busca": "333.333.333-33",
        "unidade_id": "1",
        "data_inicio": date.today().isoformat(),
        "valor_bolsa": "1000",
        "aux_transporte": "200",
    }, follow_redirects=True)
    assert first.status_code == 200
    conn = models.get_conn()
    active_count = conn.execute(
        """SELECT COUNT(*) FROM contratos ct JOIN candidatos cd ON cd.id=ct.candidato_id
           WHERE REPLACE(REPLACE(REPLACE(cd.cpf,'.',''),'-',''),'/','')='33333333333'
             AND ct.modalidade='ESTAGIO' AND ct.status='ATIVO'"""
    ).fetchone()[0]
    conn.close()
    assert active_count == 1

    second = client.post("/contratos/novo", data={
        "cpf_busca": "33333333333",
        "unidade_id": "1",
        "data_inicio": date.today().isoformat(),
        "valor_bolsa": "1000",
        "aux_transporte": "200",
    }, follow_redirects=True)
    assert second.status_code == 200
    assert b"Este CPF j" in second.data
    conn = models.get_conn()
    active_count = conn.execute(
        """SELECT COUNT(*) FROM contratos ct JOIN candidatos cd ON cd.id=ct.candidato_id
           WHERE REPLACE(REPLACE(REPLACE(cd.cpf,'.',''),'-',''),'/','')='33333333333'
             AND ct.modalidade='ESTAGIO' AND ct.status='ATIVO'"""
    ).fetchone()[0]
    conn.close()
    assert active_count == 1


def test_mark_forwarding_as_awaiting_response_records_date(tmp_path, monkeypatch):
    from datetime import date

    app = build_app(tmp_path, monkeypatch)
    seed_records()
    conn = models.get_conn()
    conn.execute(
        """INSERT INTO candidatos (nome,cpf,curso,modalidade,data_inscricao)
           VALUES ('Candidato Aguardando','55555555555','Computação','ESTAGIO','2026-12-01')"""
    )
    conn.execute(
        """INSERT INTO encaminhamentos
           (candidato_id,unidade_id,modalidade,status,data_envio)
           VALUES (3,1,'ESTAGIO','ENVIADO',?)""",
        (date.today().isoformat(),),
    )
    conn.commit()
    conn.close()

    client = app.test_client()
    with client.session_transaction() as sess:
        sess["role"] = "ESTAGIO"
    response = client.post("/encaminhamentos/1/aguardando")
    assert response.status_code == 302

    conn = models.get_conn()
    row = conn.execute(
        "SELECT status,data_aguardando_resposta,data_resposta FROM encaminhamentos WHERE id=1"
    ).fetchone()
    conn.close()
    assert row["status"] == "EM_ANALISE"
    assert row["data_aguardando_resposta"] == date.today().isoformat()
    assert row["data_resposta"] is None

    page = client.get("/encaminhamentos")
    assert "Aguardando resposta".encode() in page.data
    assert date.today().strftime("%d/%m/%Y").encode() in page.data


def test_estagio_sidebar_does_not_show_duplicate_active_contracts_link(tmp_path, monkeypatch):
    app = build_app(tmp_path, monkeypatch)
    seed_records()
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["role"] = "ESTAGIO"
    page = client.get("/contratos")
    assert page.status_code == 200
    assert "Estagiários".encode() in page.data
    assert "Estagiários ativos".encode() not in page.data


def test_department_approval_cannot_create_second_active_contract_for_same_cpf(tmp_path, monkeypatch):
    from datetime import date

    app = build_app(tmp_path, monkeypatch)
    seed_records()
    conn = models.get_conn()
    conn.execute(
        """INSERT INTO candidatos (nome,cpf,curso,modalidade,data_inscricao)
           VALUES ('Mesmo CPF outro curso','111.111.111-11','Engenharia','ESTAGIO','2026-12-01')"""
    )
    conn.execute(
        """INSERT INTO encaminhamentos
           (candidato_id,unidade_id,modalidade,status,data_envio)
           VALUES (3,1,'ESTAGIO','EM_ANALISE',?)""",
        (date.today().isoformat(),),
    )
    conn.commit()
    conn.close()

    client = app.test_client()
    with client.session_transaction() as sess:
        sess["role"] = "ESTAGIO"
    response = client.post("/encaminhamentos/1/status", data={
        "status": "APROVADO", "data_inicio": date.today().isoformat(),
    }, follow_redirects=True)
    assert response.status_code == 200
    conn = models.get_conn()
    unidade_existente = conn.execute(
        """SELECT u.nome,u.centro FROM contratos ct
           JOIN unidades u ON u.id=ct.unidade_id
           WHERE ct.candidato_id=1 AND ct.modalidade='ESTAGIO' AND ct.status='ATIVO'"""
    ).fetchone()
    mensagem_esperada = (
        "Não é possível aprovar: este CPF já possui um vínculo ativo em "
        f"{unidade_existente['nome']}/{unidade_existente['centro']}."
    )
    assert mensagem_esperada.encode() in response.data
    encaminhamento = conn.execute("SELECT status FROM encaminhamentos WHERE id=1").fetchone()
    assert encaminhamento["status"] == "EM_ANALISE"
    assert conn.execute("SELECT COUNT(*) FROM contratos WHERE candidato_id=3").fetchone()[0] == 0
    count = conn.execute(
        """SELECT COUNT(*) FROM contratos ct JOIN candidatos cd ON cd.id=ct.candidato_id
           WHERE REPLACE(REPLACE(REPLACE(cd.cpf,'.',''),'-',''),'/','')='11111111111'
             AND ct.modalidade='ESTAGIO' AND ct.status='ATIVO'"""
    ).fetchone()[0]
    conn.close()
    assert count == 1


def test_demo_candidates_receive_distinct_fake_cpfs_on_database_init(tmp_path, monkeypatch):
    build_app(tmp_path, monkeypatch)
    conn = models.get_conn()
    for nome, curso in (
        ("Ana Exemplo DEMO", "Curso DEMO A"),
        ("Bruno Modelo DEMO", "Curso DEMO B"),
        ("Carla Teste DEMO", "Curso DEMO C"),
    ):
        conn.execute(
            """INSERT INTO candidatos (nome,cpf,curso,modalidade,data_inscricao)
               VALUES (?, '000.000.000-00', ?, 'ESTAGIO', '2026-12-01')""",
            (nome, curso),
        )
    conn.commit()
    conn.close()

    models.init_db()
    conn = models.get_conn()
    cpfs = {
        row["nome"]: row["cpf"]
        for row in conn.execute(
            "SELECT nome,cpf FROM candidatos WHERE nome IN ('Ana Exemplo DEMO','Bruno Modelo DEMO','Carla Teste DEMO')"
        ).fetchall()
    }
    conn.close()
    assert cpfs == {
        "Ana Exemplo DEMO": "11111111111",
        "Bruno Modelo DEMO": "22222222222",
        "Carla Teste DEMO": "33333333333",
    }
    assert len(set(cpfs.values())) == 3


def test_cpf_mask_is_present_on_search_and_registration_screens(tmp_path, monkeypatch):
    app = build_app(tmp_path, monkeypatch)
    seed_records()
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["role"] = "ESTAGIO"

    for path in (
        "/candidatos", "/candidatos/novo", "/candidatos/1/editar",
        "/contratos?modalidade=ESTAGIO", "/contratos/novo", "/contratos/encerrados",
    ):
        response = client.get(path)
        assert response.status_code == 200, path
        assert b'maxlength="14"' in response.data, path

    candidate_list = client.get("/candidatos")
    assert b"111.111.111-11" in candidate_list.data
    active_contracts = client.get("/contratos?modalidade=ESTAGIO")
    assert b"111.111.111-11" in active_contracts.data

def test_consulta_geral_list_search_and_person_dossier_render(tmp_path, monkeypatch):
    app = build_app(tmp_path, monkeypatch)
    seed_records()
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["role"] = "ESTAGIO"

    listing = client.get("/consulta-geral")
    assert listing.status_code == 200
    assert "Candidato Estágio".encode() in listing.data
    assert b"111.111.111-11" in listing.data

    by_name = client.get("/consulta-geral?q=Candidato")
    assert by_name.status_code == 200
    assert "Candidato Estágio".encode() in by_name.data
    assert "Candidato Bolsa".encode() not in by_name.data

    by_cpf = client.get("/consulta-geral?q=111.111.111-11")
    assert by_cpf.status_code == 200
    assert "Candidato Estágio".encode() in by_cpf.data

    conn = models.get_conn()
    candidate = conn.execute(
        "SELECT id FROM candidatos WHERE cpf=? AND modalidade='ESTAGIO'",
        ("11111111111",),
    ).fetchone()
    unit = conn.execute(
        "SELECT id FROM unidades WHERE centro=? AND nome=?",
        ("CCEN", "Setor de Testes"),
    ).fetchone()
    assert candidate is not None
    assert unit is not None
    conn.execute(
        """INSERT INTO contratos
           (candidato_id, unidade_id, modalidade, data_inicio, status, valor_bolsa)
           VALUES (?, ?, 'ESTAGIO', '2026-02-01', 'ATIVO', 900)""",
        (candidate["id"], unit["id"]),
    )
    conn.commit()
    conn.close()

    dossier = client.get("/consulta-geral/11111111111")
    assert dossier.status_code == 200
    assert "Candidato Estágio".encode() in dossier.data
    assert "Setor de Testes".encode() in dossier.data
    assert "Linha do tempo".encode() in dossier.data

def _create_admin_account():
    conn = models.get_conn()
    conn.execute(
        """INSERT INTO usuarios_sistema (role, username, display_name, password_hash)
           VALUES ('GESTOR', 'admin-teste', 'Administrador Geral', ?)""",
        (generate_password_hash("senha-admin-segura"),),
    )
    conn.commit()
    conn.close()


def test_controlled_deletion_requires_admin_password_and_preserves_data_on_failure(tmp_path, monkeypatch):
    app = build_app(tmp_path, monkeypatch)
    seed_records()
    _create_admin_account()
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["role"] = "ESTAGIO"
        sess["username"] = "operador-estagio"

    response = client.post("/registros/excluir", data={
        "tipo": "candidato", "ids": ["1"], "senha_administrador": "senha-errada"
    }, follow_redirects=True)
    assert response.status_code == 200
    assert "Senha do Administrador Geral incorreta".encode() in response.data

    conn = models.get_conn()
    assert conn.execute("SELECT COUNT(*) FROM candidatos WHERE id=1").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM logs_exclusao").fetchone()[0] == 0
    conn.close()


def test_controlled_candidate_deletion_removes_dependencies_and_audits(tmp_path, monkeypatch):
    app = build_app(tmp_path, monkeypatch)
    seed_records()
    _create_admin_account()
    conn = models.get_conn()
    conn.execute(
        """INSERT INTO encaminhamentos (candidato_id, unidade_id, modalidade, status, data_envio)
           VALUES (1,1,'ESTAGIO','ENVIADO','2026-01-12')"""
    )
    conn.execute(
        """INSERT INTO rejeicoes (candidato_id, unidade_id, motivo, data_rejeicao)
           VALUES (1,1,'Teste','2026-01-13')"""
    )
    conn.execute(
        """INSERT INTO convocacoes (candidato_id, unidade_id, data_envio, status)
           VALUES (1,1,'2026-01-14','ENVIADO')"""
    )
    conn.execute(
        """INSERT INTO frequencias (contrato_id, mes_ref, status_freq)
           VALUES (1,'2026-02','PENDENTE')"""
    )
    conn.execute(
        """INSERT INTO avisos_renovacao (contrato_id, ciclo, quantidade)
           VALUES (1,'12',0)"""
    )
    conn.commit()
    conn.close()

    client = app.test_client()
    with client.session_transaction() as sess:
        sess["role"] = "ESTAGIO"
        sess["username"] = "operador-estagio"
        sess["display_name"] = "Operador de Estágios"

    response = client.post("/registros/excluir", data={
        "tipo": "candidato", "ids": ["1"], "senha_administrador": "senha-admin-segura"
    }, follow_redirects=True)
    assert response.status_code == 200
    assert "Exclusão concluída".encode() in response.data

    conn = models.get_conn()
    assert conn.execute("SELECT COUNT(*) FROM candidatos WHERE id=1").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM candidatos WHERE id=2").fetchone()[0] == 1
    for table in ("contratos", "encaminhamentos", "rejeicoes", "convocacoes", "frequencias", "avisos_renovacao"):
        assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0, table
    audit = conn.execute("SELECT * FROM logs_exclusao").fetchone()
    assert audit["usuario_executor"] == "Operador de Estágios"
    assert audit["role_executor"] == "ESTAGIO"
    assert audit["quantidade_excluida"] == 1
    conn.close()


def test_bulk_deletion_controls_render_on_all_requested_screens(tmp_path, monkeypatch):
    app = build_app(tmp_path, monkeypatch)
    seed_records()
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["role"] = "ESTAGIO"

    for path in ("/consulta-geral", "/candidatos", "/contratos?modalidade=ESTAGIO", "/contratos/encerrados"):
        response = client.get(path)
        assert response.status_code == 200, path
        assert "Selecionar todos (visíveis)".encode() in response.data
        assert "Selecionar período".encode() in response.data
        assert "Senha do Administrador".encode() in response.data
        assert "js-delete-record".encode() in response.data

def test_consulta_geral_deletion_removes_all_courses_for_selected_cpf(tmp_path, monkeypatch):
    app = build_app(tmp_path, monkeypatch)
    seed_records()
    _create_admin_account()
    conn = models.get_conn()
    conn.execute(
        """INSERT INTO candidatos (nome, cpf, curso, modalidade, data_inscricao)
           VALUES ('Candidato Estágio', '11111111111', 'Outro curso', 'ESTAGIO', '2026-01-15')"""
    )
    conn.commit()
    conn.close()

    client = app.test_client()
    with client.session_transaction() as sess:
        sess["role"] = "ESTAGIO"
    response = client.post("/registros/excluir", data={
        "tipo": "pessoa", "ids": ["111.111.111-11"], "senha_administrador": "senha-admin-segura"
    }, follow_redirects=True)
    assert response.status_code == 200

    conn = models.get_conn()
    assert conn.execute("SELECT COUNT(*) FROM candidatos WHERE cpf='11111111111'").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM contratos WHERE candidato_id=1").fetchone()[0] == 0
    conn.close()


def test_contract_deletion_keeps_candidate_and_is_scoped_to_current_modality(tmp_path, monkeypatch):
    app = build_app(tmp_path, monkeypatch)
    seed_records()
    _create_admin_account()
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["role"] = "BOLSA"

    client.post("/registros/excluir", data={
        "tipo": "contrato_ativo", "ids": ["1"], "senha_administrador": "senha-admin-segura"
    })
    conn = models.get_conn()
    assert conn.execute("SELECT COUNT(*) FROM contratos WHERE id=1").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM candidatos WHERE id=1").fetchone()[0] == 1
    conn.close()

    with client.session_transaction() as sess:
        sess["role"] = "ESTAGIO"
    client.post("/registros/excluir", data={
        "tipo": "contrato_ativo", "ids": ["1"], "senha_administrador": "senha-admin-segura"
    })
    conn = models.get_conn()
    assert conn.execute("SELECT COUNT(*) FROM contratos WHERE id=1").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM candidatos WHERE id=1").fetchone()[0] == 1
    conn.close()

def test_gestor_must_reenter_own_admin_password_for_deletion(tmp_path, monkeypatch):
    app = build_app(tmp_path, monkeypatch)
    seed_records()
    _create_admin_account()
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["role"] = "GESTOR"
        sess["username"] = "admin-teste"

    client.post("/registros/excluir", data={
        "tipo": "contrato_ativo", "modalidade": "ESTAGIO",
        "ids": ["1"], "senha_administrador": "senha-errada"
    })
    conn = models.get_conn()
    assert conn.execute("SELECT COUNT(*) FROM contratos WHERE id=1").fetchone()[0] == 1
    conn.close()

    client.post("/registros/excluir", data={
        "tipo": "contrato_ativo", "modalidade": "ESTAGIO",
        "ids": ["1"], "senha_administrador": "senha-admin-segura"
    })
    conn = models.get_conn()
    assert conn.execute("SELECT COUNT(*) FROM contratos WHERE id=1").fetchone()[0] == 0
    conn.close()



def test_monthly_estagio_payment_preview_filters_competence_and_flags_missing_fields(tmp_path, monkeypatch):
    app = build_app(tmp_path, monkeypatch)
    seed_records()
    conn = models.get_conn()
    conn.execute(
        """UPDATE contratos SET valor_bolsa=950,aux_transporte=180,banco='Banco Demo',
           agencia='1234',conta='56789-0',processo='23000.000001/2026-00'
           WHERE id=1"""
    )
    conn.execute(
        """INSERT INTO candidatos (nome,cpf,curso,modalidade,data_inscricao)
           VALUES ('Estagiária Março','33333333333','Computação','ESTAGIO','2026-03-01')"""
    )
    conn.execute(
        """INSERT INTO contratos (candidato_id,unidade_id,modalidade,data_inicio,data_fim,status,valor_bolsa)
           VALUES (3,1,'ESTAGIO','2026-03-01','2027-02-28','ATIVO',1000)"""
    )
    conn.execute(
        """INSERT INTO candidatos (nome,cpf,curso,modalidade,data_inscricao)
           VALUES ('Estagiário encerrado','44444444444','Computação','ESTAGIO','2025-01-01')"""
    )
    conn.execute(
        """INSERT INTO contratos (candidato_id,unidade_id,modalidade,data_inicio,data_fim,data_termino,status,valor_bolsa)
           VALUES (4,1,'ESTAGIO','2025-01-01','2025-12-31','2025-12-31','ENCERRADO',900)"""
    )
    conn.execute(
        """INSERT INTO candidatos (nome,cpf,curso,modalidade,data_inscricao)
           VALUES ('Estagiário com pendências','55555555555','Computação','ESTAGIO','2026-02-10')"""
    )
    conn.execute(
        """INSERT INTO contratos (candidato_id,unidade_id,modalidade,data_inicio,data_fim,status,valor_bolsa,retroativo)
           VALUES (5,1,'ESTAGIO','2026-02-10','2026-02-20','ATIVO',500,100)"""
    )
    conn.commit()
    conn.close()

    client = app.test_client()
    with client.session_transaction() as sess:
        sess["role"] = "ESTAGIO"

    response = client.get("/pagamento/estagios?mes=2026-02")
    assert response.status_code == 200
    assert b"Candidato Est" in response.data
    assert "Estagiária Março".encode("utf-8") not in response.data
    assert "Estagiário encerrado".encode("utf-8") not in response.data
    assert b"950" in response.data
    assert "Vínculos na competência".encode("utf-8") in response.data
    assert "Estagiário com pendências".encode("utf-8") in response.data
    assert "Vigência parcial na competência".encode("utf-8") in response.data
    assert "Retroativo sem competência própria".encode("utf-8") in response.data


def test_estagio_payment_export_requires_confirmation_and_contains_review_sheet(tmp_path, monkeypatch):
    from io import BytesIO
    from openpyxl import load_workbook

    app = build_app(tmp_path, monkeypatch)
    seed_records()
    conn = models.get_conn()
    conn.execute(
        """UPDATE contratos SET valor_bolsa=950,aux_transporte=180,banco='Banco Demo',
           agencia='1234',conta='56789-0',processo='23000.000001/2026-00'
           WHERE id=1"""
    )
    conn.commit()
    conn.close()

    client = app.test_client()
    with client.session_transaction() as sess:
        sess["role"] = "ESTAGIO"

    rejected = client.post("/pagamento/estagios/exportar", data={"mes": "2026-02"})
    assert rejected.status_code == 302
    assert "/pagamento/estagios" in rejected.headers["Location"]

    exported = client.post("/pagamento/estagios/exportar", data={
        "mes": "2026-02", "confirmar_conferencia": "1"
    })
    assert exported.status_code == 200
    assert exported.mimetype == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    workbook = load_workbook(BytesIO(exported.data), data_only=True)
    assert workbook.sheetnames == ["Pagamento Estágios", "Conferência"]
    sheet = workbook["Pagamento Estágios"]
    assert sheet["A7"].value == "#"
    assert sheet["B7"].value == "NOME"
    assert sheet["B8"].value == "Candidato Estágio"
    assert sheet["G8"].value == 950
    assert workbook["Conferência"]["A3"].value == "NOME"


def test_estagio_payment_module_is_restricted_to_estagio_role(tmp_path, monkeypatch):
    app = build_app(tmp_path, monkeypatch)
    seed_records()
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["role"] = "BOLSA"
    assert client.get("/pagamento/estagios").status_code == 403
    assert client.post("/pagamento/estagios/exportar", data={
        "mes": "2026-02", "confirmar_conferencia": "1"
    }).status_code == 403


def test_payment_sheet_inline_edits_persist_and_recalculate(tmp_path, monkeypatch):
    app = build_app(tmp_path, monkeypatch)
    seed_records()
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["role"] = "ESTAGIO"

    page = client.get("/pagamento/estagios?mes=2026-02")
    assert page.status_code == 200
    assert b"Obs. Retroativos" in page.data
    assert b"Conta Corrente" in page.data
    assert b"Salvar altera" in page.data

    saved = client.post("/pagamento/estagios/salvar", data={
        "mes": "2026-02",
        "registro_1__valor_bolsa": "1250.50",
        "registro_1__aux_transporte": "220.00",
        "registro_1__banco": "Banco de Demonstração",
        "registro_1__agencia": "1234",
        "registro_1__conta": "98765-4",
        "registro_1__retroativo": "300.00",
        "registro_1__obs_retroativo": "Diferença referente a fevereiro",
        "registro_1__processo": "23000.000001/2026-00",
    })
    assert saved.status_code == 302
    assert "/pagamento/estagios?mes=2026-02" in saved.headers["Location"]

    conn = models.get_conn()
    row = conn.execute(
        """SELECT valor_bolsa,valor_transporte,banco,agencia,conta,valor_retroativo,
                  obs_retroativo,processo,status
           FROM pagamentos WHERE contrato_id=1 AND competencia='2026-02'"""
    ).fetchone()
    contrato = conn.execute("SELECT valor_bolsa,aux_transporte,banco FROM contratos WHERE id=1").fetchone()
    conn.close()
    assert float(row["valor_bolsa"]) == 1250.50
    assert float(row["valor_transporte"]) == 220.00
    assert row["banco"] == "Banco de Demonstração"
    assert row["agencia"] == "1234"
    assert row["conta"] == "98765-4"
    assert float(row["valor_retroativo"]) == 300.00
    assert row["obs_retroativo"] == "Diferença referente a fevereiro"
    assert row["processo"] == "23000.000001/2026-00"
    assert row["status"] == "PREVIA"
    assert float(contrato["valor_bolsa"]) == 900
    assert contrato["aux_transporte"] is None
    assert contrato["banco"] is None

    refreshed = client.get("/pagamento/estagios?mes=2026-02")
    assert b"1.250,50" in refreshed.data or b"1250.5" in refreshed.data


def test_payment_sheet_inline_edit_is_scoped_to_estagio_role_and_competence(tmp_path, monkeypatch):
    app = build_app(tmp_path, monkeypatch)
    seed_records()
    conn = models.get_conn()
    conn.execute(
        """INSERT INTO contratos (candidato_id,unidade_id,modalidade,data_inicio,status,valor_bolsa)
           VALUES (2,1,'BOLSA','2026-02-01','ATIVO',1000)"""
    )
    conn.commit()
    conn.close()
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["role"] = "BOLSA"
    assert client.post("/pagamento/estagios/salvar", data={
        "mes": "2026-02", "registro_1__banco": "Não autorizado"
    }).status_code == 403

    with client.session_transaction() as sess:
        sess["role"] = "ESTAGIO"
    # The Bolsa contract (id 2) is never in the eligible Estágio result set.
    client.post("/pagamento/estagios/salvar", data={
        "mes": "2026-02", "registro_2__banco": "Não alterar"
    })
    conn = models.get_conn()
    row = conn.execute("SELECT banco FROM contratos WHERE id=2").fetchone()
    payment = conn.execute("SELECT COUNT(*) FROM pagamentos WHERE contrato_id=2 AND competencia='2026-02'").fetchone()[0]
    conn.close()
    assert row["banco"] is None
    assert payment == 0


def test_contract_list_edit_opens_full_contract_editor_for_both_roles(tmp_path, monkeypatch):
    app = build_app(tmp_path, monkeypatch)
    seed_records()
    client = app.test_client()

    with client.session_transaction() as sess:
        sess["role"] = "ESTAGIO"
    estagio = client.get("/contratos/1?editar=1")
    assert estagio.status_code == 200
    assert b"Editar dados do contrato" in estagio.data
    assert b"getOrCreateInstance" in estagio.data
    assert b'name="prazo_maximo_meses"' in estagio.data

    conn = models.get_conn()
    conn.execute(
        """INSERT INTO contratos (candidato_id,unidade_id,modalidade,data_inicio,status,valor_bolsa)
           VALUES (2,1,'BOLSA','2026-02-01','ATIVO',1000)"""
    )
    conn.commit()
    bolsa_id = conn.execute("SELECT MAX(id) AS id FROM contratos").fetchone()["id"]
    conn.close()
    with client.session_transaction() as sess:
        sess["role"] = "BOLSA"
    bolsa = client.get(f"/contratos/{bolsa_id}?editar=1")
    assert bolsa.status_code == 200
    assert b"Editar dados do contrato" in bolsa.data



def test_payment_competence_is_saved_closed_and_immutable(tmp_path, monkeypatch):
    app = build_app(
        tmp_path, monkeypatch,
        ESTAGIO_USERNAME="estagio",
        ESTAGIO_PASSWORD_HASH=generate_password_hash("test-password"),
    )
    seed_records()
    client = app.test_client()
    login(client, "ESTAGIO", "estagio")

    preview = client.get("/pagamento/estagios?mes=2026-12")
    assert preview.status_code == 200
    assert b"Hist\xc3\xb3rico de Pagamentos" in preview.data
    assert b'name="registro_1__retroativo" value="0"' in preview.data

    values = {
        "mes": "2026-12",
        "registro_1__valor_bolsa": "950.00",
        "registro_1__aux_transporte": "180.00",
        "registro_1__retroativo": "75.50",
        "registro_1__obs_retroativo": "Diferença referente a outubro",
        "registro_1__banco": "Banco Teste",
        "registro_1__agencia": "1234",
        "registro_1__conta": "56789-0",
        "registro_1__processo": "23000.000001/2026-01",
    }
    response = client.post("/pagamento/estagios/fechar", data=values)
    assert response.status_code == 302

    conn = models.get_conn()
    saved = conn.execute(
        "SELECT * FROM pagamentos WHERE contrato_id=1 AND competencia='2026-12'"
    ).fetchone()
    assert saved["status"] == "FECHADO"
    assert float(saved["valor_bolsa"]) == 950.00
    assert float(saved["valor_transporte"]) == 180.00
    assert float(saved["valor_retroativo"]) == 75.50
    conn.close()

    values["registro_1__valor_bolsa"] = "1200.00"
    client.post("/pagamento/estagios/salvar", data=values)
    conn = models.get_conn()
    saved = conn.execute(
        "SELECT valor_bolsa,status FROM pagamentos WHERE contrato_id=1 AND competencia='2026-12'"
    ).fetchone()
    assert float(saved["valor_bolsa"]) == 950.00
    assert saved["status"] == "FECHADO"
    conn.close()

    old_month = client.get("/pagamento/estagios?mes=2026-11")
    assert old_month.status_code == 200
    assert b'name="registro_1__retroativo" value="0"' in old_month.data


def test_bolsa_payment_workspace_and_manager_reopen(tmp_path, monkeypatch):
    app = build_app(
        tmp_path, monkeypatch,
        BOLSA_USERNAME="bolsa",
        BOLSA_PASSWORD_HASH=generate_password_hash("test-password"),
        GESTOR_USERNAME="gestor",
        GESTOR_PASSWORD_HASH=generate_password_hash("test-password"),
    )
    seed_records()
    conn = models.get_conn()
    conn.execute(
        """INSERT INTO contratos
           (candidato_id,unidade_id,modalidade,data_inicio,status,valor_bolsa)
           VALUES (2,1,'BOLSA','2026-02-01','ATIVO',700)"""
    )
    conn.commit()
    conn.close()

    client = app.test_client()
    login(client, "BOLSA", "bolsa")
    assert client.get("/pagamento/bolsas?mes=2026-12").status_code == 200
    closed = client.post("/pagamento/bolsas/fechar", data={
        "mes": "2026-12",
        "registro_2__valor_bolsa": "700.00",
        "registro_2__aux_transporte": "0",
        "registro_2__retroativo": "0",
        "registro_2__obs_retroativo": "",
        "registro_2__banco": "Banco",
        "registro_2__agencia": "1",
        "registro_2__conta": "2",
        "registro_2__processo": "PROC-1",
    })
    assert closed.status_code == 302
    conn = models.get_conn()
    payment = conn.execute("SELECT id,status FROM pagamentos WHERE contrato_id=2").fetchone()
    payment_id = payment["id"]
    assert payment["status"] == "FECHADO"
    conn.close()

    client.post("/logout")
    login(client, "GESTOR", "gestor")
    reopened = client.post(f"/pagamentos/{payment_id}/reabrir")
    assert reopened.status_code == 302
    conn = models.get_conn()
    payment = conn.execute("SELECT status FROM pagamentos WHERE id=?", (payment_id,)).fetchone()
    assert payment["status"] == "PREVIA"
    conn.close()


def test_deleted_candidate_can_be_restored_from_manager_trash(tmp_path, monkeypatch):
    app = build_app(tmp_path, monkeypatch)
    seed_records()
    _create_admin_account()
    conn = models.get_conn()
    conn.execute(
        """INSERT INTO encaminhamentos (candidato_id, unidade_id, modalidade, status, data_envio)
           VALUES (1,1,'ESTAGIO','ENVIADO','2026-01-12')"""
    )
    conn.execute(
        """INSERT INTO frequencias (contrato_id, mes_ref, status_freq)
           VALUES (1,'2026-02','PENDENTE')"""
    )
    conn.execute(
        """INSERT INTO pagamentos (contrato_id, competencia, valor_bolsa, status)
           VALUES (1,'2026-02',900,'FECHADO')"""
    )
    conn.commit()
    conn.close()
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["role"] = "ESTAGIO"
        sess["username"] = "operador-estagio"
    deleted = client.post("/registros/excluir", data={
        "tipo": "candidato", "ids": ["1"], "senha_administrador": "senha-admin-segura",
        "motivo_exclusao": "Registro de demonstração removido por engano"
    })
    assert deleted.status_code == 302
    conn = models.get_conn()
    item = conn.execute("SELECT id FROM lixeira_registros").fetchone()
    assert item is not None
    assert conn.execute("SELECT COUNT(*) FROM logs_auditoria WHERE acao='EXCLUIR_PARA_LIXEIRA'").fetchone()[0] == 1
    conn.close()
    with client.session_transaction() as sess:
        sess["role"] = "GESTOR"
        sess["username"] = "admin-teste"
        sess["display_name"] = "Administrador Geral"
    assert client.get("/lixeira").status_code == 200
    restored = client.post(f"/lixeira/{item['id']}/restaurar", data={
        "motivo_restauracao": "Exclusão realizada por engano"
    })
    assert restored.status_code == 302
    conn = models.get_conn()
    assert conn.execute("SELECT COUNT(*) FROM candidatos WHERE id=1").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM contratos WHERE id=1").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM encaminhamentos WHERE candidato_id=1").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM frequencias WHERE contrato_id=1").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM pagamentos WHERE contrato_id=1 AND status='FECHADO'").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM lixeira_registros WHERE restaurado_em IS NOT NULL").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM logs_auditoria WHERE acao='RESTAURAR'").fetchone()[0] == 1
    conn.close()


def test_only_manager_can_access_trash(tmp_path, monkeypatch):
    app = build_app(tmp_path, monkeypatch)
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["role"] = "ESTAGIO"
    assert client.get("/lixeira").status_code == 403
    assert client.post("/lixeira/1/restaurar", data={"motivo_restauracao":"Teste válido"}).status_code == 403
