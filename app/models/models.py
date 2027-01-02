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

    c.execute("""
    CREATE TABLE IF NOT EXISTS logs_exclusao (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ocorrido_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        usuario_executor TEXT NOT NULL,
        role_executor TEXT NOT NULL,
        tipo_registro TEXT NOT NULL,
        quantidade_excluida INTEGER NOT NULL
    )""")

    c.execute("""
    CREATE TABLE IF NOT EXISTS lixeira_registros (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ocorrido_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        usuario_executor TEXT NOT NULL,
        role_executor TEXT NOT NULL,
        modalidade TEXT NOT NULL,
        tipo_registro TEXT NOT NULL,
        quantidade INTEGER NOT NULL,
        motivo TEXT,
        payload TEXT NOT NULL,
        restaurado_em TEXT,
        restaurado_por TEXT
    )""")
    c.execute("""
    CREATE TABLE IF NOT EXISTS logs_auditoria (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ocorrido_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        usuario_executor TEXT NOT NULL,
        role_executor TEXT NOT NULL,
        acao TEXT NOT NULL,
        entidade TEXT NOT NULL,
        entidade_id TEXT,
        detalhes TEXT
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
        observacoes     TEXT,
        prazo_inicial_meses INTEGER,
        prazo_prorrogacao_meses INTEGER,
        prazo_maximo_meses INTEGER,
        alerta_dias_1 INTEGER,
        alerta_dias_2 INTEGER
    )""")


    # Histórico financeiro imutável por contrato e competência.
    c.execute("""
    CREATE TABLE IF NOT EXISTS pagamentos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        contrato_id INTEGER NOT NULL REFERENCES contratos(id) ON DELETE RESTRICT,
        competencia TEXT NOT NULL,
        valor_bolsa NUMERIC(12,2) NOT NULL DEFAULT 0,
        valor_transporte NUMERIC(12,2) NOT NULL DEFAULT 0,
        valor_retroativo NUMERIC(12,2) NOT NULL DEFAULT 0,
        obs_retroativo TEXT,
        banco TEXT,
        agencia TEXT,
        conta TEXT,
        processo TEXT,
        status TEXT NOT NULL DEFAULT 'PREVIA' CHECK(status IN ('PREVIA','FECHADO')),
        criado_por TEXT,
        data_registro TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(contrato_id, competencia)
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_pagamentos_competencia ON pagamentos(competencia,status)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_pagamentos_contrato ON pagamentos(contrato_id,competencia DESC)")

    # Regras de prazo configuráveis por modalidade e sobrescritas opcionais por contrato.
    c.execute("""
    CREATE TABLE IF NOT EXISTS regras_prazo (
        modalidade TEXT PRIMARY KEY CHECK(modalidade IN ('ESTAGIO','BOLSA')),
        vigencia_inicial_meses INTEGER NOT NULL DEFAULT 12,
        prorrogacao_meses INTEGER NOT NULL DEFAULT 12,
        limite_maximo_meses INTEGER NOT NULL DEFAULT 24,
        alerta_dias_1 INTEGER NOT NULL DEFAULT 30,
        alerta_dias_2 INTEGER NOT NULL DEFAULT 15,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")
    for modalidade in ("ESTAGIO", "BOLSA"):
        c.execute("""INSERT INTO regras_prazo
            (modalidade,vigencia_inicial_meses,prorrogacao_meses,limite_maximo_meses,alerta_dias_1,alerta_dias_2)
            VALUES (?,12,12,24,30,15) ON CONFLICT(modalidade) DO NOTHING""", (modalidade,))

    contrato_columns = {
        "prazo_inicial_meses": "INTEGER",
        "prazo_prorrogacao_meses": "INTEGER",
        "prazo_maximo_meses": "INTEGER",
        "alerta_dias_1": "INTEGER",
        "alerta_dias_2": "INTEGER",
    }
    if os.environ.get("DATABASE_URL"):
        for column, kind in contrato_columns.items():
            c.execute(f"ALTER TABLE public.contratos ADD COLUMN IF NOT EXISTS {column} {kind}")
    else:
        existing_contract_columns = {row[1] for row in c.execute("PRAGMA table_info(contratos)").fetchall()}
        for column, kind in contrato_columns.items():
            if column not in existing_contract_columns:
                c.execute(f"ALTER TABLE contratos ADD COLUMN {column} {kind}")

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


    # Campos de contato do departamento (migração compatível com SQLite e PostgreSQL).
    if os.environ.get("DATABASE_URL"):
        c.execute("ALTER TABLE public.unidades ADD COLUMN IF NOT EXISTS responsavel_nome TEXT")
        c.execute("ALTER TABLE public.unidades ADD COLUMN IF NOT EXISTS responsavel_email TEXT")
    else:
        existing = {row[1] for row in c.execute("PRAGMA table_info(unidades)").fetchall()}
        if "responsavel_nome" not in existing:
            c.execute("ALTER TABLE unidades ADD COLUMN responsavel_nome TEXT")
        if "responsavel_email" not in existing:
            c.execute("ALTER TABLE unidades ADD COLUMN responsavel_email TEXT")

    c.execute("""
    CREATE TABLE IF NOT EXISTS encaminhamentos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        candidato_id INTEGER NOT NULL REFERENCES candidatos(id),
        unidade_id INTEGER NOT NULL REFERENCES unidades(id),
        vaga_id INTEGER REFERENCES vagas(id),
        modalidade TEXT NOT NULL CHECK(modalidade IN ('ESTAGIO','BOLSA')),
        status TEXT NOT NULL DEFAULT 'ENVIADO'
          CHECK(status IN ('ENVIADO','EM_ANALISE','APROVADO','REJEITADO','DESISTIU')),
        data_envio TEXT NOT NULL,
        data_resposta TEXT,
        observacao TEXT,
        observacao_resposta TEXT
    )""")
    if os.environ.get("DATABASE_URL"):
        c.execute("ALTER TABLE public.encaminhamentos ADD COLUMN IF NOT EXISTS data_aguardando_resposta TEXT")
    else:
        encaminhamento_columns = {row[1] for row in c.execute("PRAGMA table_info(encaminhamentos)").fetchall()}
        if "data_aguardando_resposta" not in encaminhamento_columns:
            c.execute("ALTER TABLE encaminhamentos ADD COLUMN data_aguardando_resposta TEXT")
    c.execute("CREATE INDEX IF NOT EXISTS idx_encaminhamentos_fila ON encaminhamentos(modalidade,status,candidato_id)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_encaminhamentos_unidade ON encaminhamentos(modalidade,unidade_id,status)")


    # Controle de avisos e confirmações dos contratos de estágio.
    c.execute("""
    CREATE TABLE IF NOT EXISTS avisos_renovacao (
        contrato_id INTEGER PRIMARY KEY REFERENCES contratos(id),
        ciclo TEXT NOT NULL DEFAULT '12' CHECK(ciclo IN ('12','24')),
        quantidade INTEGER NOT NULL DEFAULT 0,
        ultimo_envio_em TEXT,
        confirmacao TEXT CHECK(confirmacao IN ('RENOVACAO','ENCERRAMENTO')),
        confirmada_em TEXT
    )""")

    # Catálogo PROMULTI: idempotente e sem alterar tetos existentes.
    from ..data.unidades_promulti import seed_unidades_promulti
    seed_unidades_promulti(conn)

    # CPFs distintos para os três registros fictícios da demonstração.
    # A migração só altera os CPFs-placeholder zerados, preservando dados reais.
    cpfs_demo = {
        "Ana Exemplo": ("11111111111", ("00000000000", "90000000001")),
        "Bruno Modelo": ("22222222222", ("00000000000", "90000000002")),
        "Carla Teste": ("33333333333", ("00000000000", "90000000003")),
    }
    for nome_demo, (cpf_demo, placeholders) in cpfs_demo.items():
        c.execute("""UPDATE candidatos SET cpf=?
            WHERE LOWER(nome) LIKE LOWER(?)
              AND REPLACE(REPLACE(REPLACE(REPLACE(cpf,'.',''),'-',''),'/',''),' ','') IN (?,?)""",
            (cpf_demo, nome_demo + "%", *placeholders))

    if os.environ.get("DATABASE_URL"):
        c.execute("ALTER TABLE public.usuarios_sistema ENABLE ROW LEVEL SECURITY")
        c.execute("REVOKE ALL PRIVILEGES ON TABLE public.usuarios_sistema FROM anon, authenticated")
        c.execute("ALTER TABLE public.usuarios_contato ENABLE ROW LEVEL SECURITY")
        c.execute("REVOKE ALL PRIVILEGES ON TABLE public.usuarios_contato FROM anon, authenticated")
        c.execute("ALTER TABLE public.tokens_recuperacao ENABLE ROW LEVEL SECURITY")
        c.execute("REVOKE ALL PRIVILEGES ON TABLE public.tokens_recuperacao FROM anon, authenticated")
        c.execute("ALTER TABLE public.logs_exclusao ENABLE ROW LEVEL SECURITY")
        c.execute("REVOKE ALL PRIVILEGES ON TABLE public.logs_exclusao FROM anon, authenticated")
        c.execute("ALTER TABLE public.pagamentos ENABLE ROW LEVEL SECURITY")
        c.execute("REVOKE ALL PRIVILEGES ON TABLE public.pagamentos FROM anon, authenticated")

    conn.commit()
    conn.close()



def obter_regra_prazo(modalidade, conn=None, contrato=None):
    """Retorna a regra vigente, mesclada com sobrescritas do contrato quando houver."""
    owns_connection = conn is None
    conn = conn or get_conn()
    try:
        row = conn.execute("SELECT * FROM regras_prazo WHERE modalidade=?", (modalidade,)).fetchone()
        regra = dict(row) if row else {
            "modalidade": modalidade, "vigencia_inicial_meses": 12,
            "prorrogacao_meses": 12, "limite_maximo_meses": 24,
            "alerta_dias_1": 30, "alerta_dias_2": 15,
        }
        if contrato:
            override_columns = {
                "vigencia_inicial_meses": "prazo_inicial_meses",
                "prorrogacao_meses": "prazo_prorrogacao_meses",
                "limite_maximo_meses": "prazo_maximo_meses",
                "alerta_dias_1": "alerta_dias_1",
                "alerta_dias_2": "alerta_dias_2",
            }
            for key, override_key in override_columns.items():
                value = contrato.get(override_key) if hasattr(contrato, "get") else contrato[override_key]
                if value is not None:
                    regra[key] = int(value)
        return regra
    finally:
        if owns_connection:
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


def calcular_prazos(modalidade=None):
    """Calcula limites e alertas usando regras atuais e eventuais exceções do contrato."""
    conn = get_conn()
    hoje = date.today()
    itens = []
    try:
        sql = """
            SELECT ct.id, ct.candidato_id, ct.processo, cd.nome, cd.cpf, cd.curso, u.nome AS unidade,
                   u.centro, u.responsavel_email AS email_unidade,
                   ct.data_inicio, ct.data_fim, ct.modalidade, ct.status, ct.renovacao,
                   ct.prazo_inicial_meses, ct.prazo_prorrogacao_meses, ct.prazo_maximo_meses,
                   ct.alerta_dias_1, ct.alerta_dias_2,
                   ar.ciclo AS ciclo_aviso, ar.quantidade AS quantidade_avisos,
                   ar.ultimo_envio_em, ar.confirmacao AS confirmacao_centro, ar.confirmada_em
            FROM contratos ct
            JOIN candidatos cd ON cd.id = ct.candidato_id
            JOIN unidades u ON u.id = ct.unidade_id
            LEFT JOIN avisos_renovacao ar ON ar.contrato_id=ct.id
            WHERE ct.status = 'ATIVO'
        """
        params = []
        if modalidade:
            sql += " AND ct.modalidade = ?"
            params.append(modalidade)
        rows = conn.execute(sql + " ORDER BY ct.data_inicio, cd.nome", params).fetchall()
        regras = {}
        for row in rows:
            item = dict(row)
            regra = regras.setdefault(item["modalidade"], obter_regra_prazo(item["modalidade"], conn=conn))
            regra = dict(regra)
            for key, column in (
                ("vigencia_inicial_meses", "prazo_inicial_meses"),
                ("prorrogacao_meses", "prazo_prorrogacao_meses"),
                ("limite_maximo_meses", "prazo_maximo_meses"),
                ("alerta_dias_1", "alerta_dias_1"),
                ("alerta_dias_2", "alerta_dias_2"),
            ):
                if item.get(column) is not None:
                    regra[key] = int(item[column])
            try:
                inicio = datetime.strptime(item["data_inicio"], "%Y-%m-%d").date()
            except (TypeError, ValueError):
                item.update({"cor_prazo":"CINZA","situacao_prazo":"Data de início inválida",
                    "dias_restantes":None,"data_limite_inicial":None,"data_limite_maximo":None,"data_limite_atual":None})
                itens.append(item)
                continue

            meses_iniciais = max(1, int(regra["vigencia_inicial_meses"]))
            meses_prorrogacao = max(1, int(regra["prorrogacao_meses"]))
            meses_maximos = max(meses_iniciais, int(regra["limite_maximo_meses"]))
            alerta_1 = max(0, int(regra["alerta_dias_1"]))
            alerta_2 = max(0, min(alerta_1, int(regra["alerta_dias_2"])))
            limite_inicial = _adicionar_meses(inicio, meses_iniciais)
            limite_maximo = _adicionar_meses(inicio, meses_maximos)
            prorrogado = (item.get("renovacao") or "NAO").upper() == "SIM"
            try:
                limite_informado = datetime.strptime(item["data_fim"], "%Y-%m-%d").date() if item.get("data_fim") else (limite_maximo if prorrogado else limite_inicial)
                limite_etapa = limite_maximo if prorrogado else limite_inicial
                limite_atual = min(limite_informado, limite_etapa)
            except (TypeError, ValueError):
                limite_atual = limite_maximo if prorrogado else limite_inicial

            dias_atual = (limite_atual - hoje).days
            dias_maximo = (limite_maximo - hoje).days
            if (item.get("confirmacao_centro") or "") == "ENCERRAMENTO" and hoje <= limite_atual:
                cor, situacao = "CINZA_AZULADO", "Aguardando desligamento confirmado"
            elif hoje > limite_maximo or hoje > limite_atual:
                cor, situacao = "VERMELHO", "Prazo encerrado"
            elif prorrogado and (0 <= dias_atual <= alerta_1 or 0 <= dias_maximo <= alerta_1):
                cor, situacao = "LARANJA", "Limite de vigência próximo"
            elif not prorrogado and 0 <= dias_atual <= alerta_1:
                cor, situacao = "AMARELO", "Renovação próxima"
            elif prorrogado:
                cor, situacao = "AZUL", "Prorrogado"
            else:
                cor, situacao = "VERDE", "Vigência regular"

            item.update({
                "cor_prazo": cor, "situacao_prazo": situacao, "dias_restantes": dias_atual,
                "data_limite_inicial": limite_inicial.isoformat(),
                "data_limite_maximo": limite_maximo.isoformat(),
                "data_limite_atual": limite_atual.isoformat(),
                "dias_ate_limite_maximo": dias_maximo,
                "alerta_critico": (0 <= dias_atual <= alerta_2) or (prorrogado and 0 <= dias_maximo <= alerta_2),
                "regra_prazo": regra,
            })
            itens.append(item)
    finally:
        conn.close()
    return itens


def calcular_alertas():
    """Compatibilidade com indicadores existentes: retorna apenas prazos de atenção."""
    return [
        item for item in calcular_prazos()
        if item["cor_prazo"] in ("AMARELO", "LARANJA", "VERMELHO")
    ]

def cpf_ativo_em_outro_setor(cpf: str, modalidade: str, unidade_id: int | None = None) -> bool:
    """Bloqueia somente se já existir vínculo ATIVO; contratos encerrados não impedem recontratação."""
    cpf_normalizado = re.sub(r"\D", "", cpf or "")
    conn = get_conn()
    try:
        q = """
            SELECT ct.id FROM contratos ct
            JOIN candidatos cd ON cd.id = ct.candidato_id
            WHERE REPLACE(REPLACE(REPLACE(REPLACE(cd.cpf,'.',''),'-',''),'/',''),' ','') = ?
              AND ct.modalidade = ? AND ct.status = 'ATIVO'
            LIMIT 1
        """
        return conn.execute(q, (cpf_normalizado, modalidade)).fetchone() is not None
    finally:
        conn.close()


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
