from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify, send_file, abort, session
import os, re, openpyxl, json
from datetime import datetime, date, date
from werkzeug.security import check_password_hash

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
        pagamentos_fechados = c.execute("""
            SELECT p.id,p.competencia,ct.modalidade
            FROM pagamentos p JOIN contratos ct ON ct.id=p.contrato_id
            WHERE p.status='FECHADO'
            ORDER BY p.competencia DESC,p.id DESC LIMIT 100
        """).fetchall()
        conn.close()
        return render_template("gestor_dashboard.html", stats=stats, ocupacao=ocupacao,
                               pagamentos_fechados=pagamentos_fechados)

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
    vagas_em_andamento = c.execute("""SELECT v.id,v.unidade_id,v.descricao,v.status,u.centro,u.nome AS departamento
        FROM vagas v JOIN unidades u ON u.id=v.unidade_id
        WHERE v.modalidade='ESTAGIO' AND v.status IN ('ABERTA','EM_SELECAO')
        ORDER BY CASE v.status WHEN 'ABERTA' THEN 0 ELSE 1 END,u.centro,u.nome,v.id DESC""").fetchall() if modalidade == "ESTAGIO" else []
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
        vagas_em_andamento=vagas_em_andamento,
    )

# --- CONSULTA GERAL / HISTÓRICO DE PESSOAS ---
@main_bp.route("/consulta-geral")
def consulta_geral():
    modalidade=_modalidade_operacional()
    termo=request.args.get("q","").strip()
    cpf_termo=_normalizar_cpf(termo)
    conn=get_conn()
    registros=conn.execute("SELECT * FROM candidatos WHERE modalidade=?",(modalidade,)).fetchall()
    pessoas={}
    for row in registros:
        item=dict(row); key=_normalizar_cpf(item.get("cpf")) or f"sem-cpf-{item['id']}"
        if termo and ((cpf_termo and cpf_termo not in key) or (not cpf_termo and termo.casefold() not in (item.get("nome") or "").casefold())): continue
        if key not in pessoas: pessoas[key]={"cpf":key,"id":item["id"],"nome":item.get("nome") or "","curso":item.get("curso") or "",
          "email":item.get("email") or "","contatos":item.get("contatos") or "","candidaturas":0,
          "data_registro":item.get("data_inscricao") or ""}
        p=pessoas[key]; p["candidaturas"]+=1
        if item.get("data_inscricao") and (not p.get("data_registro") or item["data_inscricao"]<p["data_registro"]):
            p["data_registro"]=item["data_inscricao"]
        if not p["email"] and item.get("email"): p["email"]=item["email"]
        if not p["contatos"] and item.get("contatos"): p["contatos"]=item["contatos"]
    conn.close()
    lista=sorted(pessoas.values(),key=lambda p:(p["nome"] or "").casefold())
    return render_template("consulta_geral.html",lista=lista,termo=termo,modalidade=modalidade)


@main_bp.route("/consulta-geral/<cpf>")
def dossie_pessoa(cpf):
    modalidade=_modalidade_operacional(); cpf_norm=_normalizar_cpf(cpf)
    if len(cpf_norm)!=11: abort(404)
    conn=get_conn()
    candidatos=[dict(r) for r in conn.execute("SELECT * FROM candidatos WHERE modalidade=?",(modalidade,)).fetchall() if _normalizar_cpf(r["cpf"])==cpf_norm]
    if not candidatos: conn.close(); abort(404)
    ids=[int(c["id"]) for c in candidatos]; marks=",".join("?" for _ in ids); params=tuple(ids)
    contratos=[dict(r) for r in conn.execute("""SELECT ct.*,u.nome AS unidade,u.centro FROM contratos ct JOIN unidades u ON u.id=ct.unidade_id
      WHERE ct.modalidade=? AND ct.candidato_id IN (""" + marks + ") ORDER BY ct.data_inicio,ct.id",(modalidade,)+params).fetchall()]
    encaminhamentos=[dict(r) for r in conn.execute("""SELECT e.*,u.nome AS unidade,u.centro FROM encaminhamentos e JOIN unidades u ON u.id=e.unidade_id
      WHERE e.modalidade=? AND e.candidato_id IN (""" + marks + ") ORDER BY e.data_envio,e.id",(modalidade,)+params).fetchall()]
    rejeicoes=[dict(r) for r in conn.execute("""SELECT r.*,u.nome AS unidade,u.centro FROM rejeicoes r JOIN unidades u ON u.id=r.unidade_id
      WHERE r.candidato_id IN (""" + marks + ") ORDER BY r.data_rejeicao,r.id",params).fetchall()]
    convocacoes=[dict(r) for r in conn.execute("""SELECT cv.*,u.nome AS unidade,u.centro FROM convocacoes cv JOIN unidades u ON u.id=cv.unidade_id
      WHERE cv.candidato_id IN (""" + marks + ") ORDER BY cv.data_envio,cv.id",params).fetchall()]
    historico_pagamentos=[dict(r) for r in conn.execute("""SELECT p.*,cd.nome,cd.cpf,ct.modalidade
      FROM pagamentos p JOIN contratos ct ON ct.id=p.contrato_id
      JOIN candidatos cd ON cd.id=ct.candidato_id
      WHERE ct.modalidade=? AND ct.candidato_id IN (""" + marks + ") ORDER BY p.competencia DESC,p.id", (modalidade,)+params).fetchall()]
    conn.close(); eventos=[]
    for c in candidatos:
        eventos.append({"data":c.get("data_inscricao") or "","tipo":"Inscrição","titulo":"Inscrição recebida",
          "descricao":f"{c.get('curso') or 'Curso não informado'} · {c.get('email') or c.get('contatos') or 'Contato não informado'}","status":"Inscrito"})
    for e in encaminhamentos:
        sn={"ENVIADO":"Pré-encaminhado","EM_ANALISE":"Aguardando resposta","APROVADO":"Aprovado","REJEITADO":"Rejeitado","DESISTIU":"Desistiu"}.get(e.get("status"),e.get("status"))
        dt=e.get("data_resposta") if e.get("status") in ("APROVADO","REJEITADO","DESISTIU") and e.get("data_resposta") else (e.get("data_aguardando_resposta") if e.get("status")=="EM_ANALISE" and e.get("data_aguardando_resposta") else e.get("data_envio"))
        eventos.append({"data":dt or e.get("data_envio") or "","tipo":"Encaminhamento","titulo":f"{sn} · {e.get('centro') or ''} — {e.get('unidade') or ''}",
          "descricao":e.get("observacao_resposta") or e.get("observacao") or "Participação em processo seletivo.","status":sn})
    for r in rejeicoes:
        eventos.append({"data":r.get("data_rejeicao") or "","tipo":"Rejeição","titulo":f"Rejeitado · {r.get('centro') or ''} — {r.get('unidade') or ''}",
          "descricao":r.get("motivo") or "Motivo não informado.","status":"Rejeitado"})
    for cv in convocacoes:
        eventos.append({"data":cv.get("data_envio") or "","tipo":"Convocação","titulo":f"Convocação · {cv.get('centro') or ''} — {cv.get('unidade') or ''}",
          "descricao":"Convocação registrada no sistema.","status":cv.get("status") or "Enviado"})
    for ct in contratos:
        eventos.append({"data":ct.get("data_inicio") or "","tipo":"Vínculo","titulo":f"{'Vínculo ativo' if ct.get('status')=='ATIVO' else 'Vínculo encerrado'} · {ct.get('centro') or ''} — {ct.get('unidade') or ''}",
          "descricao":f"Início: {ct.get('data_inicio') or '—'} · Término: {ct.get('data_termino') or ct.get('data_fim') or '—'} · {'Prorrogado' if ct.get('renovacao')=='SIM' else 'Sem prorrogação'}","status":ct.get("status") or ""})
        if ct.get("data_termino") or ct.get("motivo_termino"):
            eventos.append({"data":ct.get("data_termino") or ct.get("data_fim") or "","tipo":"Desligamento","titulo":"Encerramento do vínculo","descricao":ct.get("motivo_termino") or "Motivo não informado.","status":"Encerrado"})
    eventos.sort(key=lambda e:((e.get("data") or ""),e.get("tipo") or ""))
    principal=sorted(candidatos,key=lambda c:(c.get("nome") or "").casefold())[0]
    return render_template("dossie_pessoa.html",pessoa=principal,candidatos=candidatos,contratos=contratos,eventos=eventos,historico_pagamentos=historico_pagamentos,cpf=cpf_norm,modalidade=modalidade)


# --- CANDIDATOS ---
@main_bp.route("/candidatos")
def candidatos():
    conn = get_conn()
    modalidade = session.get("role") if session.get("role") in ("ESTAGIO", "BOLSA") else request.args.get("modalidade", "ESTAGIO")
    curso = request.args.get("curso", "")
    nome = request.args.get("nome", "").strip()
    cpf = re.sub(r"\D", "", request.args.get("cpf", ""))
    filtro = request.args.get("situacao", "disponiveis")
    vaga_filtro = request.args.get("vaga_id", type=int)
    q = """SELECT cd.*,
             (SELECT e.status FROM encaminhamentos e WHERE e.candidato_id=cd.id ORDER BY e.id DESC LIMIT 1) AS ultimo_status,
             (SELECT COUNT(*) FROM convocacoes cv WHERE cv.candidato_id=cd.id) AS total_conv,
             (SELECT COUNT(*) FROM rejeicoes r WHERE r.candidato_id=cd.id) AS total_rej
           FROM candidatos cd WHERE cd.modalidade=?"""
    params = [modalidade]
    if filtro == "disponiveis":
        q += """ AND NOT EXISTS (SELECT 1 FROM encaminhamentos e WHERE e.candidato_id=cd.id
                    AND e.status IN ('ENVIADO','EM_ANALISE','APROVADO'))"""
    elif filtro == "encaminhados":
        # Somente o último encaminhamento pendente; aprovados/vinculados saem definitivamente da fila.
        q += """ AND (SELECT e.status FROM encaminhamentos e WHERE e.candidato_id=cd.id
                    ORDER BY e.id DESC LIMIT 1) IN ('ENVIADO','EM_ANALISE')
                    AND NOT EXISTS (SELECT 1 FROM contratos ct WHERE ct.candidato_id=cd.id
                    AND ct.modalidade=cd.modalidade AND ct.status='ATIVO')"""
    if cpf:
        q += " AND REPLACE(REPLACE(REPLACE(cd.cpf, '.', ''), '-', ''), '/', '') LIKE ?"
        params.append(f"%{cpf}%")
    elif nome:
        q += " AND cd.nome LIKE ?"; params.append(f"%{nome}%")
    if curso:
        q += " AND cd.curso LIKE ?"; params.append(f"%{curso}%")
    if vaga_filtro:
        vaga_selecionada = conn.execute("""SELECT v.id,v.unidade_id,v.descricao,v.status,u.centro,u.nome AS departamento
            FROM vagas v JOIN unidades u ON u.id=v.unidade_id
            WHERE v.id=? AND v.modalidade=? AND v.status IN ('ABERTA','EM_SELECAO')""",(vaga_filtro,modalidade)).fetchone()
        if not vaga_selecionada:
            vaga_filtro = None
    else:
        vaga_selecionada = None
    lista = conn.execute(q + " ORDER BY cd.data_inscricao, cd.nome", params).fetchall()
    cursos = [r[0] for r in conn.execute("SELECT DISTINCT curso FROM candidatos WHERE modalidade=? ORDER BY curso", (modalidade,)).fetchall()]
    vagas_disponiveis = conn.execute("""SELECT v.id,v.unidade_id,v.descricao,v.status,u.centro,u.nome AS departamento
        FROM vagas v JOIN unidades u ON u.id=v.unidade_id
        WHERE v.modalidade=? AND v.status IN ('ABERTA','EM_SELECAO')
        ORDER BY u.centro,u.nome,v.id DESC""",(modalidade,)).fetchall()
    conn.close()
    return render_template("candidatos.html", lista=lista, modalidade=modalidade, cursos=cursos,
        vagas_disponiveis=vagas_disponiveis, vaga_filtro=vaga_filtro, vaga_selecionada=vaga_selecionada,
        curso_sel=curso, nome_sel=nome, cpf_sel=request.args.get("cpf", ""),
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
    centros = [r[0] for r in conn.execute("SELECT DISTINCT centro FROM unidades WHERE centro IS NOT NULL AND TRIM(centro)<>'' ORDER BY centro").fetchall()] if modalidade == "ESTAGIO" else []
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
    historico_pagamentos = conn.execute(
        "SELECT * FROM pagamentos WHERE contrato_id=? ORDER BY competencia DESC", (cid,)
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
    return render_template("contrato_detalhe.html", ct=ct, frequencias=frequencias, historico_pagamentos=historico_pagamentos, unidades=unidades, abrir_edicao=request.args.get("editar") == "1", prazo=prazo,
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


def _dados_folha_pagamentos(mes_ref, modalidade):
    """Monta a competência a partir dos vínculos e sobrepõe o histórico já salvo."""
    try:
        inicio_mes = datetime.strptime(mes_ref, "%Y-%m").date().replace(day=1)
    except (TypeError, ValueError):
        raise ValueError("Selecione uma competência válida.")
    if inicio_mes.strftime("%Y-%m") != mes_ref:
        raise ValueError("Selecione uma competência válida.")
    if inicio_mes.month == 12:
        proximo_mes = date(inicio_mes.year + 1, 1, 1)
    else:
        proximo_mes = date(inicio_mes.year, inicio_mes.month + 1, 1)
    fim_mes = proximo_mes.fromordinal(proximo_mes.toordinal() - 1)
    conn = get_conn()
    try:
        rows = conn.execute("""
            SELECT ct.*, cd.nome, cd.cpf, cd.curso, u.nome AS unidade, u.centro
            FROM contratos ct
            JOIN candidatos cd ON cd.id=ct.candidato_id
            JOIN unidades u ON u.id=ct.unidade_id
            WHERE ct.modalidade=?
              AND (
                ((ct.status='ATIVO' OR (ct.status='ENCERRADO' AND ct.data_termino IS NOT NULL))
                  AND COALESCE(ct.motivo_termino,'') NOT LIKE ?
                  AND ct.data_inicio <= ?
                  AND COALESCE(ct.data_termino, ct.data_fim, '9999-12-31') >= ?)
                OR EXISTS (SELECT 1 FROM pagamentos p
                           WHERE p.contrato_id=ct.id AND p.competencia=?)
              )
            ORDER BY u.centro, u.nome, cd.nome, ct.id
        """, (modalidade, "Cancelado:%", fim_mes.isoformat(), inicio_mes.isoformat(), mes_ref)).fetchall()
        saved = conn.execute("""
            SELECT p.* FROM pagamentos p
            JOIN contratos ct ON ct.id=p.contrato_id
            WHERE p.competencia=? AND ct.modalidade=?
        """, (mes_ref, modalidade)).fetchall()
        saved_by_contract = {int(row["contrato_id"]): dict(row) for row in saved}
        saved_months = [r["competencia"] for r in conn.execute(
            """SELECT DISTINCT p.competencia FROM pagamentos p
               JOIN contratos ct ON ct.id=p.contrato_id
               WHERE ct.modalidade=? ORDER BY p.competencia DESC""", (modalidade,)
        ).fetchall()]
    finally:
        conn.close()
    registros = []
    for row in rows:
        item = dict(row)
        payment = saved_by_contract.get(int(item["id"]))
        if payment:
            for field in ("valor_bolsa", "valor_transporte", "valor_retroativo",
                          "obs_retroativo", "banco", "agencia", "conta", "processo"):
                item[field] = payment.get(field)
            item["aux_transporte"] = payment.get("valor_transporte")
            item["retroativo"] = payment.get("valor_retroativo") or 0
            item["pagamento_status"] = payment.get("status") or "PREVIA"
            item["pagamento_id"] = payment.get("id")
        else:
            retroativo_base = float(item.get("retroativo") or 0)
            item["valor_transporte"] = item.get("aux_transporte") or 0
            item["valor_retroativo"] = 0
            item["retroativo"] = 0
            item["obs_retroativo"] = ""
            item["pagamento_status"] = "PREVIA"
            item["pagamento_id"] = None
            item["retroativo_cadastro_ignorado"] = retroativo_base > 0
        pendencias = []
        if not item.get("valor_bolsa") or float(item.get("valor_bolsa") or 0) <= 0:
            pendencias.append("Valor da bolsa não informado")
        if modalidade == "ESTAGIO" and item.get("aux_transporte") is None:
            pendencias.append("Auxílio-transporte não informado")
        for field, message in (("banco","Banco não informado"),("agencia","Agência não informada"),
                               ("conta","Conta corrente não informada"),("processo","Processo não informado")):
            if not item.get(field):
                pendencias.append(message)
        if float(item.get("retroativo") or 0) > 0 and not item.get("obs_retroativo"):
            pendencias.append("Justificativa do retroativo não informada")
        if item.get("retroativo_cadastro_ignorado"):
            pendencias.append("Retroativo sem competência própria no cadastro-base foi zerado nesta prévia; informe somente no mês devido")
        try:
            data_inicio_vinculo = datetime.strptime(item.get("data_inicio"), "%Y-%m-%d").date()
            data_fim_raw = item.get("data_termino") or item.get("data_fim")
            data_fim_vinculo = datetime.strptime(data_fim_raw, "%Y-%m-%d").date() if data_fim_raw else None
            if data_inicio_vinculo > inicio_mes or (data_fim_vinculo and data_fim_vinculo < fim_mes):
                pendencias.append("Vigência parcial na competência; conferir proporcionalidade")
        except (TypeError, ValueError):
            pendencias.append("Datas do vínculo precisam de conferência")
        item["pendencias"] = pendencias
        registros.append(item)
    cpfs = {}
    for item in registros:
        cpf = _normalizar_cpf(item.get("cpf"))
        if cpf:
            cpfs.setdefault(cpf, []).append(item)
    for itens in cpfs.values():
        if len(itens) > 1:
            for item in itens:
                item["pendencias"].append("Mais de um vínculo na competência para o mesmo CPF")
    return registros, inicio_mes, fim_mes, saved_months


def _render_pagamento(modalidade, mes_ref=None):
    mes_ref = mes_ref or request.args.get("mes", date.today().strftime("%Y-%m"))
    try:
        registros, inicio_mes, fim_mes, competencias_salvas = _dados_folha_pagamentos(mes_ref, modalidade)
    except ValueError as exc:
        flash(str(exc), "danger")
        mes_ref = date.today().strftime("%Y-%m")
        registros, inicio_mes, fim_mes, competencias_salvas = _dados_folha_pagamentos(mes_ref, modalidade)
    total_bolsa = sum(float(item.get("valor_bolsa") or 0) for item in registros)
    total_transporte = sum(float(item.get("aux_transporte") or item.get("valor_transporte") or 0) for item in registros)
    total_retroativo = sum(float(item.get("retroativo") or 0) for item in registros)
    pendentes = sum(1 for item in registros if item["pendencias"])
    fechado = any(item.get("pagamento_status") == "FECHADO" for item in registros)
    return render_template(
        "pagamento_estagios.html", modalidade=modalidade, mes_ref=mes_ref, registros=registros,
        total_bolsa=total_bolsa, total_transporte=total_transporte,
        total_retroativo=total_retroativo, pendentes=pendentes,
        inicio_mes=inicio_mes.isoformat(), fim_mes=fim_mes.isoformat(),
        competencias_salvas=competencias_salvas,
        titulo="Pagamento de Estágios" if modalidade == "ESTAGIO" else "Pagamento de Bolsas PROMULTI",
        fechado=fechado,
    )


@main_bp.route("/pagamento/estagios")
def pagamento_estagios():
    if session.get("role") != "ESTAGIO":
        abort(403)
    return _render_pagamento("ESTAGIO")


@main_bp.route("/pagamento/bolsas")
def pagamento_bolsas():
    if session.get("role") != "BOLSA":
        abort(403)
    return _render_pagamento("BOLSA")


def _persistir_competencia_pagamento(modalidade, mes_ref, status):
    registros, _, _, _ = _dados_folha_pagamentos(mes_ref, modalidade)
    if not registros:
        raise ValueError("Não há vínculos elegíveis para esta competência.")
    campos_texto = {"banco", "agencia", "conta", "obs_retroativo", "processo"}
    campos_valor = {"valor_bolsa", "aux_transporte", "retroativo"}
    conn = get_conn()
    try:
        for item in registros:
            contrato_id = int(item["id"])
            existente = conn.execute(
                "SELECT id,status FROM pagamentos WHERE contrato_id=? AND competencia=?",
                (contrato_id, mes_ref),
            ).fetchone()
            if existente and existente["status"] == "FECHADO":
                raise ValueError("A competência já está FECHADA. Somente o Gestor pode reabri-la.")
            valores = {}
            for campo in campos_valor:
                form_field = f"registro_{contrato_id}__{campo}"
                raw = request.form.get(form_field, "0" if campo == "retroativo" else "")
                raw = (raw or "").strip()
                try:
                    value = float(raw.replace(",", ".")) if raw else 0.0
                except ValueError:
                    raise ValueError("Informe valores monetários válidos.")
                if value < 0 or value != value or value == float("inf"):
                    raise ValueError("Os valores devem ser finitos e não negativos.")
                valores[campo] = value
            for campo in campos_texto:
                valores[campo] = request.form.get(f"registro_{contrato_id}__{campo}", "").strip() or None
            if existente:
                conn.execute("""
                    UPDATE pagamentos SET valor_bolsa=?,valor_transporte=?,valor_retroativo=?,
                        obs_retroativo=?,banco=?,agencia=?,conta=?,processo=?,status=?,criado_por=?,
                        data_registro=CURRENT_TIMESTAMP
                    WHERE id=? AND status='PREVIA'
                """, (valores["valor_bolsa"], valores["aux_transporte"], valores["retroativo"],
                      valores["obs_retroativo"], valores["banco"], valores["agencia"], valores["conta"],
                      valores["processo"], status, session.get("display_name") or session.get("username"),
                      existente["id"]))
            else:
                conn.execute("""
                    INSERT INTO pagamentos
                    (contrato_id,competencia,valor_bolsa,valor_transporte,valor_retroativo,
                     obs_retroativo,banco,agencia,conta,processo,status,criado_por)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                """, (contrato_id, mes_ref, valores["valor_bolsa"], valores["aux_transporte"],
                      valores["retroativo"], valores["obs_retroativo"], valores["banco"],
                      valores["agencia"], valores["conta"], valores["processo"], status,
                      session.get("display_name") or session.get("username")))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@main_bp.route("/pagamento/estagios/salvar", methods=["POST"])
def salvar_dados_folha_estagios():
    if session.get("role") != "ESTAGIO":
        abort(403)
    mes_ref = request.form.get("mes", "")
    try:
        _persistir_competencia_pagamento("ESTAGIO", mes_ref, "PREVIA")
        flash("Prévia da competência salva. Os valores ficaram registrados sem alterar o cadastro-base do contrato.", "success")
    except ValueError as exc:
        flash(str(exc), "danger")
    except Exception:
        flash("Não foi possível salvar a prévia. Nenhuma alteração parcial foi mantida.", "danger")
    return redirect(url_for("main.pagamento_estagios", mes=mes_ref))


@main_bp.route("/pagamento/bolsas/salvar", methods=["POST"])
def salvar_dados_folha_bolsas():
    if session.get("role") != "BOLSA":
        abort(403)
    mes_ref = request.form.get("mes", "")
    try:
        _persistir_competencia_pagamento("BOLSA", mes_ref, "PREVIA")
        flash("Prévia da competência salva.", "success")
    except ValueError as exc:
        flash(str(exc), "danger")
    except Exception:
        flash("Não foi possível salvar a prévia.", "danger")
    return redirect(url_for("main.pagamento_bolsas", mes=mes_ref))


@main_bp.route("/pagamento/<modalidade>/fechar", methods=["POST"])
def fechar_competencia_pagamento(modalidade):
    esperado = {"estagios":"ESTAGIO", "bolsas":"BOLSA"}.get(modalidade)
    if not esperado or session.get("role") != esperado:
        abort(403)
    mes_ref = request.form.get("mes", "")
    try:
        _persistir_competencia_pagamento(esperado, mes_ref, "FECHADO")
        flash("Competência fechada e preservada no Histórico de Pagamentos. Ela ficará somente para consulta/exportação.", "success")
    except ValueError as exc:
        flash(str(exc), "danger")
    except Exception:
        flash("Não foi possível fechar a competência. Nenhuma alteração parcial foi mantida.", "danger")
    endpoint = "main.pagamento_estagios" if esperado == "ESTAGIO" else "main.pagamento_bolsas"
    return redirect(url_for(endpoint, mes=mes_ref))


@main_bp.route("/pagamentos/<int:pagamento_id>/reabrir", methods=["POST"])
def reabrir_pagamento(pagamento_id):
    if session.get("role") != "GESTOR":
        abort(403)
    conn = get_conn()
    try:
        row = conn.execute("""
            SELECT p.competencia,ct.modalidade FROM pagamentos p
            JOIN contratos ct ON ct.id=p.contrato_id WHERE p.id=?
        """, (pagamento_id,)).fetchone()
        if not row:
            abort(404)
        conn.execute("UPDATE pagamentos SET status='PREVIA' WHERE id=? AND status='FECHADO'", (pagamento_id,))
        conn.commit()
        flash("Registro reaberto pelo Gestor. A competência poderá ser editada novamente.", "success")
        endpoint = "main.pagamento_estagios" if row["modalidade"] == "ESTAGIO" else "main.pagamento_bolsas"
        return redirect(url_for(endpoint, mes=row["competencia"]))
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _exportar_competencia_pagamento(modalidade, mes_ref):
    registros, _, _, _ = _dados_folha_pagamentos(mes_ref, modalidade)
    if not registros:
        flash("Não há vínculos elegíveis para a competência selecionada.", "warning")
        return None
    if modalidade == "ESTAGIO":
        path = gerar_planilha_pagamento_estagios(registros, mes_ref)
        filename = f"folha_estagios_{mes_ref}.xlsx"
    else:
        path = gerar_planilha_pagamento_bolsas(registros, mes_ref)
        filename = f"folha_bolsas_{mes_ref}.xlsx"
    return send_file(path, as_attachment=True, download_name=filename,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@main_bp.route("/pagamento/estagios/exportar", methods=["POST"])
def exportar_folha_estagios():
    if session.get("role") != "ESTAGIO":
        abort(403)
    if request.form.get("confirmar_conferencia") != "1":
        flash("Confirme a conferência antes de gerar a planilha.", "warning")
        return redirect(url_for("main.pagamento_estagios", mes=request.form.get("mes", "")))
    return _exportar_competencia_pagamento("ESTAGIO", request.form.get("mes", "")) or redirect(url_for("main.pagamento_estagios", mes=request.form.get("mes", "")))


@main_bp.route("/pagamento/bolsas/exportar", methods=["POST"])
def exportar_folha_bolsas():
    if session.get("role") != "BOLSA":
        abort(403)
    if request.form.get("confirmar_conferencia") != "1":
        flash("Confirme a conferência antes de gerar a planilha.", "warning")
        return redirect(url_for("main.pagamento_bolsas", mes=request.form.get("mes", "")))
    return _exportar_competencia_pagamento("BOLSA", request.form.get("mes", "")) or redirect(url_for("main.pagamento_bolsas", mes=request.form.get("mes", "")))


@main_bp.route("/exportar/pagamento/<modalidade>")
def exportar_pagamento(modalidade):
    if modalidade == "ESTAGIO":
        if session.get("role") != "ESTAGIO":
            abort(403)
        return redirect(url_for("main.pagamento_estagios"))
    if modalidade == "BOLSA":
        if session.get("role") != "BOLSA":
            abort(403)
        return redirect(url_for("main.pagamento_bolsas"))
    abort(403)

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
    vaga_id = request.form.get("vaga_id", type=int)
    unidade_id = None
    if not ids:
        flash("Selecione pelo menos um candidato antes de pré-encaminhar.", "warning")
        return redirect(url_for("main.candidatos", vaga_id=vaga_id))
    if not vaga_id:
        flash("Selecione uma vaga com processo seletivo em andamento. Nenhum candidato foi encaminhado.", "danger")
        return redirect(url_for("main.candidatos"))
    conn = get_conn()
    vaga = conn.execute("""SELECT id,unidade_id FROM vagas
        WHERE id=? AND modalidade=? AND status IN ('ABERTA','EM_SELECAO')""",(vaga_id,modalidade)).fetchone()
    if not vaga:
        conn.close()
        flash("A vaga selecionada não está mais disponível. Atualize a página e escolha outra.", "danger")
        return redirect(url_for("main.candidatos"))
    unidade_id = vaga["unidade_id"]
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
    return redirect(url_for("main.candidatos", vaga_id=vaga_id))


@main_bp.route("/encaminhamentos")
def encaminhamentos():
    modalidade = _modalidade_operacional()
    unidade_filtro = request.args.get("uid", type=int)
    status_filtro = request.args.get("status", "PENDENTES").upper()
    if status_filtro not in {"PENDENTES","ENVIADO","EM_ANALISE","TODOS","VAGAS_ABERTAS"}: status_filtro="PENDENTES"
    conn=get_conn()
    departamentos=conn.execute("""SELECT u.id,u.centro,u.nome,u.responsavel_nome,u.responsavel_email,
      COALESCE(ep.pre_encaminhados,0) AS pre_encaminhados,COALESCE(ep.aguardando,0) AS aguardando,
      COALESCE(vg.vagas_abertas,0) AS vagas_abertas,
      COALESCE(ep.pre_encaminhados,0)+COALESCE(ep.aguardando,0) AS pendentes
      FROM unidades u
      LEFT JOIN (SELECT unidade_id,SUM(CASE WHEN status='ENVIADO' THEN 1 ELSE 0 END) AS pre_encaminhados,
        SUM(CASE WHEN status='EM_ANALISE' THEN 1 ELSE 0 END) AS aguardando
        FROM encaminhamentos WHERE modalidade=? GROUP BY unidade_id) ep ON ep.unidade_id=u.id
      LEFT JOIN (SELECT unidade_id,COUNT(*) AS vagas_abertas FROM vagas WHERE modalidade=?
        AND status IN ('ABERTA','EM_SELECAO') GROUP BY unidade_id) vg ON vg.unidade_id=u.id
      WHERE 1=1""" + (" AND u.id=?" if unidade_filtro else "") + " ORDER BY u.centro,u.nome",
      (modalidade,modalidade,unidade_filtro) if unidade_filtro else (modalidade,modalidade)).fetchall()
    cards=[]
    for dpt in departamentos:
        if status_filtro=="ENVIADO" and not dpt["pre_encaminhados"]: continue
        if status_filtro=="EM_ANALISE" and not dpt["aguardando"]: continue
        if status_filtro=="VAGAS_ABERTAS" and not dpt["vagas_abertas"]: continue
        if status_filtro=="PENDENTES" and not dpt["pendentes"]: continue
        if status_filtro=="TODOS" and not (dpt["pendentes"] or dpt["vagas_abertas"]): continue
        clause=" AND e.status IN ('ENVIADO','EM_ANALISE')" if status_filtro in ("PENDENTES","TODOS","VAGAS_ABERTAS") else " AND e.status=?"
        params=[dpt["id"],modalidade]
        if status_filtro in ("ENVIADO","EM_ANALISE"): params.append(status_filtro)
        people=conn.execute("""SELECT e.id AS encaminhamento_id,e.status,e.data_envio,e.data_aguardando_resposta,
          cd.id AS candidato_id,cd.nome,cd.curso,cd.periodo,cd.email,cd.contatos FROM encaminhamentos e
          JOIN candidatos cd ON cd.id=e.candidato_id WHERE e.unidade_id=? AND e.modalidade=?""" + clause +
          " ORDER BY e.data_envio,cd.nome",tuple(params)).fetchall()
        item=dict(dpt); item["candidatos"]=[dict(x) for x in people]; cards.append(item)
    sql="""SELECT e.*,cd.nome AS candidato,cd.cpf,cd.curso,u.nome AS unidade,u.centro,v.descricao AS vaga
      FROM encaminhamentos e JOIN candidatos cd ON cd.id=e.candidato_id JOIN unidades u ON u.id=e.unidade_id
      LEFT JOIN vagas v ON v.id=e.vaga_id WHERE e.modalidade=?"""
    hp=[modalidade]
    if unidade_filtro: sql+=" AND e.unidade_id=?"; hp.append(unidade_filtro)
    if status_filtro in ("ENVIADO","EM_ANALISE"): sql+=" AND e.status=?"; hp.append(status_filtro)
    elif status_filtro=="PENDENTES": sql+=" AND e.status IN ('ENVIADO','EM_ANALISE')"
    historico=conn.execute(sql+" ORDER BY e.data_envio DESC,e.id DESC",tuple(hp)).fetchall()
    conn.close()
    return render_template("encaminhamentos.html",departamentos=cards,historico=historico,modalidade=modalidade,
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

# --- EXCLUSÃO CONTROLADA DE REGISTROS ---

def _snapshot_registros(conn, candidate_ids, contract_ids):
    def rows(table, where, params):
        return [dict(row) for row in conn.execute(f"SELECT * FROM {table} WHERE {where}", params).fetchall()]
    snapshot = {"candidatos": [], "contratos": [], "pagamentos": [], "frequencias": [],
                "avisos_renovacao": [], "encaminhamentos": [], "rejeicoes": [], "convocacoes": []}
    if candidate_ids:
        marks = ",".join("?" for _ in candidate_ids)
        snapshot["candidatos"] = rows("candidatos", f"id IN ({marks})", candidate_ids)
        for table in ("encaminhamentos", "rejeicoes", "convocacoes"):
            snapshot[table] = rows(table, f"candidato_id IN ({marks})", candidate_ids)
    if contract_ids:
        marks = ",".join("?" for _ in contract_ids)
        snapshot["contratos"] = rows("contratos", f"id IN ({marks})", contract_ids)
        for table in ("pagamentos", "frequencias", "avisos_renovacao"):
            snapshot[table] = rows(table, f"contrato_id IN ({marks})", contract_ids)
    return snapshot


def _restore_snapshot(conn, snapshot):
    order = ("candidatos", "contratos", "pagamentos", "frequencias", "avisos_renovacao",
             "encaminhamentos", "rejeicoes", "convocacoes")
    for table in order:
        for record in snapshot.get(table, []):
            columns = list(record.keys())
            marks = ",".join("?" for _ in columns)
            conn.execute(f"INSERT INTO {table} ({','.join(columns)}) VALUES ({marks})",
                         [record[column] for column in columns])


@main_bp.route("/registros/excluir", methods=["POST"])
def excluir_registros():
    role = session.get("role")
    if role not in ("ESTAGIO", "BOLSA", "GESTOR"):
        abort(403)

    modalidade = request.form.get("modalidade", "").upper() if role == "GESTOR" else role
    if modalidade not in ("ESTAGIO", "BOLSA"):
        abort(400)
    tipo = request.form.get("tipo", "")
    destinos = {
        "pessoa": url_for("main.consulta_geral"),
        "candidato": url_for("main.candidatos"),
        "contrato_ativo": url_for("main.contratos", modalidade=modalidade),
        "contrato_encerrado": url_for("main.contratos_encerrados"),
    }
    destino = destinos.get(tipo, url_for("main.dashboard"))
    ids_brutos = request.form.getlist("ids")
    senha_admin = request.form.get("senha_administrador", "")
    if not senha_admin:
        flash("Informe a senha do Administrador Geral para confirmar a exclusão.", "danger")
        return redirect(destino)
    if not ids_brutos or len(ids_brutos) > 500:
        flash("Selecione ao menos um registro (limite de 500 por operação).", "warning")
        return redirect(destino)

    conn = get_conn()
    try:
        admin = conn.execute(
            "SELECT password_hash FROM usuarios_sistema WHERE role='GESTOR'"
        ).fetchone()
        if not admin or not check_password_hash(admin["password_hash"], senha_admin):
            conn.rollback()
            flash("Senha do Administrador Geral incorreta. Nenhum registro foi excluído.", "danger")
            return redirect(destino)

        candidate_ids = []
        contract_ids = []
        if tipo == "pessoa":
            cpfs = sorted({_normalizar_cpf(value) for value in ids_brutos if not value.startswith("id:")})
            cpfs = [value for value in cpfs if len(value) == 11]
            explicit_ids = sorted({int(value[3:]) for value in ids_brutos
                                   if value.startswith("id:") and value[3:].isdigit() and int(value[3:]) > 0})
            if not cpfs and not explicit_ids:
                flash("A seleção não contém CPFs ou registros válidos.", "warning")
                return redirect(destino)
            candidate_ids = []
            if cpfs:
                marks = ",".join("?" for _ in cpfs)
                rows = conn.execute(
                    "SELECT id FROM candidatos WHERE modalidade=? AND "
                    "REPLACE(REPLACE(REPLACE(REPLACE(cpf,'.',''),'-',''),'/',''),' ','') IN (" + marks + ")",
                    (modalidade, *cpfs),
                ).fetchall()
                candidate_ids.extend(int(row["id"]) for row in rows)
            if explicit_ids:
                marks = ",".join("?" for _ in explicit_ids)
                rows = conn.execute(
                    f"SELECT id FROM candidatos WHERE modalidade=? AND id IN ({marks})",
                    (modalidade, *explicit_ids),
                ).fetchall()
                candidate_ids.extend(int(row["id"]) for row in rows)
            candidate_ids = sorted(set(candidate_ids))
            tipo_log = "pessoas_consulta_geral"
        elif tipo == "candidato":
            selected = sorted({int(value) for value in ids_brutos if value.isdigit() and int(value) > 0})
            if not selected:
                flash("Seleção de candidatos inválida.", "warning")
                return redirect(destino)
            marks = ",".join("?" for _ in selected)
            rows = conn.execute(
                f"SELECT id FROM candidatos WHERE modalidade=? AND id IN ({marks})",
                (modalidade, *selected),
            ).fetchall()
            candidate_ids = [int(row["id"]) for row in rows]
            tipo_log = "candidatos"
        elif tipo in ("contrato_ativo", "contrato_encerrado"):
            selected = sorted({int(value) for value in ids_brutos if value.isdigit() and int(value) > 0})
            if not selected:
                flash("Seleção de contratos inválida.", "warning")
                return redirect(destino)
            expected_status = "ATIVO" if tipo == "contrato_ativo" else "ENCERRADO"
            marks = ",".join("?" for _ in selected)
            rows = conn.execute(
                f"SELECT id FROM contratos WHERE modalidade=? AND status=? AND id IN ({marks})",
                (modalidade, expected_status, *selected),
            ).fetchall()
            contract_ids = [int(row["id"]) for row in rows]
            tipo_log = "contratos_ativos" if tipo == "contrato_ativo" else "contratos_encerrados"
        else:
            abort(400)

        if tipo in ("pessoa", "candidato"):
            if not candidate_ids:
                flash("Nenhum registro elegível foi encontrado para exclusão.", "warning")
                return redirect(destino)
            marks = ",".join("?" for _ in candidate_ids)
            linked = conn.execute(
                f"SELECT id FROM contratos WHERE modalidade=? AND candidato_id IN ({marks})",
                (modalidade, *candidate_ids),
            ).fetchall()
            contract_ids = [int(row["id"]) for row in linked]
        elif not contract_ids:
            flash("Nenhum contrato elegível foi encontrado para exclusão.", "warning")
            return redirect(destino)

        snapshot = _snapshot_registros(conn, candidate_ids, contract_ids)
        quantidade = len(candidate_ids) if candidate_ids else len(contract_ids)
        conn.execute(
            """INSERT INTO lixeira_registros
               (usuario_executor, role_executor, modalidade, tipo_registro, quantidade, motivo, payload)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (session.get("display_name") or session.get("username") or "Usuário",
             role, modalidade, tipo_log, quantidade,
             request.form.get("motivo_exclusao", "").strip() or None,
             json.dumps(snapshot, ensure_ascii=False, default=str)),
        )

        # Remove primeiro os dependentes para respeitar as chaves estrangeiras.
        if contract_ids:
            marks = ",".join("?" for _ in contract_ids)
            conn.execute(f"DELETE FROM pagamentos WHERE contrato_id IN ({marks})", contract_ids)
            conn.execute(f"DELETE FROM frequencias WHERE contrato_id IN ({marks})", contract_ids)
            conn.execute(f"DELETE FROM avisos_renovacao WHERE contrato_id IN ({marks})", contract_ids)
            conn.execute(f"DELETE FROM contratos WHERE id IN ({marks})", contract_ids)

        if candidate_ids:
            marks = ",".join("?" for _ in candidate_ids)
            conn.execute(f"DELETE FROM encaminhamentos WHERE candidato_id IN ({marks})", candidate_ids)
            conn.execute(f"DELETE FROM rejeicoes WHERE candidato_id IN ({marks})", candidate_ids)
            conn.execute(f"DELETE FROM convocacoes WHERE candidato_id IN ({marks})", candidate_ids)
            conn.execute(f"DELETE FROM candidatos WHERE id IN ({marks})", candidate_ids)

        quantidade = len(candidate_ids) if candidate_ids else len(contract_ids)
        conn.execute(
            """INSERT INTO logs_exclusao
               (usuario_executor, role_executor, tipo_registro, quantidade_excluida)
               VALUES (?, ?, ?, ?)""",
            (session.get("display_name") or session.get("username") or "Usuário", role, tipo_log, quantidade),
        )
        conn.execute(
            """INSERT INTO logs_auditoria
               (usuario_executor, role_executor, acao, entidade, entidade_id, detalhes)
               VALUES (?, ?, 'EXCLUIR_PARA_LIXEIRA', ?, ?, ?)""",
            (session.get("display_name") or session.get("username") or "Usuário",
             role, tipo_log, ",".join(map(str, candidate_ids or contract_ids)),
             request.form.get("motivo_exclusao", "").strip() or "Exclusão arquivada na lixeira"),
        )
        conn.commit()
        flash(f"Exclusão concluída: {quantidade} registro(s) removido(s).", "success")
    except Exception:
        conn.rollback()
        flash("Não foi possível concluir a exclusão. Nenhum registro foi removido.", "danger")
    finally:
        conn.close()

    return redirect(destino)

@main_bp.route("/lixeira")
def lixeira_registros():
    if session.get("role") != "GESTOR":
        abort(403)
    conn = get_conn()
    itens = conn.execute(
        """SELECT id, ocorrido_em, usuario_executor, role_executor, modalidade,
                  tipo_registro, quantidade, motivo, restaurado_em, restaurado_por
           FROM lixeira_registros ORDER BY id DESC LIMIT 200"""
    ).fetchall()
    conn.close()
    return render_template("lixeira.html", itens=itens)


@main_bp.route("/lixeira/<int:item_id>/restaurar", methods=["POST"])
def restaurar_lixeira(item_id):
    if session.get("role") != "GESTOR":
        abort(403)
    motivo = request.form.get("motivo_restauracao", "").strip()
    if len(motivo) < 8:
        flash("Informe uma justificativa de pelo menos 8 caracteres para restaurar.", "warning")
        return redirect(url_for("main.lixeira_registros"))
    conn = get_conn()
    try:
        item = conn.execute("SELECT * FROM lixeira_registros WHERE id=? AND restaurado_em IS NULL", (item_id,)).fetchone()
        if not item:
            flash("Registro não encontrado ou já restaurado.", "warning")
            return redirect(url_for("main.lixeira_registros"))
        _restore_snapshot(conn, json.loads(item["payload"]))
        executor = session.get("display_name") or session.get("username") or "Gestor"
        conn.execute("UPDATE lixeira_registros SET restaurado_em=CURRENT_TIMESTAMP, restaurado_por=? WHERE id=?", (executor, item_id))
        conn.execute(
            """INSERT INTO logs_auditoria (usuario_executor, role_executor, acao, entidade, entidade_id, detalhes)
               VALUES (?, 'GESTOR', 'RESTAURAR', 'LIXEIRA', ?, ?)""",
            (executor, str(item_id), motivo),
        )
        conn.commit()
        flash("Registros restaurados com sucesso. Confira os vínculos e históricos relacionados.", "success")
    except Exception:
        conn.rollback()
        flash("Não foi possível restaurar. Pode existir conflito com registros atuais; nada foi alterado.", "danger")
    finally:
        conn.close()
    return redirect(url_for("main.lixeira_registros"))




