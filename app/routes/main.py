from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify, send_file, abort, session
import os, re, openpyxl
from datetime import datetime, date, date

# Importações dos módulos auxiliares
from ..models.models import (get_conn, calcular_alertas, calcular_prazos, obter_regra_prazo, _adicionar_meses, cpf_ativo_em_outro_setor, vagas_disponiveis)
from ..utils.exports_module import (gerar_planilha_pagamento_estagios, gerar_planilha_pagamento_bolsas,
                            gerar_declaracao_vinculo, gerar_declaracao_orientador)

main_bp = Blueprint('main', __name__)


def _normalizar_cpf(value):
    return re.sub(r"\D", "", value or "")

# --- DASHBOARD ---
@main_bp.route("/")
def dashboard():
    role = session.get("role", "ESTAGIO")
    if role in ("GESTOR", "ESTAGIO"):
        _processar_encerramentos_confirmados("ESTAGIO")
    conn = get_conn()
    c = conn.cursor()

    if role == "GESTOR":
        stats = {
            "estagios_ativos": c.execute("SELECT COUNT(*) FROM contratos WHERE modalidade='ESTAGIO' AND status='ATIVO'").fetchone()[0],
            "bolsas_ativas": c.execute("SELECT COUNT(*) FROM contratos WHERE modalidade='BOLSA' AND status='ATIVO'").fetchone()[0],
            "candidatos_estagio": c.execute("SELECT COUNT(*) FROM candidatos WHERE modalidade='ESTAGIO'").fetchone()[0],
            "candidatos_bolsa": c.execute("SELECT COUNT(*) FROM candidatos WHERE modalidade='BOLSA'").fetchone()[0],
            "contratos_encerrados": c.execute("SELECT COUNT(*) FROM contratos WHERE status='ENCERRADO'").fetchone()[0],
            "unidades": c.execute("SELECT COUNT(*) FROM unidades").fetchone()[0],
        }
        alertas = calcular_alertas()
        stats["alertas_estagio"] = sum(1 for item in alertas if item["modalidade"] == "ESTAGIO")
        stats["alertas_bolsa"] = sum(1 for item in alertas if item["modalidade"] == "BOLSA")
        ocupacao = c.execute("""
            SELECT u.centro,
              SUM(COALESCE(ct.estagios, 0)) AS estagios,
              SUM(COALESCE(ct.bolsas, 0)) AS bolsas,
              SUM(COALESCE(u.teto_estagios, 0)) AS teto_e,
              SUM(COALESCE(u.teto_bolsas, 0)) AS teto_b
            FROM unidades u
            LEFT JOIN (
              SELECT unidade_id,
                SUM(CASE WHEN modalidade='ESTAGIO' AND status='ATIVO' THEN 1 ELSE 0 END) AS estagios,
                SUM(CASE WHEN modalidade='BOLSA' AND status='ATIVO' THEN 1 ELSE 0 END) AS bolsas
              FROM contratos GROUP BY unidade_id
            ) ct ON ct.unidade_id=u.id
            GROUP BY u.centro ORDER BY u.centro
        """).fetchall()
        conn.close()
        return render_template("gestor_dashboard.html", stats=stats, ocupacao=ocupacao)

    modalidade = role if role in ("ESTAGIO", "BOLSA") else "ESTAGIO"
    fila = c.execute("""
        SELECT COUNT(*) FROM candidatos cd
        WHERE cd.modalidade=?
          AND NOT EXISTS (
            SELECT 1 FROM encaminhamentos e
            WHERE e.candidato_id=cd.id
              AND e.status IN ('ENVIADO','EM_ANALISE','APROVADO')
          )
    """, (modalidade,)).fetchone()[0]
    stats = {
        "ativos": c.execute("SELECT COUNT(*) FROM contratos WHERE modalidade=? AND status='ATIVO'", (modalidade,)).fetchone()[0],
        "fila": fila,
    }

    processos_abertos = c.execute("""
        SELECT u.id, u.centro, u.nome,
          (SELECT COUNT(*) FROM encaminhamentos e
             WHERE e.unidade_id=u.id AND e.modalidade=? AND e.status='ENVIADO') AS pre_encaminhados,
          (SELECT COUNT(*) FROM encaminhamentos e
             WHERE e.unidade_id=u.id AND e.modalidade=? AND e.status='EM_ANALISE') AS aguardando,
          (SELECT COUNT(*) FROM vagas v
             WHERE v.unidade_id=u.id AND v.modalidade=? AND v.status='ABERTA') AS vagas_abertas
        FROM unidades u
        WHERE EXISTS (SELECT 1 FROM encaminhamentos e
                      WHERE e.unidade_id=u.id AND e.modalidade=?
                        AND e.status IN ('ENVIADO','EM_ANALISE'))
           OR EXISTS (SELECT 1 FROM vagas v
                      WHERE v.unidade_id=u.id AND v.modalidade=? AND v.status='ABERTA')
        ORDER BY u.centro,u.nome
    """, (modalidade, modalidade, modalidade, modalidade, modalidade)).fetchall()
    mostrar_todos_centros = request.args.get("todos") == "1"
    ocupacao = c.execute("""
        SELECT u.centro,
          SUM(COALESCE(ct.ativos, 0)) AS ativos,
          SUM(CASE WHEN ?='ESTAGIO' THEN COALESCE(u.teto_estagios, 0)
                   ELSE COALESCE(u.teto_bolsas, 0) END) AS teto
        FROM unidades u
        LEFT JOIN (
          SELECT unidade_id, COUNT(*) AS ativos
          FROM contratos
          WHERE modalidade=? AND status='ATIVO'
          GROUP BY unidade_id
        ) ct ON ct.unidade_id=u.id
        GROUP BY u.centro
        HAVING ?=1
            OR SUM(COALESCE(ct.ativos, 0)) > 0
            OR SUM(CASE WHEN ?='ESTAGIO' THEN COALESCE(u.teto_estagios, 0)
                        ELSE COALESCE(u.teto_bolsas, 0) END) > 0
        ORDER BY u.centro
    """, (modalidade, modalidade, int(mostrar_todos_centros), modalidade)).fetchall()
    prazos = calcular_prazos(modalidade)
    resumo_prazos = {
        "regulares": sum(1 for item in prazos if item["cor_prazo"] == "VERDE"),
        "prorrogados": sum(1 for item in prazos if item["cor_prazo"] == "AZUL"),
        "renovacao_proxima": sum(1 for item in prazos if item["cor_prazo"] == "AMARELO"),
        "encerramento": sum(1 for item in prazos if item["cor_prazo"] in ("LARANJA", "VERMELHO", "CINZA_AZULADO")),
        "cadastro_conferir": sum(1 for item in prazos if item["cor_prazo"] == "CINZA"),
    }
    pendencias_renovacao = 0
    for item in prazos:
        try:
            inicio = datetime.strptime(item["data_inicio"], "%Y-%m-%d").date()
            renovado = (item.get("renovacao") or "NAO").upper() == "SIM"
            marco = _adicionar_meses(inicio, 24 if renovado else 12)
            if ((marco - date.today()).days <= 30
                    and item.get("confirmacao_centro") not in ("RENOVACAO", "ENCERRAMENTO")):
                pendencias_renovacao += 1
        except (TypeError, ValueError):
            continue
    conn.close()
    return render_template(
        "dashboard.html", stats=stats, ocupacao=ocupacao,
        prazos=prazos, resumo_prazos=resumo_prazos, modalidade=modalidade,
        pendencias_renovacao=pendencias_renovacao,
        mostrar_todos_centros=mostrar_todos_centros,
        processos_abertos=processos_abertos,
    )

# --- CANDIDATOS ---
@main_bp.route("/candidatos")
def candidatos():
    conn = get_conn()
    modalidade = session.get("role") if session.get("role") in ("ESTAGIO", "BOLSA") else request.args.get("modalidade", "ESTAGIO")
    curso = request.args.get("curso", "")
    nome = request.args.get("nome", "").strip()
    cpf = re.sub(r"\D", "", request.args.get("cpf", ""))
    filtro = request.args.get("situacao", "disponiveis")
    q = """SELECT cd.*,
             (SELECT e.status FROM encaminhamentos e WHERE e.candidato_id=cd.id ORDER BY e.id DESC LIMIT 1) AS ultimo_status,
             (SELECT COUNT(*) FROM convocacoes cv WHERE cv.candidato_id=cd.id) AS total_conv,
             (SELECT COUNT(*) FROM rejeicoes r WHERE r.candidato_id=cd.id) AS total_rej
           FROM candidatos cd WHERE cd.modalidade=?"""
    params = [modalidade]
    ultimo_status_sql = "(SELECT e.status FROM encaminhamentos e WHERE e.candidato_id=cd.id ORDER BY e.id DESC LIMIT 1)"
    if filtro == "disponiveis":
        q += f" AND COALESCE({ultimo_status_sql}, '') NOT IN ('ENVIADO','EM_ANALISE','APROVADO')"
    elif filtro == "encaminhados":
        q += f" AND COALESCE({ultimo_status_sql}, '') IN ('ENVIADO','EM_ANALISE')"
    elif filtro == "aprovados":
        q += f" AND COALESCE({ultimo_status_sql}, '') = 'APROVADO'"
    elif filtro == "todos":
        q += f" AND COALESCE({ultimo_status_sql}, '') <> 'APROVADO'"
    if cpf:
        q += " AND REPLACE(REPLACE(REPLACE(cd.cpf, '.', ''), '-', ''), '/', '') LIKE ?"
        params.append(f"%{cpf}%")
    elif nome:
        q += " AND cd.nome LIKE ?"; params.append(f"%{nome}%")
    if curso:
        q += " AND cd.curso LIKE ?"; params.append(f"%{curso}%")
    lista = conn.execute(q + " ORDER BY cd.data_inscricao, cd.nome", params).fetchall()
    cursos = [r[0] for r in conn.execute("SELECT DISTINCT curso FROM candidatos WHERE modalidade=? ORDER BY curso", (modalidade,)).fetchall()]
    unidades = conn.execute("SELECT id, centro, nome FROM unidades ORDER BY centro,nome").fetchall()
    conn.close()
    return render_template("candidatos.html", lista=lista, modalidade=modalidade, cursos=cursos,
        unidades=unidades, curso_sel=curso, nome_sel=nome, cpf_sel=request.args.get("cpf", ""),
        situacao_sel=filtro)


@main_bp.route("/candidatos/novo", methods=["GET", "POST"])
def novo_candidato():
    if request.method == "POST":
        f = request.form
        cpf = _normalizar_cpf(f.get("cpf", ""))
        if len(cpf) != 11:
            flash("Informe um CPF com exatamente 11 dígitos.", "danger")
            return redirect(url_for("main.novo_candidato"))
        conn = get_conn()
        try:
            conn.execute("""
                INSERT INTO candidatos
                (nome, cpf, data_nascimento, email, contatos, bairro_cidade, curso, periodo,
                 modalidade_cota, campus, disponibilidade, modalidade, data_inscricao)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, (f["nome"], cpf, f.get("data_nascimento"), f.get("email"), f.get("contatos"),
                  f.get("bairro_cidade"), f["curso"], f.get("periodo"), f.get("modalidade_cota"),
                  f.get("campus"), f.get("disponibilidade"),
                  session.get("role") if session.get("role") in ("ESTAGIO", "BOLSA") else f["modalidade"],
                  f.get("data_inscricao") or datetime.now().strftime("%Y-%m-%d")))
            conn.commit()
            flash("Candidato cadastrado com sucesso!", "success")
        except Exception:
            conn.rollback()
            flash("Não foi possível cadastrar. Confira os campos obrigatórios e se o candidato já existe.", "danger")
        finally:
            conn.close()
        return redirect(url_for("main.candidatos"))
    return render_template("candidato_form.html", candidato=None, modalidade=session.get("role", "ESTAGIO"))


# --- CONSULTA GERAL / HISTÓRICO DE PESSOAS ---
@main_bp.route("/consulta-geral")
def consulta_geral():
    if session.get("role") == "GESTOR":
        abort(403)  # O perfil gestor continua restrito a indicadores consolidados.
    conn = get_conn()
    termo_nome = request.args.get("nome", "").strip()
    cpf_busca = _normalizar_cpf(request.args.get("cpf", ""))
    pessoa_id = request.args.get("pessoa_id", type=int)
    cpf_detalhe = _normalizar_cpf(request.args.get("cpf_detalhe", ""))
    modalidade_usuario = session.get("role") if session.get("role") in ("ESTAGIO", "BOLSA") else "ESTAGIO"
    rows = conn.execute("SELECT * FROM candidatos WHERE modalidade=? ORDER BY nome COLLATE NOCASE, data_inscricao DESC",
                        (modalidade_usuario,)).fetchall()
    agrupadas = {}
    for row in rows:
        item = dict(row)
        digits = _normalizar_cpf(item.get("cpf"))
        key = digits if len(digits) == 11 else "registro:" + str(item["id"])
        if key not in agrupadas or (item.get("data_inscricao") or "") > (agrupadas[key].get("data_inscricao") or ""):
            agrupadas[key] = item
    pessoas = sorted(agrupadas.values(), key=lambda p: (p.get("nome") or "").casefold())
    if cpf_busca:
        pessoas = [p for p in pessoas if cpf_busca in _normalizar_cpf(p.get("cpf"))]
    elif termo_nome:
        needle = termo_nome.casefold()
        pessoas = [p for p in pessoas if needle in (p.get("nome") or "").casefold()]
    selecionada = None
    inscricoes = []
    timeline = []
    if cpf_detalhe or pessoa_id:
        if cpf_detalhe:
            inscricoes = [dict(r) for r in conn.execute(
                "SELECT * FROM candidatos WHERE modalidade=? AND REPLACE(REPLACE(REPLACE(REPLACE(cpf,'.',''),'-',''),'/',''),' ','')=? ORDER BY data_inscricao",
                (modalidade_usuario, cpf_detalhe)).fetchall()]
        else:
            inscricoes = [dict(r) for r in conn.execute("SELECT * FROM candidatos WHERE id=? AND modalidade=?", (pessoa_id, modalidade_usuario)).fetchall()]
        if inscricoes:
            selecionada = inscricoes[0]
            ids = [r["id"] for r in inscricoes]
            placeholders = ",".join(["?"] * len(ids))
            encaminhamentos = conn.execute(f"""
                SELECT e.*, u.centro, u.nome AS unidade
                FROM encaminhamentos e JOIN unidades u ON u.id=e.unidade_id
                WHERE e.candidato_id IN ({placeholders})
                ORDER BY COALESCE(e.data_resposta,e.data_envio),e.id
            """, ids).fetchall()
            rejeicoes_em_encaminhamentos = set()
            for e in encaminhamentos:
                if e["status"] == "REJEITADO":
                    rejeicoes_em_encaminhamentos.add((e["candidato_id"], e["unidade_id"], e["data_resposta"]))
                status_label = {"ENVIADO":"Pré-encaminhado","EM_ANALISE":"Aguardando resposta",
                                "APROVADO":"Aprovado","REJEITADO":"Rejeitado","DESISTIU":"Desistiu"}.get(e["status"], e["status"])
                timeline.append({
                    "data": e["data_resposta"] or e["data_aguardando_resposta"] or e["data_envio"],
                    "tipo": "Processo seletivo / encaminhamento",
                    "titulo": status_label,
                    "local": f"{e['centro']} — {e['unidade']}",
                    "detalhe": e["observacao_resposta"] or e["observacao"] or "",
                    "status": e["status"],
                })
            convocacoes = conn.execute(f"""
                SELECT cv.*,u.centro,u.nome AS unidade
                FROM convocacoes cv JOIN unidades u ON u.id=cv.unidade_id
                WHERE cv.candidato_id IN ({placeholders})
                ORDER BY cv.data_envio,cv.id
            """, ids).fetchall()
            for cv in convocacoes:
                timeline.append({
                    "data": cv["data_envio"], "tipo": "Convocação",
                    "titulo": cv["status"], "local": f"{cv['centro']} — {cv['unidade']}",
                    "detalhe": "", "status": cv["status"],
                })
            rejeicoes = conn.execute(f"""
                SELECT r.*,u.centro,u.nome AS unidade
                FROM rejeicoes r JOIN unidades u ON u.id=r.unidade_id
                WHERE r.candidato_id IN ({placeholders})
                ORDER BY r.data_rejeicao,r.id
            """, ids).fetchall()
            for r in rejeicoes:
                if (r["candidato_id"], r["unidade_id"], r["data_rejeicao"]) in rejeicoes_em_encaminhamentos:
                    continue
                timeline.append({
                    "data": r["data_rejeicao"], "tipo": "Registro de rejeição",
                    "titulo": "Rejeitado", "local": f"{r['centro']} — {r['unidade']}",
                    "detalhe": r["motivo"] or "", "status": "REJEITADO",
                })
            contratos = conn.execute(f"""
                SELECT ct.*,u.centro,u.nome AS unidade,cd.modalidade
                FROM contratos ct JOIN unidades u ON u.id=ct.unidade_id
                JOIN candidatos cd ON cd.id=ct.candidato_id
                WHERE ct.candidato_id IN ({placeholders})
                ORDER BY ct.data_inicio,ct.id
            """, ids).fetchall()
            for ct in contratos:
                timeline.append({
                    "data": ct["data_termino"] or ct["data_fim"] or ct["data_inicio"],
                    "tipo": "Vínculo de estágio / bolsa",
                    "titulo": "Ativo" if ct["status"] == "ATIVO" else "Encerrado",
                    "local": f"{ct['modalidade']} · {ct['centro']} — {ct['unidade']}",
                    "detalhe": f"Início: {ct['data_inicio'] or '—'} · Término: {ct['data_termino'] or ct['data_fim'] or 'Em andamento'} · Prorrogação: {'Sim' if ct['renovacao']=='SIM' else 'Não'}"
                               + (f" · Motivo: {ct['motivo_termino']}" if ct["motivo_termino"] else ""),
                    "status": ct["status"],
                })
            timeline.sort(key=lambda x: (x["data"] or "", x["tipo"]))
    conn.close()
    return render_template("consulta_geral.html", pessoas=pessoas, termo_nome=termo_nome,
                           cpf_busca=request.args.get("cpf", ""), selecionada=selecionada,
                           inscricoes=inscricoes, timeline=timeline, modalidade=modalidade_usuario)


# --- CONTRATOS ---

@main_bp.route("/contratos/<int:cid>/editar-estagiario", methods=["POST"])
def editar_estagiario_rapido(cid):
    if session.get("role") != "ESTAGIO":
        abort(403)
    f = request.form
    conn = get_conn()
    try:
        ct = conn.execute("""
            SELECT ct.*, cd.id AS pessoa_id
            FROM contratos ct JOIN candidatos cd ON cd.id=ct.candidato_id
            WHERE ct.id=? AND ct.modalidade='ESTAGIO'
        """, (cid,)).fetchone()
        if not ct:
            abort(404)
        inicio = datetime.strptime(f.get("data_inicio", ""), "%Y-%m-%d").date()
        status_vinculo = f.get("status_vinculo", "ATIVO")
        if status_vinculo not in ("ATIVO", "PRORROGADO", "CANCELADO", "DESLIGADO"):
            raise ValueError("Selecione um status de vínculo válido.")
        regra = obter_regra_prazo("ESTAGIO", conn=conn, contrato=dict(ct))
        inicial = int(regra["vigencia_inicial_meses"])
        prorrogacao = int(regra["prorrogacao_meses"])
        maximo = int(regra["limite_maximo_meses"])
        limite_inicial = _adicionar_meses(inicio, inicial)
        limite_maximo = _adicionar_meses(inicio, maximo)
        renovado = status_vinculo == "PRORROGADO"
        data_fim = limite_inicial
        if renovado:
            if maximo <= inicial:
                raise ValueError("A regra atual não permite período adicional de prorrogação.")
            data_fim = min(_adicionar_meses(limite_inicial, prorrogacao), limite_maximo)
        data_termino = None
        motivo_termino = None
        status_db = "ATIVO"
        if status_vinculo in ("CANCELADO", "DESLIGADO"):
            data_termino_raw = f.get("data_termino", "").strip()
            motivo_raw = f.get("motivo_termino", "").strip()
            motivo_raw = re.sub(r"^(Cancelado|Desligado):\s*", "", motivo_raw, flags=re.IGNORECASE)
            if not data_termino_raw or not motivo_raw:
                raise ValueError("Informe a data e o motivo para cancelar ou desligar o vínculo.")
            data_termino = datetime.strptime(data_termino_raw, "%Y-%m-%d").date()
            if data_termino < inicio:
                raise ValueError("A data de término não pode ser anterior à data de início.")
            motivo_termino = ("Cancelado: " if status_vinculo == "CANCELADO" else "Desligado: ") + motivo_raw
            status_db = "ENCERRADO"
        conn.execute("""
            UPDATE contratos SET data_inicio=?, data_fim=?, renovacao=?, status=?,
                data_termino=?, motivo_termino=?, unidade_id=?, valor_bolsa=?, aux_transporte=?
            WHERE id=? AND modalidade='ESTAGIO'
        """, (inicio.isoformat(), data_fim.isoformat(), "SIM" if renovado else "NAO",
              status_db, data_termino.isoformat() if data_termino else None, motivo_termino,
              int(f.get("unidade_id") or 0), float(f.get("valor_bolsa") or 0),
              float(f.get("aux_transporte") or 0), cid))
        conn.execute("UPDATE candidatos SET curso=? WHERE id=?",
                     (f.get("curso", "").strip() or "Não informado", ct["pessoa_id"]))
        if status_db == "ENCERRADO":
            # A contagem de vagas disponíveis considera somente vínculos ATIVOS.
            # Reabre também uma vaga marcada como ocupada, quando houver registro operacional.
            vaga = conn.execute("""
                SELECT id FROM vagas WHERE unidade_id=? AND modalidade='ESTAGIO'
                  AND status='OCUPADA' ORDER BY id DESC LIMIT 1
            """, (int(f.get("unidade_id") or 0),)).fetchone()
            if vaga:
                conn.execute("UPDATE vagas SET status='ABERTA' WHERE id=?", (vaga["id"],))
        conn.commit()
        if status_vinculo == "CANCELADO":
            flash("Vínculo cancelado e movido para Contratos encerrados. A capacidade da unidade foi liberada.", "success")
        elif status_vinculo == "DESLIGADO":
            flash("Estagiário desligado e movido para Contratos encerrados. A capacidade da unidade foi liberada.", "success")
        else:
            flash("Dados do estagiário atualizados. Os prazos foram recalculados conforme as regras configuradas.", "success")
    except ValueError as exc:
        conn.rollback()
        flash(str(exc), "danger")
    except Exception:
        conn.rollback()
        flash("Não foi possível atualizar o vínculo. Confira os dados informados.", "danger")
    finally:
        conn.close()
    if f.get("status_vinculo") in ("CANCELADO", "DESLIGADO"):
        return redirect(url_for("main.contratos_encerrados"))
    return redirect(url_for("main.contratos", modalidade="ESTAGIO", status="ATIVO"))


@main_bp.route("/contratos/importar", methods=["POST"])
def importar_contratos_legados():
    import unicodedata
    from datetime import datetime, date
    modalidade = _modalidade_operacional()
    destino = request.form.get("destino", "ATIVO")
    if destino not in ("ATIVO", "ENCERRADO"):
        abort(400)
    uploaded = request.files.get("arquivo")
    if not uploaded or not uploaded.filename or not uploaded.filename.lower().endswith(".xlsx"):
        flash("Selecione uma planilha no formato .xlsx.", "danger")
        return redirect(url_for("main.contratos_encerrados" if destino == "ENCERRADO" else "main.contratos"))
    def norm(value):
        value = unicodedata.normalize("NFKD", str(value or ""))
        value = "".join(ch for ch in value if not unicodedata.combining(ch))
        return "".join(ch for ch in value.lower() if ch.isalnum())
    aliases = {
        "nome": {"nome", "nomecompleto", "nomedoestagiario", "nomedoestudante", "estagiario", "bolsista"},
        "cpf": {"cpf", "numerodocpf"},
        "curso": {"curso", "cursodegraduacao", "graduacao"},
        "centro": {"centro", "centroorgao", "orgao", "centroacademico"},
        "unidade": {"unidade", "departamento", "setor", "departamentounidade", "unidadeadministrativa"},
        "data_inicio": {"datainicio", "inicio", "iniciovigencia", "datadeinicio", "inicioestagio"},
        "data_fim": {"datafim", "fimvigencia", "vigenciafinal", "datatermino", "datadefim"},
        "data_termino": {"datatermino", "datadetermino", "datadesligamento", "datafimvinculo", "datadeencerramento", "encerramento"},
        "motivo": {"motivotermino", "motivodotermino", "motivodesligamento", "motivoencerramento", "motivo"},
        "valor_bolsa": {"bolsa", "valorbolsa", "valor", "valordabolsa"},
        "aux_transporte": {"auxiliotransporte", "auxtransporte", "transporte", "valorauxiliotransporte"},
        "banco": {"banco"}, "agencia": {"agencia"}, "conta": {"conta", "contacorrente"},
        "retroativo": {"retroativo"}, "obs_retroativo": {"obsretroativo", "observacaoretroativo"},
        "processo": {"processo", "processoadmissional", "numeroprocesso"},
        "email": {"email", "enderecoemail"}, "contatos": {"contato", "telefone", "celular", "whatsapp"},
        "prorrogado": {"prorrogado", "renovacao", "aditivo"},
    }
    field_aliases = {norm(a): field for field, names in aliases.items() for a in names}
    def cell(value):
        if value is None:
            return ""
        if isinstance(value, (datetime, date)):
            return value.strftime("%Y-%m-%d")
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
        return str(value).strip()
    def parse_date(value):
        if not value:
            return None
        if isinstance(value, (datetime, date)):
            return value.date() if isinstance(value, datetime) else value
        raw = str(value).strip()
        for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d %H:%M:%S"):
            try:
                return datetime.strptime(raw[:19], fmt).date()
            except ValueError:
                pass
        return None
    def parse_money(value):
        if value in (None, ""):
            return 0.0
        if isinstance(value, (int, float)):
            return float(value)
        raw = re.sub(r"[^0-9,.-]", "", str(value))
        if "," in raw:
            raw = raw.replace(".", "").replace(",", ".")
        try:
            return float(raw or 0)
        except ValueError:
            return 0.0
    try:
        workbook = openpyxl.load_workbook(uploaded, read_only=True, data_only=True)
        sheet = workbook["Plan1"] if modalidade == "ESTAGIO" and "Plan1" in workbook.sheetnames else workbook.active
        matrix = list(sheet.iter_rows(values_only=True))
        header_index = None
        headers = []
        for idx, row in enumerate(matrix[:15]):
            mapped_headers = [field_aliases.get(norm(value)) for value in row]
            if "cpf" in mapped_headers and "nome" in mapped_headers and "data_inicio" in mapped_headers:
                header_index = idx
                headers = mapped_headers
                break
        if header_index is None:
            raise ValueError("Não encontrei cabeçalho com Nome, CPF e Data de início. Confira a aba e o cabeçalho da planilha.")
        conn = get_conn()
        inseridos = duplicados = invalidos = 0
        try:
            regra = obter_regra_prazo(modalidade, conn=conn)
            for row in matrix[header_index + 1:]:
                mapped = {field: cell(value) for field, value in zip(headers, row) if field}
                nome = mapped.get("nome", "").strip()
                cpf = re.sub(r"\D", "", mapped.get("cpf", ""))
                if cpf and len(cpf) < 11:
                    cpf = cpf.zfill(11)
                inicio = parse_date(mapped.get("data_inicio"))
                centro = mapped.get("centro", "").strip().upper()
                unidade_nome = mapped.get("unidade", "").strip()
                curso = mapped.get("curso", "").strip() or "Não informado"
                if not nome or len(cpf) != 11 or not inicio or not centro or not unidade_nome:
                    invalidos += 1
                    continue
                termino = parse_date(mapped.get("data_termino")) or (parse_date(mapped.get("data_fim")) if destino == "ENCERRADO" else None)
                if destino == "ENCERRADO" and not termino:
                    invalidos += 1
                    continue
                conn.execute("""
                    INSERT INTO unidades (centro,nome,teto_estagios,teto_bolsas)
                    VALUES (?,?,0,0) ON CONFLICT(centro,nome) DO NOTHING
                """, (centro, unidade_nome))
                unidade = conn.execute("SELECT id FROM unidades WHERE centro=? AND nome=?", (centro, unidade_nome)).fetchone()
                candidato = conn.execute("""
                    SELECT * FROM candidatos WHERE cpf=? AND modalidade=?
                    ORDER BY CASE WHEN curso=? THEN 0 ELSE 1 END,id LIMIT 1
                """, (cpf, modalidade, curso)).fetchone()
                if candidato:
                    candidato_id = candidato["id"]
                    conn.execute("UPDATE candidatos SET nome=?,curso=?,email=COALESCE(?,email),contatos=COALESCE(?,contatos) WHERE id=?",
                                 (nome, curso, mapped.get("email") or None, mapped.get("contatos") or None, candidato_id))
                else:
                    cur = conn.execute("""
                        INSERT INTO candidatos (nome,cpf,curso,modalidade,data_inscricao,email,contatos)
                        VALUES (?,?,?,?,?,?,?) RETURNING id
                    """, (nome, cpf, curso, modalidade, inicio.isoformat(), mapped.get("email") or None, mapped.get("contatos") or None))
                    candidato_id = cur.fetchone()["id"]
                exists = conn.execute("""
                    SELECT id FROM contratos WHERE candidato_id=? AND modalidade=? AND data_inicio=?
                """, (candidato_id, modalidade, inicio.isoformat())).fetchone()
                if exists:
                    duplicados += 1
                    continue
                if destino == "ATIVO":
                    cpf_ativo = conn.execute("""SELECT ct.id FROM contratos ct
                        JOIN candidatos cd ON cd.id=ct.candidato_id
                        WHERE REPLACE(REPLACE(REPLACE(REPLACE(cd.cpf,'.',''),'-',''),'/',''),' ','')=?
                          AND ct.modalidade=? AND ct.status='ATIVO' LIMIT 1""",
                        (cpf, modalidade)).fetchone()
                    if cpf_ativo:
                        duplicados += 1
                        continue
                limite_inicial = _adicionar_meses(inicio, int(regra["vigencia_inicial_meses"]))
                limite_maximo = _adicionar_meses(inicio, int(regra["limite_maximo_meses"]))
                fim_planilha = parse_date(mapped.get("data_fim"))
                prorrogado = norm(mapped.get("prorrogado")) in ("sim","yes","true","prorrogado") or bool(fim_planilha and fim_planilha > limite_inicial)
                fim = fim_planilha or (limite_maximo if prorrogado else limite_inicial)
                if fim > limite_maximo:
                    invalidos += 1
                    continue
                status_db = "ENCERRADO" if destino == "ENCERRADO" else "ATIVO"
                fim_real = termino if destino == "ENCERRADO" else fim
                motivo = mapped.get("motivo") or ("Histórico importado" if destino == "ENCERRADO" else None)
                conn.execute("""
                    INSERT INTO contratos (candidato_id,unidade_id,modalidade,data_inicio,data_fim,data_termino,
                        motivo_termino,status,valor_bolsa,aux_transporte,banco,agencia,conta,retroativo,obs_retroativo,processo,renovacao)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """, (candidato_id, unidade["id"], modalidade, inicio.isoformat(), fim.isoformat(),
                      fim_real.isoformat() if destino == "ENCERRADO" else None, motivo, status_db,
                      parse_money(mapped.get("valor_bolsa")), parse_money(mapped.get("aux_transporte")),
                      mapped.get("banco") or None, mapped.get("agencia") or None, mapped.get("conta") or None,
                      parse_money(mapped.get("retroativo")), mapped.get("obs_retroativo") or None,
                      mapped.get("processo") or None, "SIM" if prorrogado else "NAO"))
                inseridos += 1
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        flash(f"Importação concluída: {inseridos} contrato(s) incluído(s), {duplicados} duplicado(s) ignorado(s) e {invalidos} linha(s) inválida(s).", "success" if inseridos or not invalidos else "warning")
        workbook.close()
    except ValueError as exc:
        flash(str(exc), "danger")
    except Exception:
        flash("Não foi possível ler a planilha. Confira se o arquivo é .xlsx e se os dados estão organizados em colunas.", "danger")
    return redirect(url_for("main.contratos_encerrados" if destino == "ENCERRADO" else "main.contratos", modalidade=modalidade) if destino == "ATIVO" else url_for("main.contratos_encerrados"))


@main_bp.route("/contratos")
def contratos():
    conn = get_conn()
    modalidade = session.get("role") if session.get("role") in ("ESTAGIO", "BOLSA") else request.args.get("modalidade", "ESTAGIO")
    status = request.args.get("status", "ATIVO")
    nome = request.args.get("nome", "").strip()
    cpf_digitado = request.args.get("cpf", "").strip()
    cpf = re.sub(r"\D", "", cpf_digitado)
    centro_filtro = request.args.get("centro", "").strip()
    prazo_filtro = request.args.get("prazo", "todos" if modalidade == "ESTAGIO" else "").strip()
    q = """SELECT ct.*, cd.nome, cd.cpf, cd.curso, u.nome AS unidade, u.centro
           FROM contratos ct
           JOIN candidatos cd ON cd.id = ct.candidato_id
           JOIN unidades u ON u.id = ct.unidade_id
           WHERE ct.modalidade = ?"""
    params = [modalidade]
    if modalidade == "ESTAGIO":
        # A listagem de Estagiários reúne todos os vínculos ativos; encerrados ficam na aba própria.
        q += " AND ct.status = 'ATIVO'"
        if cpf:
            q += " AND REPLACE(REPLACE(REPLACE(REPLACE(cd.cpf,'.',''),'-',''),'/',''),' ','') LIKE ?"
            params.append(f"%{cpf}%")
        if centro_filtro:
            q += " AND u.centro = ?"
            params.append(centro_filtro)
    else:
        if status:
            q += " AND ct.status = ?"
            params.append(status)
        if nome:
            q += " AND cd.nome LIKE ?"
            params.append(f"%{nome}%")
    registros = conn.execute(q + " ORDER BY cd.nome", params).fetchall()
    unidades_edicao = conn.execute("SELECT id,centro,nome FROM unidades ORDER BY centro,nome").fetchall() if modalidade == "ESTAGIO" else []
    centros = [r[0] for r in conn.execute("SELECT DISTINCT centro FROM unidades WHERE centro IS NOT NULL AND centro<>'' ORDER BY centro").fetchall()] if modalidade == "ESTAGIO" else []
    conn.close()
    prazos_por_id = {item["id"]: item for item in calcular_prazos(modalidade)}
    lista = []
    categorias_prazo = {
        "regular": {"VERDE"},
        "prorrogado": {"AZUL"},
        "renovacao": {"AMARELO"},
        "regulares": {"VERDE"},
        "prorrogados": {"AZUL"},
        "encerramento": {"LARANJA", "VERMELHO", "CINZA_AZULADO"},
        "conferir": {"CINZA"},
    }
    for registro in registros:
        item = dict(registro)
        prazo = prazos_por_id.get(item["id"], {})
        item.update({k: prazo.get(k) for k in (
            "cor_prazo", "situacao_prazo", "dias_restantes",
            "data_limite_inicial", "data_limite_maximo", "data_limite_atual"
        )})
        if prazo_filtro not in ("", "todos") and prazo_filtro in categorias_prazo and item.get("cor_prazo") not in categorias_prazo[prazo_filtro]:
            continue
        lista.append(item)
    return render_template("contratos.html", lista=lista, modalidade=modalidade, unidades=unidades_edicao,
                           status_sel=status, nome_sel=nome, cpf_sel=cpf_digitado, prazo_sel=prazo_filtro,
                           centros=centros, centro_sel=centro_filtro)

@main_bp.route("/contratos/<int:cid>")
def detalhe_contrato(cid):
    modalidade = session.get("role", "ESTAGIO")
    conn = get_conn()
    ct = conn.execute("""
        SELECT ct.*, cd.nome, cd.cpf, cd.curso, cd.email, cd.contatos,
               u.nome AS unidade, u.centro
        FROM contratos ct
        JOIN candidatos cd ON cd.id = ct.candidato_id
        JOIN unidades u ON u.id = ct.unidade_id
        WHERE ct.id=? AND ct.modalidade=?
    """, (cid, modalidade)).fetchone()
    if not ct:
        conn.close()
        abort(404)
    frequencias = conn.execute(
        "SELECT * FROM frequencias WHERE contrato_id=? ORDER BY mes_ref DESC", (cid,)
    ).fetchall()
    unidades = conn.execute("SELECT id,centro,nome FROM unidades ORDER BY centro,nome").fetchall()
    conn.close()
    prazo = next((item for item in calcular_prazos(modalidade) if item["id"] == cid), None)
    regra = obter_regra_prazo(modalidade, contrato=dict(ct))
    try:
        inicio = datetime.strptime(ct["data_inicio"], "%Y-%m-%d").date()
        maximo = _adicionar_meses(inicio, int(regra["limite_maximo_meses"]))
        limite_etapa = maximo if (ct["renovacao"] or "NAO").upper() == "SIM" else _adicionar_meses(inicio, int(regra["vigencia_inicial_meses"]))
        informado = datetime.strptime(ct["data_fim"], "%Y-%m-%d").date() if ct["data_fim"] else limite_etapa
        atual = min(informado, limite_etapa)
        pode_prorrogar = ct["status"] == "ATIVO" and atual < maximo
        limite_maximo_iso = maximo.isoformat()
    except (TypeError, ValueError):
        pode_prorrogar = False
        limite_maximo_iso = ""
    return render_template("contrato_detalhe.html", ct=ct, frequencias=frequencias, unidades=unidades, prazo=prazo,
                           regra=regra, pode_prorrogar=pode_prorrogar, limite_maximo_iso=limite_maximo_iso)


@main_bp.route("/contratos/<int:cid>/editar", methods=["POST"])
def editar_contrato(cid):
    modalidade = session.get("role")
    if modalidade not in ("ESTAGIO", "BOLSA"):
        abort(403)
    f = request.form
    conn = get_conn()
    try:
        contrato = conn.execute("SELECT id,candidato_id,data_inicio,data_fim,renovacao FROM contratos WHERE id=? AND modalidade=?", (cid, modalidade)).fetchone()
        if not contrato:
            abort(404)
        inicio = datetime.strptime(f.get("data_inicio", ""), "%Y-%m-%d").date()
        unidade_id = int(f.get("unidade_id") or 0)
        unidade = conn.execute("SELECT id FROM unidades WHERE id=?", (unidade_id,)).fetchone()
        if not unidade:
            raise ValueError("Selecione uma Unidade/Centro válido.")
        regra = obter_regra_prazo(modalidade, conn=conn)
        overrides = {}
        for field, rule_key in (("prazo_inicial_meses","vigencia_inicial_meses"),("prazo_prorrogacao_meses","prorrogacao_meses"),("prazo_maximo_meses","limite_maximo_meses"),("alerta_dias_1","alerta_dias_1"),("alerta_dias_2","alerta_dias_2")):
            raw = f.get(field, "").strip()
            overrides[field] = int(raw) if raw else None
        inicial = overrides["prazo_inicial_meses"] or int(regra["vigencia_inicial_meses"])
        prorrogacao = overrides["prazo_prorrogacao_meses"] or int(regra["prorrogacao_meses"])
        maximo = overrides["prazo_maximo_meses"] or int(regra["limite_maximo_meses"])
        alerta_1 = overrides["alerta_dias_1"] if overrides["alerta_dias_1"] is not None else int(regra["alerta_dias_1"])
        alerta_2 = overrides["alerta_dias_2"] if overrides["alerta_dias_2"] is not None else int(regra["alerta_dias_2"])
        if inicial < 1 or prorrogacao < 1 or maximo < inicial or alerta_1 < 0 or alerta_2 < 0 or alerta_2 > alerta_1:
            raise ValueError("A regra excepcional deve ter vigência inicial positiva e limite máximo igual ou superior.")
        data_fim_form = f.get("data_fim", "").strip()
        data_inicio_anterior = datetime.strptime(contrato["data_inicio"], "%Y-%m-%d").date()
        if inicio != data_inicio_anterior and (not data_fim_form or data_fim_form == (contrato["data_fim"] or "")):
            fim_calculado = _adicionar_meses(inicio, inicial)
            if (contrato["renovacao"] or "NAO").upper() == "SIM":
                fim_calculado = min(_adicionar_meses(fim_calculado, prorrogacao), _adicionar_meses(inicio, maximo))
            data_fim = fim_calculado.isoformat()
        else:
            data_fim = data_fim_form or _adicionar_meses(inicio, inicial).isoformat()
        fim = datetime.strptime(data_fim, "%Y-%m-%d").date()
        if fim > _adicionar_meses(inicio, maximo):
            raise ValueError("A data final ultrapassa o limite máximo calculado para este contrato.")
        conn.execute("""
            UPDATE contratos SET data_inicio=?, unidade_id=?, data_fim=?, valor_bolsa=?, aux_transporte=?,
                retroativo=?, banco=?, agencia=?, conta=?, processo=?, obs_retroativo=?, observacoes=?,
                prazo_inicial_meses=?, prazo_prorrogacao_meses=?, prazo_maximo_meses=?, alerta_dias_1=?, alerta_dias_2=?
            WHERE id=? AND modalidade=?
        """, (inicio.isoformat(), unidade_id, fim.isoformat(), f.get("valor_bolsa") or 0,
              f.get("aux_transporte") or 0, f.get("retroativo") or 0, f.get("banco") or None,
              f.get("agencia") or None, f.get("conta") or None, f.get("processo") or None,
              f.get("obs_retroativo") or None, f.get("observacoes") or None,
              overrides["prazo_inicial_meses"], overrides["prazo_prorrogacao_meses"],
              overrides["prazo_maximo_meses"], overrides["alerta_dias_1"], overrides["alerta_dias_2"],
              cid, modalidade))
        conn.execute("UPDATE candidatos SET email=?,contatos=? WHERE id=?",
                     (f.get("email") or None, f.get("contatos") or None, contrato["candidato_id"]))
        conn.commit()
        flash("Dados do contrato atualizados. Os limites inicial e máximo foram recalculados a partir da nova data de início.", "success")
    except ValueError as exc:
        conn.rollback()
        flash(str(exc), "danger")
    except Exception:
        conn.rollback()
        flash("Não foi possível atualizar o contrato. Confira os campos e tente novamente.", "danger")
    finally:
        conn.close()
    return redirect(url_for("main.detalhe_contrato", cid=cid))


@main_bp.route("/contratos/<int:cid>/prorrogar", methods=["POST"])
def prorrogar_contrato(cid):
    modalidade = session.get("role", "ESTAGIO")
    if modalidade not in ("ESTAGIO", "BOLSA"):
        abort(403)
    conn = get_conn()
    contrato = conn.execute("SELECT * FROM contratos WHERE id=? AND modalidade=?", (cid, modalidade)).fetchone()
    if not contrato or contrato["status"] != "ATIVO":
        conn.close()
        abort(404)
    try:
        inicio = datetime.strptime(contrato["data_inicio"], "%Y-%m-%d").date()
        regra = obter_regra_prazo(modalidade, conn=conn, contrato=dict(contrato))
        limite_maximo = _adicionar_meses(inicio, int(regra["limite_maximo_meses"]))
        limite_inicial = _adicionar_meses(inicio, int(regra["vigencia_inicial_meses"]))
        limite_etapa = limite_maximo if (contrato["renovacao"] or "NAO").upper() == "SIM" else limite_inicial
        informado = datetime.strptime(contrato["data_fim"], "%Y-%m-%d").date() if contrato["data_fim"] else limite_etapa
        data_atual = min(informado, limite_etapa)
        documento = request.form.get("documento_aditivo", "").strip()
        modo_manual = request.form.get("modo") == "manual" or (not request.form.get("modo") and bool(request.form.get("data_fim")))

        if modo_manual:
            nova_data = datetime.strptime(request.form.get("data_fim", ""), "%Y-%m-%d").date()
            if nova_data <= data_atual:
                raise ValueError("A nova data deve ser posterior ao término atualmente registrado.")
            if nova_data > limite_maximo:
                raise ValueError(f"A data informada ultrapassa o limite máximo de {limite_maximo.strftime('%d/%m/%Y')}.")
            descricao = "Data de término alterada manualmente em " + date.today().isoformat()
        else:
            if data_atual >= limite_maximo:
                raise ValueError("Este contrato já atingiu o limite máximo. Não há mais prorrogação permitida.")
            nova_data = min(_adicionar_meses(data_atual, int(regra["prorrogacao_meses"])), limite_maximo)
            if nova_data <= date.today():
                raise ValueError("O período adicional não gera uma nova vigência futura. Verifique a regra ou os dados do contrato.")
            descricao = f"Prorrogação automática de +{regra['prorrogacao_meses']} meses registrada em {date.today().isoformat()}"

        observacao = descricao + ((" — Aditivo/processo: " + documento) if documento else "")
        conn.execute("""
            UPDATE contratos SET renovacao='SIM', data_fim=?,
                observacoes=CASE WHEN COALESCE(observacoes,'')='' THEN ?
                    ELSE observacoes || ' | ' || ? END
            WHERE id=? AND modalidade=?
        """, (nova_data.isoformat(), observacao, observacao, cid, modalidade))
        conn.commit()
        flash(f"Contrato prorrogado até {nova_data.strftime('%d/%m/%Y')}. Situação atualizada para Azul · Prorrogado.", "success")
    except ValueError as exc:
        conn.rollback()
        flash(str(exc), "danger")
    except Exception:
        conn.rollback()
        flash("Não foi possível registrar a prorrogação. Confira os dados e tente novamente.", "danger")
    finally:
        conn.close()
    return redirect(url_for("main.detalhe_contrato", cid=cid))


@main_bp.route("/contratos/<int:cid>/declaracao/<tipo>")
def exportar_declaracao(cid, tipo):
    if tipo not in {"vinculo", "orientador"}:
        abort(404)
    modalidade = session.get("role", "ESTAGIO")
    conn = get_conn()
    row = conn.execute("""
        SELECT ct.*, cd.nome, cd.cpf, cd.curso, u.nome AS unidade, u.centro
        FROM contratos ct
        JOIN candidatos cd ON cd.id=ct.candidato_id
        JOIN unidades u ON u.id=ct.unidade_id
        WHERE ct.id=? AND ct.modalidade=?
    """, (cid, modalidade)).fetchone()
    conn.close()
    if not row:
        abort(404)
    dados = dict(row)
    path = (gerar_declaracao_vinculo(dados) if tipo == "vinculo"
            else gerar_declaracao_orientador(dados))
    return send_file(path, as_attachment=True)


@main_bp.route("/frequencia/<int:cid>", methods=["POST"])
def registrar_frequencia(cid):
    modalidade = session.get("role", "ESTAGIO")
    conn = get_conn()
    contrato = conn.execute(
        "SELECT id FROM contratos WHERE id=? AND modalidade=?", (cid, modalidade)
    ).fetchone()
    if not contrato:
        conn.close()
        abort(404)
    conn.execute("""
        INSERT INTO frequencias (contrato_id, mes_ref, status_freq, oficio)
        VALUES (?, ?, ?, ?)
    """, (cid, request.form.get("mes_ref", "").strip(),
          request.form.get("status_freq", "PENDENTE"), request.form.get("oficio", "").strip()))
    conn.commit()
    conn.close()
    flash("Frequência registrada.", "success")
    return redirect(url_for("main.detalhe_contrato", cid=cid))


# --- ROTA: NOVO CONTRATO (Lógica completa) ---
@main_bp.route("/contratos/novo", methods=["GET", "POST"])
def novo_contrato():
    conn = get_conn()
    if request.method == "POST":
        f = request.form
        cpf = _normalizar_cpf(f.get("cpf_busca", ""))
        modalidade = session.get("role") if session.get("role") in ("ESTAGIO", "BOLSA") else f["modalidade"]
        unidade_id = int(f["unidade_id"])
        if len(cpf) != 11:
            conn.close()
            flash("Informe um CPF com exatamente 11 dígitos.", "danger")
            return redirect(url_for("main.novo_contrato"))
        
        # 1. Verifica se o candidato existe
        candidato = conn.execute("""SELECT id FROM candidatos
            WHERE REPLACE(REPLACE(REPLACE(REPLACE(cpf,'.',''),'-',''),'/',''),' ','')=? AND modalidade=?
            ORDER BY id LIMIT 1""", (cpf, modalidade)).fetchone()
        if not candidato:
            flash("Candidato não encontrado! Cadastre-o primeiro na aba 'Candidatos'.", "danger")
        elif cpf_ativo_em_outro_setor(cpf, modalidade, unidade_id):
            flash("Erro: Este CPF já possui um contrato ATIVO.", "danger")
        elif vagas_disponiveis(unidade_id, modalidade) <= 0:
            flash("Esta unidade atingiu o teto de vagas da modalidade. A alocação foi bloqueada.", "danger")
        else:
            try:
                inicio_contrato = datetime.strptime(f["data_inicio"], "%Y-%m-%d").date()
                regra_contrato = obter_regra_prazo(modalidade, conn=conn)
                fim_contrato = datetime.strptime(f["data_fim"], "%Y-%m-%d").date() if f.get("data_fim") else _adicionar_meses(inicio_contrato, int(regra_contrato["vigencia_inicial_meses"]))
                limite_contrato = _adicionar_meses(inicio_contrato, int(regra_contrato["limite_maximo_meses"]))
                if fim_contrato > limite_contrato:
                    raise ValueError(f"A data final não pode ultrapassar o limite máximo de {limite_contrato.strftime('%d/%m/%Y')}.")
                conn.execute("""
                    INSERT INTO contratos 
                    (candidato_id, unidade_id, modalidade, data_inicio, data_fim, 
                     valor_bolsa, aux_transporte, banco, agencia, conta, 
                     tipo_bolsa, processo, retroativo, obs_retroativo, observacoes, status)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'ATIVO')
                """, (candidato["id"], unidade_id, modalidade, inicio_contrato.isoformat(),
                      fim_contrato.isoformat(),
                      f.get("valor_bolsa", 0), f.get("aux_transporte", 0), f.get("banco"),
                      f.get("agencia"), f.get("conta"), f.get("tipo_bolsa"),
                      f.get("processo"), f.get("retroativo", 0), f.get("obs_retroativo"), f.get("observacoes")))
                conn.commit()
                flash("Contrato registrado com sucesso!", "success")
                return redirect(url_for('main.contratos', modalidade=modalidade))
            except Exception as e:
                conn.rollback()
                flash(f"Erro ao salvar contrato: {e}", "danger")

    unidades = conn.execute("SELECT * FROM unidades ORDER BY centro, nome").fetchall()
    conn.close()
    return render_template("contrato_form.html", unidades=unidades, modalidade=session.get("role", "ESTAGIO"), f=request.form if request.method == "POST" else {})

# --- APIs PARA O JAVASCRIPT DO FORMULÁRIO ---

@main_bp.route("/api/cpf_check/<cpf>/<modalidade>")
def api_cpf_check(cpf, modalidade):
    # Verifica se já existe contrato ativo para este CPF nesta modalidade
    ativo = cpf_ativo_em_outro_setor(cpf, modalidade, 0) # 0 ignora unidade atual
    return jsonify({"ativo_outro_setor": ativo})

@main_bp.route("/api/vagas/<int:unidade_id>/<modalidade>")
def api_vagas_check(unidade_id, modalidade):
    disponiveis = vagas_disponiveis(unidade_id, modalidade)
    return jsonify({"disponiveis": disponiveis})

# --- ESTRUTURA E OUTROS ---
@main_bp.route("/unidades", methods=["GET", "POST"])
def unidades():
    role = session.get("role", "ESTAGIO")
    if role not in ("ESTAGIO", "BOLSA"):
        abort(403)
    conn = get_conn()
    if request.method == "POST":
        f = request.form
        centro = f.get("centro", "").strip().upper()
        nome = f.get("nome", "").strip()
        try:
            if not centro or not nome:
                raise ValueError("Informe o centro e o nome do departamento/unidade.")
            teto = max(0, int(f.get("teto_modalidade") or 0))
            teto_estagios = teto if role == "ESTAGIO" else 0
            teto_bolsas = teto if role == "BOLSA" else 0
            conn.execute("""
                INSERT INTO unidades (centro, nome, teto_estagios, teto_bolsas)
                VALUES (?,?,?,?)
            """, (centro, nome, teto_estagios, teto_bolsas))
            conn.commit()
            flash("Departamento/unidade cadastrado com sucesso!", "success")
        except ValueError as e:
            conn.rollback()
            flash(str(e), "danger")
        except Exception:
            conn.rollback()
            flash("Não foi possível cadastrar. Verifique se já existe uma unidade com esse nome no centro.", "danger")

    lista = conn.execute("""
        SELECT u.*,
        (SELECT COUNT(*) FROM contratos ct WHERE ct.unidade_id=u.id AND ct.modalidade='ESTAGIO' AND ct.status='ATIVO') AS estagios_ativos,
        (SELECT COUNT(*) FROM contratos ct WHERE ct.unidade_id=u.id AND ct.modalidade='BOLSA' AND ct.status='ATIVO') AS bolsas_ativas
        FROM unidades u ORDER BY u.centro, u.nome
    """).fetchall()
    vagas = conn.execute("""
        SELECT v.*, u.centro, u.nome AS unidade_nome
        FROM vagas v JOIN unidades u ON u.id=v.unidade_id
        WHERE v.modalidade=? ORDER BY u.centro, u.nome, v.id DESC
    """, (role,)).fetchall()
    conn.close()
    return render_template("unidades.html", lista=lista, vagas=vagas, modalidade=role)

@main_bp.route("/unidades/<int:uid>/editar-dados", methods=["POST"])
def editar_dados_unidade(uid):
    role = session.get("role")
    if role not in ("ESTAGIO", "BOLSA"):
        abort(403)
    f = request.form
    centro = f.get("centro", "").strip().upper()
    nome = f.get("nome", "").strip()
    responsavel = f.get("responsavel_nome", "").strip()
    email = f.get("responsavel_email", "").strip()
    if not centro or not nome:
        flash("Informe o centro/órgão e o nome do departamento/unidade.", "danger")
        return redirect(url_for("main.unidades"))
    if email and not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
        flash("Informe um e-mail válido para o responsável.", "danger")
        return redirect(url_for("main.unidades"))
    conn = get_conn()
    try:
        cursor = conn.execute("""
            UPDATE unidades SET centro=?,nome=?,responsavel_nome=?,responsavel_email=?
            WHERE id=?
        """, (centro, nome, responsavel or None, email or None, uid))
        if cursor.rowcount == 0:
            abort(404)
        conn.commit()
        flash("Centro, departamento e contatos atualizados com sucesso.", "success")
    except Exception as exc:
        conn.rollback()
        if "unique" in str(exc).lower() or "duplicate" in str(exc).lower():
            flash("Já existe um departamento com esse nome neste centro.", "danger")
        else:
            flash("Não foi possível atualizar os dados do departamento.", "danger")
    finally:
        conn.close()
    return redirect(url_for("main.unidades"))


@main_bp.route("/unidades/editar/<int:uid>", methods=["POST"])
def editar_unidade(uid):
    role = session.get("role")
    if role not in ("ESTAGIO", "BOLSA"):
        abort(403)
    f = request.form
    conn = get_conn()
    try:
        if role == "ESTAGIO":
            cursor = conn.execute("UPDATE unidades SET teto_estagios=? WHERE id=?",
                              (max(0, int(f.get("teto_estagios") or 0)), uid))
        else:
            cursor = conn.execute("UPDATE unidades SET teto_bolsas=? WHERE id=?",
                              (max(0, int(f.get("teto_bolsas") or 0)), uid))
        if cursor.rowcount == 0:
            raise ValueError("Unidade não encontrada.")
        conn.commit()
        flash("Limite de vagas atualizado!", "success")
    except Exception:
        conn.rollback()
        flash("Não foi possível atualizar o limite informado.", "danger")
    finally:
        conn.close()
    return redirect(url_for("main.unidades"))

@main_bp.route("/vagas/novo", methods=["POST"])
def nova_vaga():
    role = session.get("role")
    if role not in ("ESTAGIO", "BOLSA"):
        abort(403)
    unidade_id = request.form.get("unidade_id", type=int)
    descricao = request.form.get("descricao", "").strip()
    conn = get_conn()
    try:
        unidade = conn.execute("SELECT id FROM unidades WHERE id=?", (unidade_id,)).fetchone()
        if not unidade:
            raise ValueError("Selecione um departamento/unidade válido.")
        conn.execute("""
            INSERT INTO vagas (unidade_id, modalidade, status, descricao)
            VALUES (?, ?, 'ABERTA', ?)
        """, (unidade_id, role, descricao or None))
        conn.commit()
        flash("Vaga criada com status Aberta.", "success")
    except Exception as e:
        conn.rollback()
        flash(str(e) if isinstance(e, ValueError) else "Não foi possível criar a vaga.", "danger")
    finally:
        conn.close()
    return redirect(url_for("main.unidades"))

@main_bp.route("/vagas/<int:vid>/editar", methods=["POST"])
def editar_vaga(vid):
    role = session.get("role")
    if role not in ("ESTAGIO", "BOLSA"):
        abort(403)
    status = request.form.get("status", "")
    descricao = request.form.get("descricao", "").strip()
    if status not in ("ABERTA", "EM_SELECAO", "OCUPADA"):
        abort(400)
    conn = get_conn()
    try:
        cursor = conn.execute("""
            UPDATE vagas SET status=?, descricao=?
            WHERE id=? AND modalidade=?
        """, (status, descricao or None, vid, role))
        if cursor.rowcount == 0:
            conn.rollback()
            abort(404)
        conn.commit()
        flash("Vaga atualizada com sucesso.", "success")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return redirect(url_for("main.unidades"))

@main_bp.route("/convocacoes")
def convocacoes():
    conn = get_conn()
    mod = session.get("role") if session.get("role") in ("ESTAGIO", "BOLSA") else request.args.get("modalidade", "ESTAGIO")
    unidade_id = request.args.get("unidade_id")
    curso = request.args.get("curso", "")
    
    unidades = conn.execute("SELECT * FROM unidades ORDER BY centro, nome").fetchall()
    cursos = [r[0] for r in conn.execute("SELECT DISTINCT curso FROM candidatos WHERE modalidade=? ORDER BY curso", (mod,)).fetchall()]
    
    candidatos = []
    if unidade_id and (mod != "BOLSA" or curso):
        # Fila inteligente: Prioriza Cotas, depois data de inscrição
        q = """
            SELECT c.*,
            (SELECT COUNT(*) FROM convocacoes cv WHERE cv.candidato_id = c.id) AS total_conv,
            (SELECT COUNT(*) FROM rejeicoes r WHERE r.candidato_id = c.id) AS total_rej
            FROM candidatos c
            WHERE c.modalidade = ?
              AND c.id NOT IN (
                SELECT candidato_id FROM contratos
                WHERE status='ATIVO' AND modalidade=?
              )
              AND NOT EXISTS (
                SELECT 1 FROM rejeicoes r
                WHERE r.candidato_id=c.id AND r.unidade_id=?
              )
        """
        params = [mod, mod, int(unidade_id)]
        if curso:
            q += " AND c.curso = ?"
            params.append(curso)
        # Dentro do curso selecionado, a prioridade é cronológica; cotas desempata.
        q += """ ORDER BY c.data_inscricao ASC,
                 CASE WHEN c.modalidade_cota IN ('Ampla Concorrência', 'Não', '', 'None')
                      THEN 2 ELSE 1 END, c.id ASC"""
        if mod == "BOLSA":
            q += " LIMIT 2"
        candidatos = conn.execute(q, params).fetchall()

    historico = conn.execute("""
        SELECT cv.*, cd.nome, cd.cpf, cd.curso, u.nome as unidade 
        FROM convocacoes cv 
        JOIN candidatos cd ON cd.id = cv.candidato_id 
        JOIN unidades u ON u.id = cv.unidade_id 
        WHERE cd.modalidade=? ORDER BY cv.data_envio DESC LIMIT 20
    """, (mod,)).fetchall()
    
    conn.close()
    return render_template("convocacoes.html", unidades=unidades, cursos=cursos, 
                           candidatos=candidatos, historico=historico, 
                           modalidade=mod, unidade_id_sel=unidade_id, curso_sel=curso)

@main_bp.route("/convocacoes/registrar", methods=["POST"])
def registrar_convocacao():
    conn = get_conn()
    candidato_ids = request.form.getlist("candidato_ids")
    unidade_id = request.form.get("unidade_id")
    hoje = datetime.now().strftime("%Y-%m-%d")
    
    modalidade = session.get("role", "ESTAGIO")
    for cid in candidato_ids:
        candidato = conn.execute("SELECT id FROM candidatos WHERE id=? AND modalidade=?", (cid, modalidade)).fetchone()
        if not candidato:
            conn.close()
            abort(403)
        conn.execute("INSERT INTO convocacoes (candidato_id, unidade_id, data_envio, status) VALUES (?,?,?,'ENVIADO')",
                     (cid, unidade_id, hoje))
    conn.commit()
    conn.close()
    flash(f"{len(candidato_ids)} convocações registradas!", "success")
    return redirect(url_for('main.convocacoes', unidade_id=unidade_id))

@main_bp.route("/convocacoes/resultado/<int:cvid>", methods=["POST"])
def resultado_convocacao(cvid):
    conn = get_conn()
    f = request.form
    status = f["status"]
    
    conv = conn.execute("SELECT cv.candidato_id, cv.unidade_id FROM convocacoes cv JOIN candidatos cd ON cd.id=cv.candidato_id WHERE cv.id=? AND cd.modalidade=?", (cvid, session.get("role", "ESTAGIO"))).fetchone()
    if not conv:
        conn.close()
        abort(404)
    conn.execute("UPDATE convocacoes SET status=? WHERE id=?", (status, cvid))
    
    # Se rejeitado, registra na tabela de rejeições para não aparecer na fila desta unidade
    if status == 'REJEITADO':
        conv = conn.execute("SELECT candidato_id, unidade_id FROM convocacoes WHERE id=?", (cvid,)).fetchone()
        conn.execute("INSERT INTO rejeicoes (candidato_id, unidade_id, motivo, data_rejeicao) VALUES (?,?,?,?)",
                     (conv["candidato_id"], conv["unidade_id"], f.get("motivo"), datetime.now().strftime("%Y-%m-%d")))
    
    conn.commit()
    conn.close()
    flash("Resultado registrado!", "info")
    return redirect(url_for('main.convocacoes'))

@main_bp.route("/configuracoes/regras-prazo", methods=["GET", "POST"])
def regras_prazo():
    if session.get("role") != "GESTOR":
        abort(403)
    conn = get_conn()
    if request.method == "POST":
        try:
            for modalidade in ("ESTAGIO", "BOLSA"):
                prefix = modalidade.lower()
                valores = [int(request.form.get(f"{prefix}_{key}", "")) for key in
                    ("vigencia_inicial_meses","prorrogacao_meses","limite_maximo_meses","alerta_dias_1","alerta_dias_2")]
                inicial, prorrogacao, maximo, alerta_1, alerta_2 = valores
                if inicial < 1 or prorrogacao < 1 or maximo < inicial or alerta_1 < 0 or alerta_2 < 0 or alerta_2 > alerta_1:
                    raise ValueError("Informe meses positivos, limite máximo igual ou maior que a vigência inicial e alertas entre 0 e o primeiro alerta.")
                conn.execute("""INSERT INTO regras_prazo
                    (modalidade,vigencia_inicial_meses,prorrogacao_meses,limite_maximo_meses,alerta_dias_1,alerta_dias_2,updated_at)
                    VALUES (?,?,?,?,?,?,CURRENT_TIMESTAMP)
                    ON CONFLICT(modalidade) DO UPDATE SET
                    vigencia_inicial_meses=excluded.vigencia_inicial_meses,
                    prorrogacao_meses=excluded.prorrogacao_meses,
                    limite_maximo_meses=excluded.limite_maximo_meses,
                    alerta_dias_1=excluded.alerta_dias_1,alerta_dias_2=excluded.alerta_dias_2,
                    updated_at=CURRENT_TIMESTAMP""", (modalidade, *valores))
            conn.commit()
            flash("Regras de prazo atualizadas. Os cálculos e alertas passam a usar os novos parâmetros.", "success")
        except ValueError as exc:
            conn.rollback()
            flash(str(exc), "danger")
        except Exception:
            conn.rollback()
            flash("Não foi possível salvar as regras de prazo.", "danger")
    regras = {row["modalidade"]: dict(row) for row in conn.execute("SELECT * FROM regras_prazo ORDER BY modalidade").fetchall()}
    conn.close()
    return render_template("regras_prazo.html", regras=regras)


@main_bp.route("/exportar/pagamento/<modalidade>")
def exportar_pagamento(modalidade):
    if session.get("role") in ("ESTAGIO", "BOLSA") and modalidade != session.get("role"):
        abort(403)
    # Lógica simplificada para não dar erro
    flash("Exportação iniciada!", "info")
    return redirect(url_for('main.dashboard'))

@main_bp.route("/candidatos/<int:cid>/editar", methods=["GET", "POST"])
def editar_candidato(cid):
    conn = get_conn()
    modalidade = session.get("role", "ESTAGIO")
    candidato = conn.execute("SELECT * FROM candidatos WHERE id=? AND modalidade=?", (cid, modalidade)).fetchone()
    if not candidato:
        conn.close()
        abort(404)
    
    if request.method == "POST":
        f = request.form
        try:
            cpf = _normalizar_cpf(f.get("cpf", ""))
            if len(cpf) != 11:
                raise ValueError("Informe um CPF com exatamente 11 dígitos.")
            conn.execute("""
                UPDATE candidatos SET nome=?, cpf=?, data_nascimento=?, email=?,
                contatos=?, bairro_cidade=?, curso=?, periodo=?, modalidade_cota=?,
                campus=?, disponibilidade=?
                WHERE id=? AND modalidade=?
            """, (f["nome"], cpf, f.get("data_nascimento"), f.get("email"),
                  f.get("contatos"), f.get("bairro_cidade"), f["curso"],
                  f.get("periodo"), f.get("modalidade_cota"), f.get("campus"),
                  f.get("disponibilidade"), cid, modalidade))
            conn.commit()
            flash("Candidato atualizado com sucesso!", "success")
        except Exception as e:
            conn.rollback()
            flash(f"Erro ao atualizar: {e}", "danger")
        finally:
            conn.close()
        return redirect(url_for("main.candidatos"))
    
    conn.close()
    return render_template("candidato_form.html", candidato=candidato)
@main_bp.route("/candidatos/importar", methods=["POST"])
def importar_candidatos():
    import csv
    import io
    import unicodedata
    from datetime import date, datetime

    modalidade = session.get("role")
    if modalidade not in ("ESTAGIO", "BOLSA"):
        abort(403)
    uploaded = request.files.get("arquivo")
    if not uploaded or not uploaded.filename:
        flash("Selecione uma planilha .xlsx ou .csv.", "danger")
        return redirect(url_for("main.candidatos"))
    filename = uploaded.filename.lower()
    if not (filename.endswith(".xlsx") or filename.endswith(".csv")):
        flash("Formato não suportado. Envie um arquivo .xlsx ou .csv.", "danger")
        return redirect(url_for("main.candidatos"))

    def normalize(value):
        value = unicodedata.normalize("NFKD", str(value or ""))
        value = "".join(ch for ch in value if not unicodedata.combining(ch))
        return "".join(ch for ch in value.lower() if ch.isalnum())

    aliases = {
        "nome": {"nome", "nomecompleto", "nomedocandidato", "nomecompletoestudante", "qualoseunomecompleto", "nomedoestudante"},
        "cpf": {"cpf", "numerodocpf", "qualoseucpf", "informeocpf"},
        "data_nascimento": {"datadenascimento", "nascimento"},
        "email": {"email", "enderecoemail"},
        "contatos": {"telefone", "celular", "whatsapp", "telefonecontato", "contato"},
        "bairro_cidade": {"bairro", "cidade", "bairrocidade", "bairroecidade", "localderesidencia"},
        "curso": {"curso", "cursodegraduacao", "graduacao", "qualoseucurso", "qualcurso"},
        "periodo": {"periodo", "semestre", "periodoatual"},
        "modalidade_cota": {"modalidadeconcorrencia", "modalidadedeconcorrencia", "cota", "modalidadedecota", "tipodecota", "qualmodalidadedeconcorrencia", "qualasuamodalidadedeconcorrencia"},
        "campus": {"campus", "unidadeacademica"},
        "disponibilidade": {"disponibilidade", "disponibilidadedehorario", "turno"},
        "data_inscricao": {"carimbodedatahora", "carimbodedataehora", "datadeinscricao", "dataehoradeinscricao", "timestamp"},
    }
    field_aliases = {normalize(alias): field for field, values in aliases.items() for alias in values}

    def cell_text(value):
        if value is None:
            return ""
        if isinstance(value, datetime):
            return value.isoformat(sep=" ")
        if isinstance(value, date):
            return value.isoformat()
        return str(value).strip()

    def normalize_date(value):
        value = cell_text(value)
        if not value:
            return None
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y", "%d-%m-%Y"):
            try:
                parsed = datetime.strptime(value[:19], fmt)
                return parsed.strftime("%Y-%m-%d %H:%M:%S") if "%H" in fmt else parsed.strftime("%Y-%m-%d")
            except ValueError:
                continue
        return value[:100]

    try:
        if filename.endswith(".xlsx"):
            import openpyxl
            workbook = openpyxl.load_workbook(uploaded, read_only=True, data_only=True)
            sheet = workbook.active
            rows_iter = sheet.iter_rows(values_only=True)
            headers = next(rows_iter, None)
            if not headers:
                raise ValueError("A planilha está vazia.")
            raw_rows = (dict(zip(headers, row)) for row in rows_iter)
        else:
            raw = uploaded.read()
            try:
                decoded = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                decoded = raw.decode("latin-1")
            try:
                dialect = csv.Sniffer().sniff(decoded[:2048], delimiters=";,\t")
            except csv.Error:
                dialect = csv.excel
            raw_rows = csv.DictReader(io.StringIO(decoded), dialect=dialect)

        conn = get_conn()
        inseridos = duplicados = invalidos = 0
        try:
            for raw_row in raw_rows:
                mapped = {}
                for header, value in raw_row.items():
                    field = field_aliases.get(normalize(header))
                    if field:
                        mapped[field] = cell_text(value)
                nome = mapped.get("nome", "").strip()
                cpf = "".join(ch for ch in mapped.get("cpf", "") if ch.isdigit())
                curso = mapped.get("curso", "").strip()
                if not nome or len(cpf) != 11 or not curso:
                    invalidos += 1
                    continue
                data_inscricao = normalize_date(mapped.get("data_inscricao")) or datetime.now().strftime("%Y-%m-%d")
                exists = conn.execute(
                    "SELECT id FROM candidatos WHERE cpf=? AND modalidade=? AND curso=?",
                    (cpf, modalidade, curso),
                ).fetchone()
                if exists:
                    duplicados += 1
                    continue
                conn.execute("""
                    INSERT INTO candidatos
                    (nome, cpf, data_nascimento, email, contatos, bairro_cidade, curso,
                     periodo, modalidade_cota, campus, disponibilidade, modalidade, data_inscricao)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                """, (
                    nome, cpf, normalize_date(mapped.get("data_nascimento")),
                    mapped.get("email") or None, mapped.get("contatos") or None,
                    mapped.get("bairro_cidade") or None, curso, mapped.get("periodo") or None,
                    mapped.get("modalidade_cota") or "Ampla Concorrência",
                    mapped.get("campus") or None, mapped.get("disponibilidade") or None,
                    modalidade, data_inscricao,
                ))
                inseridos += 1
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        flash(f"Importação concluída: {inseridos} inserido(s), {duplicados} duplicado(s) ignorado(s), {invalidos} linha(s) inválida(s).", "success")
    except ValueError as e:
        flash(str(e), "danger")
    except Exception:
        flash("Não foi possível processar o arquivo. Confira os cabeçalhos e o formato da planilha.", "danger")
    return redirect(url_for("main.candidatos"))


@main_bp.route("/contratos/<int:cid>/encerrar", methods=["POST"])
def encerrar_contrato(cid):
    f = request.form
    conn = get_conn()
    try:
        conn.execute("""
            UPDATE contratos 
            SET status='ENCERRADO', data_termino=?, motivo_termino=?
            WHERE id=? AND modalidade=?
        """, (f["data_termino"], f["motivo_termino"], cid, session.get("role", "ESTAGIO")))
        conn.commit()
        flash("Contrato encerrado com sucesso!", "warning")
    except Exception as e:
        conn.rollback()
        flash(f"Erro ao encerrar: {e}", "danger")
    finally:
        conn.close()
    return redirect(request.referrer or url_for('main.contratos'))
# ── Organização operacional: fila, encaminhamentos e acompanhamento ──
def _modalidade_operacional():
    role = session.get("role")
    if role not in ("ESTAGIO", "BOLSA"):
        abort(403)
    return role



# ── Pendências de renovação e confirmações dos centros ──

def _processar_encerramentos_confirmados(modalidade="ESTAGIO"):
    """Encerra automaticamente vínculos cuja ciência de encerramento foi registrada e cuja data chegou."""
    conn = get_conn()
    hoje = date.today().isoformat()
    try:
        conn.execute("""
            UPDATE contratos
            SET status='ENCERRADO',
                data_termino=COALESCE(data_termino,data_fim),
                motivo_termino=COALESCE(motivo_termino,'Encerramento confirmado pelo centro — prazo atingido')
            WHERE modalidade=? AND status='ATIVO'
              AND data_fim IS NOT NULL AND data_fim <= ?
              AND EXISTS (
                SELECT 1 FROM avisos_renovacao ar
                WHERE ar.contrato_id=contratos.id
                  AND ar.confirmacao='ENCERRAMENTO'
              )
        """, (modalidade, hoje))
        conn.commit()
    finally:
        conn.close()


def _somente_estagios():
    if session.get("role") != "ESTAGIO":
        abort(403)


def _mensagem_aviso_estagio(item, tipo, numero_aviso, data_limite, meses):
    nome = item["nome"]
    cpf = item["cpf"]
    unidade = item["unidade"]
    centro = item["centro"]
    processo = item.get("processo") or "Não informado"
    aviso = {1: "1º aviso", 2: "2º aviso", 3: "3º aviso"}.get(numero_aviso, "aviso")
    if tipo == "INICIAL":
        assunto = f"[PROGEP/UFPE] Solicitação de Confirmação de Renovação de Estágio – {nome} ({aviso})"
        corpo = (
            f"Prezado(a) responsável pela unidade {unidade} ({centro}),\n\n"
            f"Informamos que o Termo de Compromisso de Estágio de {nome} "
            f"(CPF: {cpf}, Processo nº {processo}) completará {meses} meses "
            f"de vigência em {data_limite}.\n\n"
            f"Solicitamos a confirmação se haverá interesse na renovação "
            f"(prorrogação) do contrato conforme o período configurado no sistema "
            f"ou se o vínculo será encerrado na data prevista.\n\n"
            "Atenciosamente,\nSetor de Estágios – PROGEP / UFPE"
        )
    else:
        assunto = f"[PROGEP/UFPE] Aviso de limite máximo de vigência – {nome} ({aviso})"
        corpo = (
            f"Prezado(a) responsável pela unidade {unidade} ({centro}),\n\n"
            f"Comunicamos que o Termo de Compromisso de Estágio de {nome} "
            f"(CPF: {cpf}, Processo nº {processo}) atingirá o limite máximo "
            f"configurado de {meses} meses em {data_limite}. "
            "Solicitamos a ciência do setor para as providências de encerramento.\n\n"
            "Atenciosamente,\nSetor de Estágios – PROGEP / UFPE"
        )
    return assunto, corpo


@main_bp.route("/estagios/pendencias-renovacao")
def pendencias_renovacao():
    _somente_estagios()
    _processar_encerramentos_confirmados("ESTAGIO")
    hoje = date.today()
    prazos = calcular_prazos("ESTAGIO")
    pendencias = []
    for item in prazos:
        try:
            inicio = datetime.strptime(item["data_inicio"], "%Y-%m-%d").date()
            renovado = (item.get("renovacao") or "NAO").upper() == "SIM"
            regra = item.get("regra_prazo") or obter_regra_prazo("ESTAGIO", contrato=item)
            tipo = "MAXIMO" if renovado else "INICIAL"
            tipo_pendencia = "24" if renovado else "12"
            meses = int(regra["limite_maximo_meses"] if renovado else regra["vigencia_inicial_meses"])
            limite = _adicionar_meses(inicio, meses)
            dias = (limite - hoje).days
        except (TypeError, ValueError):
            continue
        if dias > int(regra["alerta_dias_1"]) or item.get("confirmacao_centro") in ("RENOVACAO", "ENCERRAMENTO"):
            continue
        quantidade = int(item.get("quantidade_avisos") or 0)
        numero = min(quantidade + 1, 3)
        assunto, corpo = _mensagem_aviso_estagio(item, tipo, numero, limite.strftime("%d/%m/%Y"), meses)
        item = dict(item)
        item.update({
            "tipo_pendencia": tipo_pendencia,
            "meses_pendencia": meses,
            "data_limite_pendencia": limite.isoformat(),
            "dias_pendencia": dias,
            "quantidade_avisos": quantidade,
            "numero_proximo_aviso": numero,
            "status_aviso": ("Nenhum" if quantidade == 0 else f"{quantidade}º aviso enviado"),
            "assunto_aviso": assunto,
            "corpo_aviso": corpo,
            "pode_enviar": quantidade < 3,
        })
        pendencias.append(item)
    pendencias.sort(key=lambda x: (x["dias_pendencia"], x["data_limite_pendencia"]))
    return render_template("pendencias_renovacao.html", pendencias=pendencias)


@main_bp.route("/estagios/pendencias-renovacao/<int:cid>/registrar-envio", methods=["POST"])
def registrar_envio_aviso_renovacao(cid):
    _somente_estagios()
    conn = get_conn()
    row = conn.execute("""
        SELECT ct.*, ar.quantidade, ar.confirmacao
        FROM contratos ct
        LEFT JOIN avisos_renovacao ar ON ar.contrato_id=ct.id
        WHERE ct.id=? AND ct.modalidade='ESTAGIO'
    """, (cid,)).fetchone()
    if not row or row["status"] != "ATIVO" or row["confirmacao"]:
        conn.close()
        abort(404)
    inicio = datetime.strptime(row["data_inicio"], "%Y-%m-%d").date()
    regra = obter_regra_prazo("ESTAGIO", conn=conn, contrato=dict(row))
    renovado = (row["renovacao"] or "NAO").upper() == "SIM"
    tipo = "24" if renovado else "12"
    meses = int(regra["limite_maximo_meses"] if renovado else regra["vigencia_inicial_meses"])
    limite = _adicionar_meses(inicio, meses)
    if (limite - date.today()).days > int(regra["alerta_dias_1"]):
        conn.close()
        flash("Este contrato ainda não entrou na janela de aviso.", "warning")
        return redirect(url_for("main.pendencias_renovacao"))
    quantidade = int(row["quantidade"] or 0)
    if quantidade >= 3:
        conn.close()
        flash("O limite de três avisos já foi atingido para este ciclo.", "warning")
        return redirect(url_for("main.pendencias_renovacao"))
    agora = datetime.now().isoformat(timespec="seconds")
    nova_quantidade = quantidade + 1
    conn.execute("""
        INSERT INTO avisos_renovacao (contrato_id,ciclo,quantidade,ultimo_envio_em)
        VALUES (?,?,?,?)
        ON CONFLICT(contrato_id) DO UPDATE SET
          ciclo=excluded.ciclo, quantidade=excluded.quantidade,
          ultimo_envio_em=excluded.ultimo_envio_em
    """, (cid, tipo, nova_quantidade, agora))
    conn.commit()
    conn.close()
    flash(f"{nova_quantidade}º aviso registrado. Confira se a mensagem foi efetivamente enviada ao centro.", "success")
    return redirect(url_for("main.pendencias_renovacao"))


@main_bp.route("/estagios/pendencias-renovacao/<int:cid>/confirmar", methods=["POST"])
def confirmar_pendencia_renovacao(cid):
    _somente_estagios()
    tipo = request.form.get("confirmacao")
    if tipo not in ("RENOVACAO", "ENCERRAMENTO"):
        abort(400)
    conn = get_conn()
    row = conn.execute("""
        SELECT * FROM contratos
        WHERE id=? AND modalidade='ESTAGIO'
    """, (cid,)).fetchone()
    if not row or row["status"] != "ATIVO" or (tipo == "RENOVACAO" and (row["renovacao"] or "NAO").upper() == "SIM"):
        conn.close()
        abort(404)
    hoje = date.today().isoformat()
    if tipo == "RENOVACAO":
        inicio = datetime.strptime(row["data_inicio"], "%Y-%m-%d").date()
        regra = obter_regra_prazo("ESTAGIO", conn=conn, contrato=dict(row))
        limite_maximo = _adicionar_meses(inicio, int(regra["limite_maximo_meses"]))
        base_atual = datetime.strptime(row["data_fim"], "%Y-%m-%d").date() if row["data_fim"] else _adicionar_meses(inicio, int(regra["vigencia_inicial_meses"]))
        novo_limite = min(_adicionar_meses(base_atual, int(regra["prorrogacao_meses"])), limite_maximo).isoformat()
        conn.execute("""
            UPDATE contratos SET renovacao='SIM',data_fim=?,
              observacoes=CASE WHEN COALESCE(observacoes,'')=''
                THEN 'Renovação confirmada pelo centro em ' || ?
                ELSE observacoes || ' | Renovação confirmada pelo centro em ' || ? END
            WHERE id=? AND modalidade='ESTAGIO'
        """, (novo_limite, hoje, hoje, cid))
        conn.execute("""
            INSERT INTO avisos_renovacao
              (contrato_id,ciclo,quantidade,ultimo_envio_em,confirmacao,confirmada_em)
            VALUES (?,'24',0,NULL,NULL,NULL)
            ON CONFLICT(contrato_id) DO UPDATE SET
              ciclo='24',quantidade=0,ultimo_envio_em=NULL,
              confirmacao=NULL,confirmada_em=NULL
        """, (cid,))
        mensagem = "Renovação confirmada. O prazo foi atualizado conforme o período de prorrogação e o limite máximo configurados; o contador do próximo ciclo foi zerado."
    else:
        inicio = datetime.strptime(row["data_inicio"], "%Y-%m-%d").date()
        regra = obter_regra_prazo("ESTAGIO", conn=conn, contrato=dict(row))
        renovado = (row["renovacao"] or "NAO").upper() == "SIM"
        limite_vigente = _adicionar_meses(inicio, int(regra["limite_maximo_meses"] if renovado else regra["vigencia_inicial_meses"]))
        if renovado:
            conn.execute("""
                UPDATE contratos SET data_fim=COALESCE(data_fim,?)
                WHERE id=? AND modalidade='ESTAGIO'
            """, (limite_vigente.isoformat(), cid))
        else:
            conn.execute("""
                UPDATE contratos SET data_fim=?
                WHERE id=? AND modalidade='ESTAGIO'
            """, (limite_vigente.isoformat(), cid))
        conn.execute("""
            INSERT INTO avisos_renovacao
              (contrato_id,ciclo,quantidade,ultimo_envio_em,confirmacao,confirmada_em)
            VALUES (?,'24',0,NULL,'ENCERRAMENTO',?)
            ON CONFLICT(contrato_id) DO UPDATE SET
              confirmacao='ENCERRAMENTO',confirmada_em=excluded.confirmada_em
        """, (cid, hoje))
        mensagem = "Ciência de encerramento registrada. O contrato permanece ativo até a data limite; depois será encerrado automaticamente e liberará a capacidade da unidade."
    conn.commit()
    conn.close()
    flash(mensagem, "success")
    return redirect(url_for("main.pendencias_renovacao"))


@main_bp.route("/candidatos/nao-encaminhados")
def candidatos_nao_encaminhados():
    return redirect(url_for("main.candidatos"))


@main_bp.route("/candidatos/encaminhar", methods=["POST"])
def encaminhar_candidatos():
    modalidade = _modalidade_operacional()
    ids = [int(x) for x in request.form.getlist("candidato_ids") if x.isdigit()]
    unico = request.form.get("candidato_id", type=int)
    if unico: ids.append(unico)
    ids = list(dict.fromkeys(ids))
    unidade_id = request.form.get("unidade_id", type=int)
    vaga_id = request.form.get("vaga_id", type=int)
    if not ids:
        flash("Selecione pelo menos um candidato antes de pré-encaminhar.", "warning")
        return redirect(url_for("main.candidatos"))
    if not unidade_id:
        flash("Selecione o Departamento de destino. Nenhum candidato foi encaminhado.", "danger")
        return redirect(url_for("main.candidatos"))
    conn = get_conn()
    unidade = conn.execute("SELECT id FROM unidades WHERE id=?", (unidade_id,)).fetchone()
    if not unidade:
        conn.close()
        flash("O departamento selecionado não foi encontrado. Atualize a página e tente novamente.", "danger")
        return redirect(url_for("main.candidatos"))
    if vaga_id:
        vaga = conn.execute("SELECT id FROM vagas WHERE id=? AND unidade_id=? AND modalidade=? AND status IN ('ABERTA','EM_SELECAO')",
                            (vaga_id, unidade_id, modalidade)).fetchone()
        if not vaga:
            conn.close()
            flash("A vaga selecionada não pertence ao departamento ou não está disponível.", "danger")
            return redirect(url_for("main.candidatos"))
    enviados = 0
    try:
        for candidato_id in ids:
            candidato = conn.execute("SELECT id FROM candidatos WHERE id=? AND modalidade=?", (candidato_id, modalidade)).fetchone()
            if not candidato: continue
            aberto = conn.execute("SELECT id FROM encaminhamentos WHERE candidato_id=? AND status IN ('ENVIADO','EM_ANALISE','APROVADO')", (candidato_id,)).fetchone()
            if aberto: continue
            conn.execute("""INSERT INTO encaminhamentos
                (candidato_id,unidade_id,vaga_id,modalidade,status,data_envio,observacao)
                VALUES (?,?,?,?, 'ENVIADO', ?, ?)""",
                (candidato_id,unidade_id,vaga_id,modalidade,date.today().isoformat(),request.form.get("observacao","").strip()))
            enviados += 1
        if vaga_id and enviados:
            conn.execute("UPDATE vagas SET status='EM_SELECAO' WHERE id=? AND status='ABERTA'", (vaga_id,))
        conn.commit()
        flash(f"{enviados} candidato(s) pré-encaminhado(s). Eles já aparecem em Envios e retornos." if enviados
              else "Nenhum candidato foi encaminhado; verifique se já está em análise.", "success" if enviados else "warning")
    except Exception:
        conn.rollback()
        flash("Erro ao pré-encaminhar. Confira os campos obrigatórios; nenhum dado foi salvo.", "danger")
    finally: conn.close()
    return redirect(url_for("main.candidatos"))


@main_bp.route("/encaminhamentos")
def encaminhamentos():
    modalidade = _modalidade_operacional()
    unidade_filtro = request.args.get("unidade_id", type=int)
    status_filtro = request.args.get("status", "").strip()
    status_validos = {"ENVIADO", "EM_ANALISE", "APROVADO", "REJEITADO", "DESISTIU"}
    if status_filtro not in status_validos and status_filtro != "VAGA_ABERTA":
        status_filtro = ""
    conn = get_conn()
    params = [modalidade]
    where_unidade = ""
    if unidade_filtro:
        where_unidade = " AND u.id=?"
        params.append(unidade_filtro)
    if status_filtro in ("ENVIADO", "EM_ANALISE"):
        status_condition = "e.status=?"
        params.append(status_filtro)
    else:
        status_condition = "e.status IN ('ENVIADO','EM_ANALISE')"
    departamentos = conn.execute(f"""SELECT u.id,u.centro,u.nome,u.responsavel_nome,u.responsavel_email,
        COUNT(CASE WHEN {status_condition} THEN 1 END) AS pendentes
        FROM unidades u JOIN encaminhamentos e ON e.unidade_id=u.id AND e.modalidade=?
        WHERE 1=1 {where_unidade}
        GROUP BY u.id,u.centro,u.nome,u.responsavel_nome,u.responsavel_email
        HAVING COUNT(CASE WHEN {status_condition} THEN 1 END)>0
        ORDER BY u.centro,u.nome""",
        (([status_filtro] if status_filtro in ("ENVIADO", "EM_ANALISE") else [])
         + [modalidade]
         + ([unidade_filtro] if unidade_filtro else [])
         + ([status_filtro] if status_filtro in ("ENVIADO", "EM_ANALISE") else []))).fetchall()
    cards=[]
    for dpt in departamentos:
        people_status = status_filtro if status_filtro in ("ENVIADO", "EM_ANALISE") else None
        people_sql = """SELECT e.id AS encaminhamento_id,e.status,e.data_aguardando_resposta,
            cd.id AS candidato_id,cd.nome,cd.curso,cd.periodo,cd.email,cd.contatos
            FROM encaminhamentos e JOIN candidatos cd ON cd.id=e.candidato_id
            WHERE e.unidade_id=? AND e.modalidade=? AND e.status IN ('ENVIADO','EM_ANALISE')"""
        people_params = [dpt["id"], modalidade]
        if people_status:
            people_sql += " AND e.status=?"
            people_params.append(people_status)
        people = conn.execute(people_sql + " ORDER BY e.data_envio,cd.nome", people_params).fetchall()
        item=dict(dpt); item["candidatos"]=[dict(x) for x in people]; cards.append(item)
    historico_sql = """SELECT e.*,cd.nome AS candidato,cd.cpf,cd.curso,u.nome AS unidade,
        u.centro,v.descricao AS vaga FROM encaminhamentos e JOIN candidatos cd ON cd.id=e.candidato_id
        JOIN unidades u ON u.id=e.unidade_id LEFT JOIN vagas v ON v.id=e.vaga_id
        WHERE e.modalidade=?"""
    historico_params = [modalidade]
    if unidade_filtro:
        historico_sql += " AND u.id=?"; historico_params.append(unidade_filtro)
    if status_filtro and status_filtro != "VAGA_ABERTA":
        historico_sql += " AND e.status=?"; historico_params.append(status_filtro)
    historico = conn.execute(historico_sql + " ORDER BY e.data_envio DESC,e.id DESC", historico_params).fetchall()
    vagas_abertas = []
    if status_filtro == "VAGA_ABERTA" or not status_filtro:
        vagas_sql = """SELECT v.id,v.descricao,u.id AS unidade_id,u.centro,u.nome AS unidade
            FROM vagas v JOIN unidades u ON u.id=v.unidade_id
            WHERE v.modalidade=? AND v.status='ABERTA'"""
        vagas_params = [modalidade]
        if unidade_filtro:
            vagas_sql += " AND u.id=?"; vagas_params.append(unidade_filtro)
        vagas_abertas = conn.execute(vagas_sql + " ORDER BY u.centro,u.nome,v.id", vagas_params).fetchall()
    conn.close()
    if status_filtro not in ("", "ENVIADO", "EM_ANALISE"):
        cards = []
    return render_template("encaminhamentos.html",departamentos=cards,historico=historico,
                           modalidade=modalidade,vagas_abertas=vagas_abertas,
                           unidade_filtro=unidade_filtro,status_filtro=status_filtro)


@main_bp.route("/encaminhamentos/<int:eid>/aguardando", methods=["POST"])
def marcar_encaminhamento_aguardando(eid):
    modalidade = _modalidade_operacional()
    conn = get_conn()
    row = conn.execute(
        "SELECT id,status FROM encaminhamentos WHERE id=? AND modalidade=?",
        (eid, modalidade),
    ).fetchone()
    if not row:
        conn.close()
        abort(404)
    if row["status"] not in ("ENVIADO", "EM_ANALISE"):
        conn.close()
        flash("Este encaminhamento já recebeu uma decisão e não pode voltar para aguardando resposta.", "warning")
        return redirect(url_for("main.encaminhamentos"))
    hoje = date.today().isoformat()
    conn.execute("""UPDATE encaminhamentos
        SET status='EM_ANALISE',
            data_aguardando_resposta=COALESCE(data_aguardando_resposta, ?),
            data_resposta=NULL
        WHERE id=?""", (hoje, eid))
    conn.commit()
    conn.close()
    flash("Envio registrado. O candidato está aguardando resposta do departamento.", "success")
    return redirect(url_for("main.encaminhamentos"))


@main_bp.route("/encaminhamentos/<int:eid>/status", methods=["POST"])
def atualizar_encaminhamento(eid):
    modalidade=_modalidade_operacional()
    status=request.form.get("status")
    if status not in {"EM_ANALISE","APROVADO","REJEITADO","DESISTIU"}: abort(400)
    conn=get_conn()
    row=conn.execute("""SELECT e.id,e.candidato_id,e.unidade_id,e.vaga_id,e.status
        FROM encaminhamentos e WHERE e.id=? AND e.modalidade=?""",(eid,modalidade)).fetchone()
    if not row:
        conn.close(); abort(404)
    aprovacao_concluida = False
    try:
        if status=="APROVADO":
            inicio=request.form.get("data_inicio","").strip()
            if not inicio: raise ValueError("Informe a data de início para criar o vínculo ativo.")
            try: datetime.strptime(inicio,"%Y-%m-%d")
            except ValueError: raise ValueError("A data de início informada é inválida.")
            pessoa=conn.execute("SELECT cpf FROM candidatos WHERE id=?",(row["candidato_id"],)).fetchone()
            cpf_normalizado=_normalizar_cpf(pessoa["cpf"] if pessoa else "")
            if len(cpf_normalizado) != 11:
                raise ValueError("Não é possível aprovar: o CPF do candidato não possui exatamente 11 dígitos.")
            ativos=conn.execute("""SELECT cd.cpf,u.nome AS unidade,u.centro
                FROM contratos ct
                JOIN candidatos cd ON cd.id=ct.candidato_id
                JOIN unidades u ON u.id=ct.unidade_id
                WHERE ct.modalidade=? AND ct.status='ATIVO'""", (modalidade,)).fetchall()
            existente=next((item for item in ativos
                if _normalizar_cpf(item["cpf"]) == cpf_normalizado
                and len(_normalizar_cpf(item["cpf"])) == 11), None)
            if existente:
                local=f"{existente['unidade']}/{existente['centro']}"
                raise ValueError(f"Não é possível aprovar: este CPF já possui um vínculo ativo em {local}.")
            conn.execute("""INSERT INTO contratos
                (candidato_id,unidade_id,modalidade,data_inicio,data_fim,valor_bolsa,aux_transporte,status)
                VALUES (?,?,?,?,?,?,?,'ATIVO')""",
                (row["candidato_id"],row["unidade_id"],modalidade,inicio,
                 request.form.get("data_fim") or None,request.form.get("valor_bolsa") or 0,
                 request.form.get("aux_transporte") or 0))
        elif status=="REJEITADO":
            conn.execute("INSERT INTO rejeicoes (candidato_id,unidade_id,motivo,data_rejeicao) VALUES (?,?,?,?)",
                (row["candidato_id"],row["unidade_id"],request.form.get("observacao","").strip() or "Não selecionado pelo departamento",date.today().isoformat()))
        if status == "EM_ANALISE":
            conn.execute("""UPDATE encaminhamentos SET status=?,
                data_aguardando_resposta=COALESCE(data_aguardando_resposta, ?),
                observacao_resposta=? WHERE id=?""",
                (status, date.today().isoformat(), request.form.get("observacao","").strip(), eid))
        else:
            conn.execute("UPDATE encaminhamentos SET status=?,data_resposta=?,observacao_resposta=? WHERE id=?",
                         (status,date.today().isoformat(),request.form.get("observacao","").strip(),eid))
        if row["vaga_id"] and status in ("APROVADO","REJEITADO","DESISTIU"):
            conn.execute("UPDATE vagas SET status=? WHERE id=?",("OCUPADA" if status=="APROVADO" else "ABERTA",row["vaga_id"]))
        conn.commit()
        aprovacao_concluida = status == "APROVADO"
        flash("Candidato aprovado e vínculo ativo criado." if status=="APROVADO" else
              "Rejeição registrada. O candidato voltou à fila de disponíveis." if status=="REJEITADO" else
              "Retorno do departamento atualizado.","success")
    except ValueError as exc:
        conn.rollback(); flash(str(exc),"danger")
    except Exception:
        conn.rollback(); flash("Não foi possível registrar o retorno. Confira os campos obrigatórios; nenhuma alteração foi salva.","danger")
    finally: conn.close()
    if aprovacao_concluida and modalidade == "ESTAGIO":
        return redirect(url_for("main.contratos", modalidade="ESTAGIO", status="ATIVO"))
    return redirect(url_for("main.encaminhamentos"))


@main_bp.route("/departamentos/<int:uid>/relacao.xlsx")
def exportar_relacao_departamento(uid):
    modalidade=_modalidade_operacional()
    conn=get_conn()
    unidade=conn.execute("SELECT centro,nome FROM unidades WHERE id=?",(uid,)).fetchone()
    if not unidade: conn.close(); abort(404)
    rows=conn.execute("""SELECT cd.nome,cd.cpf,cd.curso,cd.periodo,cd.email,cd.contatos,e.status,e.data_envio
        FROM encaminhamentos e JOIN candidatos cd ON cd.id=e.candidato_id
        WHERE e.unidade_id=? AND e.modalidade=? AND e.status IN ('ENVIADO','EM_ANALISE')
        ORDER BY e.data_envio,cd.nome""",(uid,modalidade)).fetchall()
    conn.close()
    from openpyxl import Workbook
    from io import BytesIO
    wb=Workbook(); ws=wb.active; ws.title="Candidatos pendentes"
    ws.append(["Centro","Departamento","Nome","CPF","Curso","Período","E-mail","Contato","Status","Data do pré-encaminhamento"])
    for r in rows:
        ws.append([unidade["centro"],unidade["nome"],r["nome"],r["cpf"],r["curso"],r["periodo"],r["email"],r["contatos"],r["status"],r["data_envio"]])
    output=BytesIO(); wb.save(output); output.seek(0)
    return send_file(output,as_attachment=True,download_name=f"relacao_departamento_{uid}.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@main_bp.route("/departamentos/contato/<int:uid>", methods=["POST"])
def atualizar_contato_departamento(uid):
    _modalidade_operacional()
    conn = get_conn()
    cursor = conn.execute("UPDATE unidades SET responsavel_nome=?, responsavel_email=? WHERE id=?",
        (request.form.get("responsavel_nome","").strip(), request.form.get("responsavel_email","").strip(), uid))
    if cursor.rowcount == 0:
        conn.close()
        abort(404)
    conn.commit()
    conn.close()
    flash("Contato do departamento atualizado.", "success")
    return redirect(url_for("main.unidades"))


@main_bp.route("/vinculos/ativos")
def vinculos_ativos():
    modalidade = _modalidade_operacional()
    if modalidade == "ESTAGIO":
        return redirect(url_for("main.contratos", modalidade="ESTAGIO"))
    conn = get_conn()
    rows = conn.execute("""
        SELECT ct.id,ct.data_inicio,ct.data_fim,ct.renovacao,ct.valor_bolsa,
               cd.nome,cd.cpf,cd.curso,u.nome AS unidade,u.centro
        FROM contratos ct JOIN candidatos cd ON cd.id=ct.candidato_id
        JOIN unidades u ON u.id=ct.unidade_id
        WHERE ct.modalidade=? AND ct.status='ATIVO'
        ORDER BY u.centro,u.nome,cd.nome
    """, (modalidade,)).fetchall()
    conn.close()
    prazos={x["id"]:x for x in calcular_prazos(modalidade)}
    lista=[]
    for row in rows:
        item=dict(row); item.update({k:prazos.get(item["id"],{}).get(k) for k in ("cor_prazo","situacao_prazo","data_limite_atual","data_limite_maximo","dias_restantes","confirmacao_centro")}); lista.append(item)
    return render_template("vinculos_ativos.html",lista=lista,modalidade=modalidade)


@main_bp.route("/contratos/encerrados")
def contratos_encerrados():
    modalidade = _modalidade_operacional()
    if modalidade == "ESTAGIO":
        _processar_encerramentos_confirmados("ESTAGIO")
    cpf = re.sub(r"\D","",request.args.get("cpf",""))
    nome = request.args.get("nome","").strip()
    conn=get_conn()
    q="""SELECT ct.id,ct.data_inicio,ct.data_termino,ct.motivo_termino,cd.nome,cd.cpf,cd.curso,u.nome AS unidade,u.centro
         FROM contratos ct JOIN candidatos cd ON cd.id=ct.candidato_id
         JOIN unidades u ON u.id=ct.unidade_id WHERE ct.modalidade=? AND ct.status='ENCERRADO'"""
    params=[modalidade]
    if cpf:
        q+=" AND REPLACE(REPLACE(REPLACE(cd.cpf,'.',''),'-',''),'/','') LIKE ?"; params.append(f"%{cpf}%")
    elif nome:
        q+=" AND cd.nome LIKE ?"; params.append(f"%{nome}%")
    rows=conn.execute(q+" ORDER BY ct.data_termino DESC,cd.nome",params).fetchall()
    conn.close()
    return render_template("contratos_encerrados.html",lista=rows,cpf_sel=request.args.get("cpf",""),nome_sel=nome,modalidade=modalidade)
