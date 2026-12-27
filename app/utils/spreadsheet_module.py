"""Leitura e normalização dos sete modelos de planilhas UFPE/PROGEP.

Este módulo não grava dados no banco: primeiro transforma arquivos heterogêneos
em registros normalizados e diagnósticos para uma etapa de validação/importação.
"""
from __future__ import annotations

import csv
import io
import re
import unicodedata
from datetime import date, datetime
from pathlib import Path

MONTH_COLUMN = re.compile(
    r"^(frequencia|of freq|oficio freq|of freq)\\s+([a-z]{3,9})[ /-]+(\\d{4})$",
    re.IGNORECASE,
)
FOOTER_MARKERS = ("subtotal", "total", "declaração", "declaracao", "execução", "execucao")

MODEL_HINTS = {
    "estagio_inscricoes": ("inscricoes", "forms", "respostas ao formulario 1"),
    "estagio_controle": ("controle estagios", "registros completos"),
    "estagio_pagamento": ("pagamento estagios", "registros filtrados"),
    "promulti_inscricoes": ("promulti", "respostas ao formulario 1"),
    "promulti_convocacoes": ("convocacao", "convocações", "convocacoes"),
    "promulti_controle": ("controle bolsas promulti", "promulti -"),
    "promulti_pagamento": ("pagamento bolsas promulti", "promulti -"),
}

ALIASES = {
    "nome": {"nome", "nomecompleto", "nomedoestudante", "nomedocandidato"},
    "cpf": {"cpf", "numerodocpf"},
    "data_inscricao": {"carimbodedatahora", "carimbodedataehora", "timestamp", "f"},
    "curso": {"curso"},
    "periodo": {"periodo"},
    "email": {"enderecoemail", "emailparacontatoprincipal", "email"},
    "contatos": {"contatos", "outroscontatos"},
    "centro": {"centro"},
    "unidade": {"unidade", "unidadedepartamento", "unidadedelotacao"},
    "data_inicio": {"inicio"},
    "valor_bolsa": {"bolsa", "valोरapagar", "valorapagar"},
    "aux_transporte": {"auxiliotransporte"},
    "banco": {"banco"},
    "agencia": {"agencia"},
    "conta": {"contacorrente"},
    "processo": {"processo"},
    "retroativo": {"retroativo", "retroativomarco"},
    "obs_retroativo": {"observacaoretroativos", "observacoesretroativos"},
}

def normalize_header(value) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return "".join(ch for ch in text.lower() if ch.isalnum())

def normalize_cpf(value) -> str:
    """Retorna CPF com 11 dígitos, preservando/completando zeros à esquerda."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    digits = "".join(ch for ch in str(value).split(".")[0] if ch.isdigit())
    return digits.zfill(11) if 1 <= len(digits) <= 11 else digits

def _cell(value):
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    return str(value).strip()

def _is_footer(row):
    joined = " ".join(_cell(v).lower() for v in row if v is not None)
    return any(marker in joined for marker in FOOTER_MARKERS)

def detect_model(filename="", sheet_name="", headers=()):
    haystack = normalize_header(" ".join([filename, sheet_name, *map(str, headers)]))
    if "convocacao" in haystack and "cpf" in haystack:
        return "promulti_convocacoes"
    if "promulti" in haystack:
        if "frequencia" in haystack or "tipodabolsa" in haystack:
            return "promulti_controle" if "prazo" in haystack else "promulti_pagamento"
        return "promulti_inscricoes"
    if "respostasaoformulario1" in haystack or "carimbodedatahora" in haystack:
        return "estagio_inscricoes"
    if "auxiliotransporte" in haystack or "registroscompletos" in haystack:
        return "estagio_controle"
    if "registrosfiltrados" in haystack or "pagamentoestagios" in haystack:
        return "estagio_pagamento"
    return "desconhecido"

def _open_rows(file_bytes: bytes, filename: str, sheet_name=None):
    suffix = Path(filename).suffix.lower()
    if suffix == ".csv":
        decoded = file_bytes.decode("utf-8-sig", errors="replace")
        try:
            dialect = csv.Sniffer().sniff(decoded[:4096], delimiters=";,\\t")
        except csv.Error:
            dialect = csv.excel
        return list(csv.reader(io.StringIO(decoded), dialect=dialect)), sheet_name or ""
    if suffix == ".xlsx":
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
        selected = sheet_name if sheet_name in wb.sheetnames else wb.sheetnames[0]
        return [list(row) for row in wb[selected].iter_rows(values_only=True)], selected
    if suffix == ".xls":
        import xlrd
        book = xlrd.open_workbook(file_contents=file_bytes)
        selected = sheet_name if sheet_name in book.sheet_names() else book.sheet_names()[0]
        sh = book.sheet_by_name(selected)
        return [sh.row_values(i) for i in range(sh.nrows)], selected
    raise ValueError("Formato não suportado. Envie CSV, XLS ou XLSX.")

def _header_index(rows, filename, sheet_name):
    # Os modelos de controle de Estágio têm cabeçalho institucional nas seis
    # primeiras linhas; nos demais, o cabeçalho costuma estar na primeira.
    if "estagios" in normalize_header(filename) and any(
        "auxiliotransporte" in normalize_header(v) for row in rows[:10] for v in row
    ):
        for idx, row in enumerate(rows[:15]):
            normalized = {normalize_header(v) for v in row}
            if "nome" in normalized and "cpf" in normalized and "inicio" in normalized:
                return idx
    for idx, row in enumerate(rows[:12]):
        normalized = [normalize_header(v) for v in row]
        if "cpf" in normalized and any(v in normalized for v in ("nome", "nomecompleto", "desligados")):
            return idx
        if "f" in normalized and "nomecompleto" in normalized:
            return idx
    raise ValueError("Não foi possível localizar a linha de cabeçalho.")

def parse_spreadsheet(file_bytes: bytes, filename: str, sheet_name=None) -> dict:
    """Lê um dos sete modelos e devolve modelo, colunas, registros e avisos."""
    rows, actual_sheet = _open_rows(file_bytes, filename, sheet_name)
    if not rows:
        raise ValueError("A planilha está vazia.")
    header_idx = _header_index(rows, filename, actual_sheet)
    headers = [_cell(v) for v in rows[header_idx]]
    model = detect_model(filename, actual_sheet, headers)
    normalized_headers = [normalize_header(v) for v in headers]

    # A convocação PROMULTI possui dois CPFs: desligado (H) e convocado (M).
    cpf_positions = [i for i, h in enumerate(normalized_headers) if h == "cpf"]
    if model == "promulti_convocacoes" and len(cpf_positions) >= 2:
        normalized_headers[cpf_positions[0]] = "cpf_desligado"
        normalized_headers[cpf_positions[1]] = "cpf_convocado"

    records, warnings = [], []
    for row_number, row in enumerate(rows[header_idx + 1:], start=header_idx + 2):
        values = list(row) + [None] * max(0, len(headers) - len(row))
        if not any(_cell(v) for v in values[:len(headers)]):
            continue
        if _is_footer(values):
            continue
        # Linha de ajuda/descrição logo após o cabeçalho: não é registro.
        if row_number == header_idx + 3:
            first = _cell(values[0]).strip()
            if first in {"1", "23"} or first.lower().startswith(("ex:", "exemplo", "descrição", "descricao")):
                continue
        record = {}
        for idx, key in enumerate(normalized_headers):
            if not key:
                continue
            value = values[idx] if idx < len(values) else None
            if key in {"cpf", "cpf_desligado", "cpf_convocado"}:
                value = normalize_cpf(value)
            if key == "f" and model == "promulti_inscricoes":
                key = "data_inscricao"
            record[key] = _cell(value)
        # Colunas mensais variáveis são preservadas com seus nomes normalizados.
        record["__linha_origem__"] = row_number
        records.append(record)

    if not records:
        warnings.append("Nenhum registro de dados foi encontrado após remover descrições e rodapés.")
    return {
        "model": model,
        "sheet": actual_sheet,
        "header_row": header_idx + 1,
        "columns": normalized_headers,
        "records": records,
        "monthly_columns": [h for h in normalized_headers if h.startswith(("frequencia", "offreq"))],
        "warnings": warnings,
    }
