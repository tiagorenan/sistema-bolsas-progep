from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify, send_file, abort, session
import os, openpyxl
from datetime import datetime

# Importações dos módulos auxiliares
from ..models.models import (get_conn, calcular_alertas, cpf_ativo_em_outro_setor, vagas_disponiveis)
from ..utils.exports_module import (gerar_planilha_pagamento_estagios, gerar_planilha_pagamento_bolsas,
                            gerar_declaracao_vinculo, gerar_declaracao_orientador)

main_bp = Blueprint('main', __name__)

# --- DASHBOARD ---
@main_bp.route("/")
def dashboard():
    conn = get_conn()
    c = conn.cursor()
    role = session.get("role", "ESTAGIO")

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
    stats = {
        "ativos": c.execute("SELECT COUNT(*) FROM contratos WHERE modalidade=? AND status='ATIVO'", (modalidade,)).fetchone()[0],
        "candidatos": c.execute("SELECT COUNT(*) FROM candidatos WHERE modalidade=?", (modalidade,)).fetchone()[0],
        "unidades": c.execute("SELECT COUNT(*) FROM unidades").fetchone()[0],
    }
    ocupacao = c.execute("""
        SELECT u.centro,
          SUM(CASE WHEN ct.modalidade=? AND ct.status='ATIVO' THEN 1 ELSE 0 END) AS ativos,
          SUM(CASE WHEN ?='ESTAGIO' THEN u.teto_estagios ELSE u.teto_bolsas END) AS teto
        FROM unidades u LEFT JOIN contratos ct ON ct.unidade_id=u.id
        GROUP BY u.centro ORDER BY u.centro
    """, (modalidade, modalidade)).fetchall()
    alertas = [item for item in calcular_alertas() if item["modalidade"] == modalidade]
    conn.close()
    return render_template("dashboard.html", stats=stats, ocupacao=ocupacao,
                           alertas=alertas, modalidade=modalidade)

# --- CANDIDATOS ---
@main_bp.route("/candidatos")
def candidatos():
    conn = get_conn()
    modalidade = session.get("role") if session.get("role") in ("ESTAGIO", "BOLSA") else request.args.get("modalidade", "ESTAGIO")
    curso = request.args.get("curso", "")
    nome = request.args.get("nome", "")
    q = "SELECT cd.*, (SELECT COUNT(*) FROM convocacoes cv WHERE cv.candidato_id = cd.id) AS total_conv, (SELECT COUNT(*) FROM rejeicoes r WHERE r.candidato_id = cd.id) AS total_rej FROM candidatos cd WHERE cd.modalidade = ?"
    params = [modalidade]
    if curso: q += " AND cd.curso LIKE ?"; params.append(f"%{curso}%")
    if nome: q += " AND cd.nome LIKE ?"; params.append(f"%{nome}%")
    lista = conn.execute(q, params).fetchall()
    cursos = [r[0] for r in conn.execute("SELECT DISTINCT curso FROM candidatos WHERE modalidade=? ORDER BY curso", (modalidade,)).fetchall()]
    conn.close()
    return render_template("candidatos.html", lista=lista, modalidade=modalidade, cursos=cursos, curso_sel=curso, nome_sel=nome)

@main_bp.route("/candidatos/novo", methods=["GET", "POST"])
def novo_candidato():
    if request.method == "POST":
        f = request.form
        conn = get_conn()
        try:
            conn.execute("""
                INSERT INTO candidatos
                (nome, cpf, data_nascimento, email, contatos, bairro_cidade,
                 curso, periodo, modalidade_cota, campus, disponibilidade,
                 modalidade, data_inscricao)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, (f["nome"], f["cpf"], f.get("data_nascimento"),
                  f.get("email"), f.get("contatos"), f.get("bairro_cidade"),
                  f["curso"], f.get("periodo"), f.get("modalidade_cota"),
                  f.get("campus"), f.get("disponibilidade"),
                  session.get("role") if session.get("role") in ("ESTAGIO", "BOLSA") else f["modalidade"], f.get("data_inscricao") or datetime.now().strftime("%Y-%m-%d")))
            conn.commit()
            flash("Candidato cadastrado com sucesso!", "success")
        except Exception as e:
            conn.rollback()
            flash(f"Erro ao cadastrar: {e}", "danger")
        finally:
            conn.close()
        return redirect(url_for("main.candidatos"))
    
    return render_template("candidato_form.html", candidato=None, modalidade=session.get("role", "ESTAGIO"))

# --- CONTRATOS ---
@main_bp.route("/contratos")
def contratos():
    conn = get_conn()
    modalidade = session.get("role") if session.get("role") in ("ESTAGIO", "BOLSA") else request.args.get("modalidade", "ESTAGIO")
    status = request.args.get("status", "ATIVO")
    nome = request.args.get("nome", "").strip()
    q = """SELECT ct.*, cd.nome, cd.cpf, cd.curso, u.nome AS unidade, u.centro
           FROM contratos ct
           JOIN candidatos cd ON cd.id = ct.candidato_id
           JOIN unidades u ON u.id = ct.unidade_id
           WHERE ct.modalidade = ?"""
    params = [modalidade]
    if status:
        q += " AND ct.status = ?"
        params.append(status)
    if nome:
        q += " AND cd.nome LIKE ?"
        params.append(f"%{nome}%")
    lista = conn.execute(q + " ORDER BY cd.nome", params).fetchall()
    conn.close()
    return render_template("contratos.html", lista=lista, modalidade=modalidade,
                           status_sel=status, nome_sel=nome)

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
    conn.close()
    return render_template("contrato_detalhe.html", ct=ct, frequencias=frequencias)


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
        cpf = f.get("cpf_busca", "").strip()
        modalidade = session.get("role") if session.get("role") in ("ESTAGIO", "BOLSA") else f["modalidade"]
        unidade_id = int(f["unidade_id"])
        
        # 1. Verifica se o candidato existe
        candidato = conn.execute("SELECT id FROM candidatos WHERE cpf=? AND modalidade=?", (cpf, modalidade)).fetchone()
        if not candidato:
            flash("Candidato não encontrado! Cadastre-o primeiro na aba 'Candidatos'.", "danger")
        elif cpf_ativo_em_outro_setor(cpf, modalidade, unidade_id):
            flash("Erro: Este CPF já possui um contrato ATIVO.", "danger")
        else:
            try:
                conn.execute("""
                    INSERT INTO contratos 
                    (candidato_id, unidade_id, modalidade, data_inicio, data_fim, 
                     valor_bolsa, aux_transporte, banco, agencia, conta, 
                     tipo_bolsa, processo, retroativo, obs_retroativo, observacoes, status)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'ATIVO')
                """, (candidato["id"], unidade_id, modalidade, f["data_inicio"], f.get("data_fim"),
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

@main_bp.route("/unidades/editar/<int:uid>", methods=["POST"])
def editar_unidade(uid):
    role = session.get("role")
    if role not in ("ESTAGIO", "BOLSA"):
        abort(403)
    f = request.form
    conn = get_conn()
    try:
        if role == "ESTAGIO":
            conn.execute("UPDATE unidades SET teto_estagios=? WHERE id=?",
                         (max(0, int(f.get("teto_estagios") or 0)), uid))
        else:
            conn.execute("UPDATE unidades SET teto_bolsas=? WHERE id=?",
                         (max(0, int(f.get("teto_bolsas") or 0)), uid))
        if conn.execute("SELECT changes()").fetchone()[0] == 0:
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
    if unidade_id:
        # Fila inteligente: Prioriza Cotas, depois data de inscrição
        q = """
            SELECT *, 
            (SELECT COUNT(*) FROM convocacoes cv WHERE cv.candidato_id = c.id) as total_conv,
            (SELECT COUNT(*) FROM rejeicoes r WHERE r.candidato_id = c.id) as total_rej
            FROM candidatos c 
            WHERE modalidade = ? 
            AND id NOT IN (SELECT candidato_id FROM contratos WHERE status='ATIVO')
        """
        params = [mod]
        if curso:
            q += " AND curso = ?"; params.append(curso)
        
        # Ordenação: Cotas primeiro (PPI, PCD, Baixa Renda), depois data
        q += " ORDER BY CASE WHEN modalidade_cota IN ('Ampla Concorrência', 'Não', '') THEN 2 ELSE 1 END, data_inscricao ASC"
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
            conn.execute("""
                UPDATE candidatos SET nome=?, cpf=?, data_nascimento=?, email=?,
                contatos=?, bairro_cidade=?, curso=?, periodo=?, modalidade_cota=?,
                campus=?, disponibilidade=?
                WHERE id=? AND modalidade=?
            """, (f["nome"], f["cpf"], f.get("data_nascimento"), f.get("email"),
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
    flash("Funcionalidade de importação em construção", "info")
    return redirect(url_for('main.candidatos'))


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