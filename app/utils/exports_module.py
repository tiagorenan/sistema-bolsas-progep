"""
Módulo de exportação:
  - Planilha de pagamento (Excel) para Estágios e PROMULTI
  - Declaração de vínculo (PDF)
  - Declaração para o orientador (PDF)
"""
import os
import io
import re
from datetime import datetime
from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
from openpyxl.utils import get_column_letter
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import cm
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY

EXPORT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "exports")
os.makedirs(EXPORT_DIR, exist_ok=True)


def _header_style():
    return Font(bold=True, size=11, color="FFFFFF")


def _fill(hex_color):
    return PatternFill("solid", fgColor=hex_color)


def _thin_border():
    s = Side(style="thin")
    return Border(left=s, right=s, top=s, bottom=s)


# ─── EXCEL PAGAMENTO ──────────────────────────────────────────────────

def gerar_planilha_pagamento_estagios(contratos: list, mes_ref: str) -> str:
    """Gera a folha mensal e uma aba auxiliar com pendências de conferência."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Pagamento Estágios"

    ws.merge_cells("A1:N1")
    ws["A1"] = "UNIVERSIDADE FEDERAL DE PERNAMBUCO"
    ws["A1"].font = Font(bold=True, size=12)
    ws["A1"].alignment = Alignment(horizontal="center")

    ws.merge_cells("A2:N2")
    ws["A2"] = "PRÓ-REITORIA DE GESTÃO DE PESSOAS E QUALIDADE DE VIDA"
    ws["A2"].font = Font(bold=True)
    ws["A2"].alignment = Alignment(horizontal="center")

    ws.merge_cells("A3:N3")
    ws["A3"] = "COORDENAÇÃO DE PROVIMENTOS E CONCURSOS"
    ws["A3"].alignment = Alignment(horizontal="center")

    ws.merge_cells("A4:N4")
    ws["A4"] = f"Folha de Pagamento – Programa Institucional de Estágios (Não Obrigatório) | Competência: {mes_ref}"
    ws["A4"].font = Font(bold=True)
    ws["A4"].alignment = Alignment(horizontal="center", wrap_text=True)

    ws.merge_cells("A5:N5")
    ws["A5"] = f"Gerado em: {datetime.now().strftime('%d/%m/%Y %H:%M')} | Registros: {len(contratos)}"
    ws["A5"].alignment = Alignment(horizontal="center")
    ws.append([])

    cols = ["#", "NOME", "CENTRO", "UNIDADE", "CPF", "INÍCIO", "BOLSA",
            "AUX. TRANSPORTE", "BANCO", "AGÊNCIA", "CONTA CORRENTE",
            "RETROATIVO", "OBS. RETROATIVOS", "PROCESSO"]
    ws.append(cols)
    header_row = 7
    for col_idx in range(1, len(cols) + 1):
        cell = ws.cell(row=header_row, column=col_idx)
        cell.font = _header_style()
        cell.fill = _fill("1F497D")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = _thin_border()

    pendencias_rows = []
    for i, ct in enumerate(contratos, 1):
        row = [
            i, ct.get("nome", ""), ct.get("centro", ""), ct.get("unidade", ""),
            ct.get("cpf", ""), ct.get("data_inicio", ""),
            ct.get("valor_bolsa", 0) or 0, ct.get("aux_transporte", 0) or 0,
            ct.get("banco", ""), ct.get("agencia", ""), ct.get("conta", ""),
            ct.get("retroativo", 0) or 0, ct.get("obs_retroativo", ""),
            ct.get("processo", ""),
        ]
        ws.append(row)
        dr = ws.max_row
        for col_idx in range(1, len(cols) + 1):
            cell = ws.cell(row=dr, column=col_idx)
            cell.border = _thin_border()
            if i % 2 == 0:
                cell.fill = _fill("DCE6F1")
        for col_idx in (7, 8, 12):
            ws.cell(row=dr, column=col_idx).number_format = '"R$" #,##0.00'
        cpf_digits = re.sub(r"\D", "", str(ct.get("cpf", "")))
        if len(cpf_digits) == 11:
            ws.cell(row=dr, column=5).value = f"{cpf_digits[:3]}.{cpf_digits[3:6]}.{cpf_digits[6:9]}-{cpf_digits[9:]}"
        if ct.get("pendencias"):
            pendencias_rows.append([
                ct.get("nome", ""), ct.get("cpf", ""), ct.get("centro", ""),
                ct.get("unidade", ""), "; ".join(ct["pendencias"]),
            ])

    widths = [5, 30, 20, 25, 16, 12, 14, 17, 18, 12, 18, 14, 32, 20]
    for i, width in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.freeze_panes = "A8"
    ws.auto_filter.ref = f"A7:N{ws.max_row}"
    ws.sheet_view.showGridLines = False
    ws.row_dimensions[7].height = 34

    audit = wb.create_sheet("Conferência")
    audit.merge_cells("A1:E1")
    audit["A1"] = f"Pendências de conferência – Estágios – {mes_ref}"
    audit["A1"].font = Font(bold=True, size=12)
    audit["A1"].alignment = Alignment(horizontal="center")
    audit_headers = ["NOME", "CPF", "CENTRO", "UNIDADE", "PENDÊNCIAS"]
    for ci, value in enumerate(audit_headers, 1):
        cell = audit.cell(row=3, column=ci, value=value)
        cell.font = _header_style()
        cell.fill = _fill("9C0006")
        cell.alignment = Alignment(horizontal="center", wrap_text=True)
        cell.border = _thin_border()
    for ri, row in enumerate(pendencias_rows, 4):
        for ci, value in enumerate(row, 1):
            cell = audit.cell(row=ri, column=ci, value=value)
            cell.border = _thin_border()
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    for col, width in zip("ABCDE", [30, 18, 18, 26, 70]):
        audit.column_dimensions[col].width = width
    audit.freeze_panes = "A4"
    audit.auto_filter.ref = f"A3:E{max(3, audit.max_row)}"
    audit.sheet_view.showGridLines = False
    if not pendencias_rows:
        audit["A4"] = "Nenhuma pendência identificada automaticamente."

    fname = f"pagamento_estagios_{mes_ref}.xlsx"
    path = os.path.join(EXPORT_DIR, fname)
    wb.save(path)
    return path


def gerar_planilha_pagamento_bolsas(contratos: list, mes_ref: str) -> str:
    wb = Workbook()
    ws = wb.active
    ws.title = "PROMULTI"

    ws.merge_cells("A1:O1")
    ws["A1"] = "UNIVERSIDADE FEDERAL DE PERNAMBUCO – PROGEP"
    ws["A1"].font = Font(bold=True, size=12)
    ws["A1"].alignment = Alignment(horizontal="center")

    ws.merge_cells("A2:O2")
    ws["A2"] = f"Folha de Pagamento PROMULTI | Mês: {mes_ref.upper()}"
    ws["A2"].font = Font(bold=True)
    ws["A2"].alignment = Alignment(horizontal="center")
    ws.append([])

    cols = ["#", "NOME", "CPF", "TIPO BOLSA", "VALOR A PAGAR", "BANCO",
            "AGÊNCIA", "CONTA CORRENTE", "RETROATIVO", "PRAZO LIMITE",
            "TÉRMINO", "MOTIVO TÉRMINO", "OBS. RETROATIVOS",
            "FREQUÊNCIA", "OFÍCIO FREQ."]
    ws.append(cols)
    hr = ws.max_row
    for ci, _ in enumerate(cols, 1):
        cell = ws.cell(row=hr, column=ci)
        cell.font = _header_style()
        cell.fill = _fill("375623")
        cell.alignment = Alignment(horizontal="center", wrap_text=True)
        cell.border = _thin_border()

    for i, ct in enumerate(contratos, 1):
        row = [
            i,
            ct.get("nome", ""),
            ct.get("cpf", ""),
            ct.get("tipo_bolsa", ""),
            ct.get("valor_bolsa", 0),
            ct.get("banco", ""),
            ct.get("agencia", ""),
            ct.get("conta", ""),
            ct.get("retroativo", 0),
            ct.get("data_fim", ""),
            ct.get("data_termino", ""),
            ct.get("motivo_termino", ""),
            ct.get("obs_retroativo", ""),
            ct.get("status_freq", "NÃO ENVIOU"),
            ct.get("oficio", ""),
        ]
        ws.append(row)
        dr = ws.max_row
        for ci in range(1, len(cols) + 1):
            ws.cell(row=dr, column=ci).border = _thin_border()
            if i % 2 == 0:
                ws.cell(row=dr, column=ci).fill = _fill("EBF1DE")

    widths = [5, 30, 16, 18, 14, 8, 10, 16, 12, 14, 12, 20, 30, 14, 14]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w

    fname = f"pagamento_promulti_{mes_ref.replace('/', '_')}.xlsx"
    path = os.path.join(EXPORT_DIR, fname)
    wb.save(path)
    return path


# ─── PDF DECLARAÇÕES ──────────────────────────────────────────────────

def _base_doc(path: str):
    return SimpleDocTemplate(
        path, pagesize=A4,
        rightMargin=2.5*cm, leftMargin=2.5*cm,
        topMargin=2*cm, bottomMargin=2*cm
    )


def _styles():
    s = getSampleStyleSheet()
    s.add(ParagraphStyle("Centralizado", parent=s["Normal"],
                         alignment=TA_CENTER, fontSize=11))
    s.add(ParagraphStyle("Justificado", parent=s["Normal"],
                         alignment=TA_JUSTIFY, fontSize=11, leading=18))
    s.add(ParagraphStyle("Titulo", parent=s["Normal"],
                         alignment=TA_CENTER, fontSize=14, spaceAfter=12,
                         fontName="Helvetica-Bold"))
    return s


def gerar_declaracao_vinculo(dados: dict) -> str:
    """
    dados: nome, cpf, curso, unidade, centro, data_inicio, data_fim, valor_bolsa,
           modalidade ('ESTAGIO' ou 'BOLSA'), tipo_bolsa
    """
    nome = dados.get("nome", "").upper()
    cpf  = dados.get("cpf", "")
    curso = dados.get("curso", "")
    unidade = dados.get("unidade", "")
    centro  = dados.get("centro", "")
    inicio  = dados.get("data_inicio", "")
    fim     = dados.get("data_fim", "")
    valor   = dados.get("valor_bolsa", 0)
    modalidade = dados.get("modalidade", "ESTAGIO")
    tipo_bolsa = dados.get("tipo_bolsa", "")
    hoje = datetime.today().strftime("%d de %B de %Y")

    fname = f"declaracao_vinculo_{cpf}_{datetime.today().strftime('%Y%m%d')}.pdf"
    path = os.path.join(EXPORT_DIR, fname)
    doc = _base_doc(path)
    S = _styles()
    story = []

    story.append(Paragraph("UNIVERSIDADE FEDERAL DE PERNAMBUCO", S["Titulo"]))
    story.append(Paragraph("PRÓ-REITORIA DE GESTÃO DE PESSOAS E QUALIDADE DE VIDA", S["Centralizado"]))
    story.append(Paragraph("COORDENAÇÃO DE PROVIMENTOS E CONCURSOS", S["Centralizado"]))
    story.append(Spacer(1, 1*cm))

    prog = "Programa Institucional de Estágios Não Obrigatórios" if modalidade == "ESTAGIO" else f"Programa PROMULTI ({tipo_bolsa})"
    story.append(Paragraph("DECLARAÇÃO DE VÍNCULO", S["Titulo"]))
    story.append(Spacer(1, 0.5*cm))

    texto = (
        f"Declaramos para os devidos fins que <b>{nome}</b>, inscrito(a) no CPF sob o n.º <b>{cpf}</b>, "
        f"discente do curso de <b>{curso}</b>, possui vínculo ativo com a UFPE na condição de "
        f"{'estagiário(a)' if modalidade == 'ESTAGIO' else 'bolsista'} no <b>{prog}</b>, "
        f"lotado(a) na unidade <b>{unidade}</b> – <b>{centro}</b>, "
        f"com vigência de <b>{inicio}</b> a <b>{fim or 'em aberto'}</b>, "
        f"percebendo {'bolsa' if modalidade == 'BOLSA' else 'auxílio'} no valor de <b>R$ {valor:.2f}</b> mensais."
    )
    story.append(Paragraph(texto, S["Justificado"]))
    story.append(Spacer(1, 0.5*cm))
    story.append(Paragraph(
        "Esta declaração é emitida a pedido do(a) interessado(a) para os fins que se fizerem necessários.",
        S["Justificado"]
    ))
    story.append(Spacer(1, 1.5*cm))
    story.append(Paragraph(f"Recife, {hoje}.", S["Centralizado"]))
    story.append(Spacer(1, 2*cm))
    story.append(Paragraph("_____________________________________________", S["Centralizado"]))
    story.append(Paragraph("Coordenação de Provimentos e Concursos – PROGEP/UFPE", S["Centralizado"]))

    doc.build(story)
    return path


def gerar_declaracao_orientador(dados: dict) -> str:
    nome    = dados.get("nome", "").upper()
    cpf     = dados.get("cpf", "")
    curso   = dados.get("curso", "")
    unidade = dados.get("unidade", "")
    centro  = dados.get("centro", "")
    inicio  = dados.get("data_inicio", "")
    fim     = dados.get("data_fim", "")
    modalidade = dados.get("modalidade", "ESTAGIO")
    hoje = datetime.today().strftime("%d de %B de %Y")

    fname = f"declaracao_orientador_{cpf}_{datetime.today().strftime('%Y%m%d')}.pdf"
    path = os.path.join(EXPORT_DIR, fname)
    doc = _base_doc(path)
    S = _styles()
    story = []

    story.append(Paragraph("UNIVERSIDADE FEDERAL DE PERNAMBUCO", S["Titulo"]))
    story.append(Paragraph("PRÓ-REITORIA DE GESTÃO DE PESSOAS E QUALIDADE DE VIDA", S["Centralizado"]))
    story.append(Spacer(1, 1*cm))
    story.append(Paragraph("DECLARAÇÃO PARA O(A) ORIENTADOR(A)", S["Titulo"]))
    story.append(Spacer(1, 0.5*cm))

    ativ = "estágio não obrigatório" if modalidade == "ESTAGIO" else "bolsa PROMULTI"
    texto = (
        f"Declaramos que o(a) discente <b>{nome}</b>, CPF <b>{cpf}</b>, "
        f"regularmente matriculado(a) no curso de <b>{curso}</b>, "
        f"está realizando <b>{ativ}</b> na unidade <b>{unidade}</b> – <b>{centro}</b>, "
        f"no período de <b>{inicio}</b> a <b>{fim or 'a definir'}</b>."
    )
    story.append(Paragraph(texto, S["Justificado"]))
    story.append(Spacer(1, 0.5*cm))
    story.append(Paragraph(
        "Solicitamos ao(à) Orientador(a) Acadêmico(a) o acompanhamento e a validação das atividades desenvolvidas "
        "no referido programa, conforme normativa institucional vigente.",
        S["Justificado"]
    ))
    story.append(Spacer(1, 2*cm))
    story.append(Paragraph(f"Recife, {hoje}.", S["Centralizado"]))
    story.append(Spacer(1, 2*cm))
    story.append(Paragraph("_____________________________________________", S["Centralizado"]))
    story.append(Paragraph("Coordenação de Provimentos e Concursos – PROGEP/UFPE", S["Centralizado"]))

    doc.build(story)
    return path