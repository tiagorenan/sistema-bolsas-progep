import os
import re
import sqlite3
from datetime import datetime, date

DB_PATH = os.environ.get(
    "DB_PATH",
    os.path.join(os.path.dirname(__file__), "sistema.db"),
)


class PostgresCursor:
    """Adapta a interface usada pelo projeto (placeholders ? e fetch por índice/nome)."""

    def __init__(self, cursor):
        self._cursor = cursor

    def execute(self, sql, params=None):
        sql = re.sub(
            r"\bINTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT\b",
            "BIGSERIAL PRIMARY KEY",
            sql,
            flags=re.IGNORECASE,
        )
        sql = sql.replace("?", "%s")
        self._cursor.execute(sql, params or ())
        return self

    def fetchone(self):
        return self._cursor.fetchone()

    def fetchall(self):
        return self._cursor.fetchall()

    @property
    def rowcount(self):
        return self._cursor.rowcount


class PostgresConnection:
    def __init__(self, connection):
        self._connection = connection

    def cursor(self):
        from psycopg2.extras import DictCursor
        return PostgresCursor(self._connection.cursor(cursor_factory=DictCursor))

    def execute(self, sql, params=None):
        cursor = self.cursor()
        return cursor.execute(sql, params)

    def commit(self):
        self._connection.commit()

    def rollback(self):
        self._connection.rollback()

    def close(self):
        self._connection.close()


def get_conn():
    database_url = os.environ.get("DATABASE_URL")
    if database_url:
        import psycopg2
        return PostgresConnection(psycopg2.connect(database_url))

    os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def init_db():
    conn = get_conn()
    c = conn.cursor()

    # ── Contas de acesso do sistema ────────────────────────────────────
    c.execute("""
    CREATE TABLE IF NOT EXISTS usuarios_sistema (
        role          TEXT PRIMARY KEY CHECK(role IN ('ESTAGIO','BOLSA','GESTOR')),
        username      TEXT NOT NULL UNIQUE,
        display_name  TEXT NOT NULL,
        password_hash TEXT NOT NULL,
        created_at    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")

    # ── E-mails de contato e tokens de segurança ───────────────────────
    c.execute("""
    CREATE TABLE IF NOT EXISTS usuarios_contato (
        role               TEXT PRIMARY KEY REFERENCES usuarios_sistema(role),
        email              TEXT UNIQUE,
        pending_email      TEXT UNIQUE,
        email_verified_at  TEXT,
        updated_at         TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")

    c.execute("""
    CREATE TABLE IF NOT EXISTS tokens_recuperacao (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        role         TEXT NOT NULL REFERENCES usuarios_sistema(role),
        purpose      TEXT NOT NULL CHECK(purpose IN ('password_reset','email_verify')),
        token_hash   TEXT NOT NULL UNIQUE,
        target_email TEXT,
        created_at   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        expires_at   TEXT NOT NULL,
        used_at      TEXT
    )""")

    # ── Unidades e vagas ──────────────────────────────────────────────
    c.execute("""
    CREATE TABLE IF NOT EXISTS unidades (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        centro      TEXT NOT NULL,
        nome        TEXT NOT NULL,
        teto_estagios   INTEGER DEFAULT 0,
        teto_bolsas     INTEGER DEFAULT 0,
        UNIQUE(centro, nome)
    )""")

    c.execute("""
    CREATE TABLE IF NOT EXISTS vagas (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        unidade_id  INTEGER NOT NULL REFERENCES unidades(id),
        modalidade  TEXT NOT NULL CHECK(modalidade IN ('ESTAGIO','BOLSA')),
        status      TEXT NOT NULL DEFAULT 'ABERTA'
                        CHECK(status IN ('ABERTA','EM_SELECAO','OCUPADA')),
        descricao   TEXT
    )""")

    # ── Candidatos / Inscrições ───────────────────────────────────────
    c.execute("""
    CREATE TABLE IF NOT EXISTS candidatos (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        nome            TEXT NOT NULL,
        cpf             TEXT NOT NULL,
        data_nascimento TEXT,
        email           TEXT,
        contatos        TEXT,
        bairro_cidade   TEXT,
        curso           TEXT NOT NULL,
        periodo         TEXT,
        modalidade_cota TEXT,
        campus          TEXT,
        disponibilidade TEXT,
        modalidade      TEXT NOT NULL CHECK(modalidade IN ('ESTAGIO','BOLSA')),
        data_inscricao  TEXT NOT NULL,
        historico_link  TEXT,
        vinculo_link    TEXT,
        UNIQUE(cpf, modalidade, curso)
    )""")

    # ── Contratos ativos ─────────────────────────────────────────────
    c.execute("""
    CREATE TABLE IF NOT EXISTS contratos (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        candidato_id    INTEGER NOT NULL REFERENCES candidatos(id),
        unidade_id      INTEGER NOT NULL REFERENCES unidades(id),
        modalidade      TEXT NOT NULL CHECK(modalidade IN ('ESTAGIO','BOLSA')),
        data_inicio     TEXT NOT NULL,
        data_fim        TEXT,
        data_termino    TEXT,
        motivo_termino  TEXT,
        status          TEXT NOT NULL DEFAULT 'ATIVO'
                            CHECK(status IN ('ATIVO','ENCERRADO','SUSPENSO')),
        valor_bolsa     REAL,
        aux_transporte  REAL,
        banco           TEXT,
        agencia         TEXT,
        conta           TEXT,
        retroativo      REAL DEFAULT 0,
        obs_retroativo  TEXT,
        processo        TEXT,
        tipo_bolsa      TEXT,
        renovacao       TEXT DEFAULT 'NAO',
        alerta_enviado  INTEGER DEFAULT 0,
        observacoes     TEXT
    )""")

    # ── Histórico de rejeições ────────────────────────────────────────
    c.execute("""
    CREATE TABLE IF NOT EXISTS rejeicoes (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        candidato_id    INTEGER NOT NULL REFERENCES candidatos(id),
        unidade_id      INTEGER NOT NULL REFERENCES unidades(id),
        motivo          TEXT,
        data_rejeicao   TEXT NOT NULL
    )""")

    # ── Convocações / Envios para entrevista ─────────────────────────
    c.execute("""
    CREATE TABLE IF NOT EXISTS convocacoes (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        candidato_id    INTEGER NOT NULL REFERENCES candidatos(id),
        unidade_id      INTEGER NOT NULL REFERENCES unidades(id),
        data_envio      TEXT NOT NULL,
        status          TEXT NOT NULL DEFAULT 'ENVIADO'
                            CHECK(status IN ('ENVIADO','APROVADO','REJEITADO','DESISTIU'))
    )""")

    # ── Frequência mensal ─────────────────────────────────────────────
    c.execute("""
    CREATE TABLE IF NOT EXISTS frequencias (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        contrato_id     INTEGER NOT NULL REFERENCES contratos(id),
        mes_ref         TEXT NOT NULL,
        status_freq     TEXT DEFAULT 'PENDENTE'
                            CHECK(status_freq IN ('ENVIOU','NAO_ENVIOU','PENDENTE')),
        oficio          TEXT
    )""")

    # Catálogo PROMULTI: idempotente e sem alterar tetos existentes.
    from ..data.unidades_promulti import seed_unidades_promulti
    seed_unidades_promulti(conn)

    if os.environ.get("DATABASE_URL"):
        c.execute("ALTER TABLE public.usuarios_sistema ENABLE ROW LEVEL SECURITY")
        c.execute("REVOKE ALL PRIVILEGES ON TABLE public.usuarios_sistema FROM anon, authenticated")
        c.execute("ALTER TABLE public.usuarios_contato ENABLE ROW LEVEL SECURITY")
        c.execute("REVOKE ALL PRIVILEGES ON TABLE public.usuarios_contato FROM anon, authenticated")
        c.execute("ALTER TABLE public.tokens_recuperacao ENABLE ROW LEVEL SECURITY")
        c.execute("REVOKE ALL PRIVILEGES ON TABLE public.tokens_recuperacao FROM anon, authenticated")

    conn.commit()
    conn.close()


# ── Helpers ───────────────────────────────────────────────────────────

def _adicionar_meses(data_base: date, quantidade: int) -> date:
    """Soma meses de calendário, limitando o dia ao último dia do mês destino."""
    import calendar
    indice = data_base.month - 1 + quantidade
    ano = data_base.year + indice // 12
    mes = indice % 12 + 1
    dia = min(data_base.day, calendar.monthrange(ano, mes)[1])
    return date(ano, mes, dia)


def calcular_alertas():
    """Retorna alertas legais calculados por meses de calendário, não por blocos de 30 dias."""
    conn = get_conn()
    c = conn.cursor()
    hoje = date.today()
    alertas = []

    try:
        rows = c.execute("""
            SELECT ct.id, cd.nome, cd.cpf, u.nome AS unidade, ct.data_inicio,
                   ct.data_fim, ct.modalidade, ct.status, ct.renovacao
            FROM contratos ct
            JOIN candidatos cd ON cd.id = ct.candidato_id
            JOIN unidades u ON u.id = ct.unidade_id
            WHERE ct.status = 'ATIVO'
        """).fetchall()

        for row in rows:
            registro = dict(row)
            try:
                inicio = datetime.strptime(registro["data_inicio"], "%Y-%m-%d").date()
            except (TypeError, ValueError):
                # Não inventa uma data legal se o cadastro estiver inconsistente.
                continue

            marco_11 = _adicionar_meses(inicio, 11)
            marco_23 = _adicionar_meses(inicio, 23)
            meses = max(0, (hoje.year - inicio.year) * 12 + hoje.month - inicio.month)
            if hoje < _adicionar_meses(inicio, meses):
                meses -= 1

            if registro["data_fim"]:
                try:
                    fim = datetime.strptime(registro["data_fim"], "%Y-%m-%d").date()
                    dias_restantes = (fim - hoje).days
                    if 0 <= dias_restantes <= 30:
                        alertas.append({**registro, "tipo": "VENCIMENTO_PROXIMO",
                                        "dias_restantes": dias_restantes})
                except (TypeError, ValueError):
                    pass

            if hoje >= marco_23:
                alertas.append({**registro, "tipo": "ENCERRAMENTO_OBRIGATORIO",
                                "meses": meses, "data_marco": marco_23.isoformat()})
            elif hoje >= marco_11 and registro["renovacao"] != "SIM":
                alertas.append({**registro, "tipo": "CONFIRMAR_RENOVACAO",
                                "meses": meses, "data_marco": marco_11.isoformat()})
    finally:
        conn.close()
    return alertas


def cpf_ativo_em_outro_setor(cpf: str, modalidade: str, unidade_id: int | None = None) -> bool:
    conn = get_conn()
    c = conn.cursor()
    q = """
        SELECT ct.id FROM contratos ct
        JOIN candidatos cd ON cd.id = ct.candidato_id
        WHERE cd.cpf = ? AND ct.modalidade = ? AND ct.status = 'ATIVO'
    """
    params = [cpf, modalidade]
    # A regra institucional impede qualquer segundo contrato ativo do mesmo CPF na modalidade, inclusive na mesma unidade.
    result = c.execute(q, params).fetchone()
    conn.close()
    return result is not None


def vagas_disponiveis(unidade_id: int, modalidade: str) -> int:
    conn = get_conn()
    c = conn.cursor()
    u = c.execute("SELECT teto_estagios, teto_bolsas FROM unidades WHERE id=?",
                  (unidade_id,)).fetchone()
    if not u:
        conn.close()
        return 0
    teto = u["teto_estagios"] if modalidade == "ESTAGIO" else u["teto_bolsas"]
    ativos = c.execute("""
        SELECT COUNT(*) FROM contratos WHERE unidade_id=? AND modalidade=? AND status='ATIVO'
    """, (unidade_id, modalidade)).fetchone()[0]
    conn.close()
    return max(0, teto - ativos)
