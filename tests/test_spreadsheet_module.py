from app.utils.spreadsheet_module import normalize_cpf, normalize_header, detect_model, parse_spreadsheet
import csv
import io


def make_csv(rows):
    stream = io.StringIO()
    csv.writer(stream).writerows(rows)
    return stream.getvalue().encode("utf-8-sig")


def test_cpf_keeps_leading_zeroes():
    assert normalize_cpf("123.456.789-0") == "01234567890"
    assert normalize_cpf(1234567890) == "01234567890"


def test_promulti_form_maps_f_timestamp_and_skips_description():
    payload = make_csv([
        ["f", "Endereço de e-mail", "NOME COMPLETO", "CPF", "CURSO"],
        ["Observação", "", "", "", ""],
        ["2026-01-02 10:30:00", "a@b.com", "Pessoa Teste", "01234567890", "Direito"],
    ])
    result = parse_spreadsheet(payload, "PROMULTI_inscricoes.csv")
    assert result["model"] == "promulti_inscricoes"
    assert len(result["records"]) == 1
    assert result["records"][0]["data_inscricao"] == "2026-01-02 10:30:00"
    assert result["records"][0]["cpf"] == "01234567890"


def test_estagio_control_detects_header_after_institutional_rows_and_skips_footer():
    payload = make_csv([
        ["UFPE"], ["PROGEP"], ["DDP"], ["CPC"], ["Controle"], ["Mês: ABRIL/2026"],
        ["Nº", "NOME", "CENTRO", "UNIDADE", "CPF", "INÍCIO", "BOLSA", "AUXÍLIO TRANSPORTE"],
        ["1", "descrição", "", "", "", "", "", ""],
        ["2", "Pessoa", "CIN", "Departamento", "01234567890", "2026-01-01", "400", "100"],
        ["SUBTOTAL", "", "", "", "", "", "", ""],
        ["TOTAL", "", "", "", "", "", "", ""],
    ])
    result = parse_spreadsheet(payload, "Modelo Planilha Controle ESTÁGIOS_Registros Completos.csv")
    assert result["model"] == "estagio_controle"
    assert len(result["records"]) == 1
    assert result["records"][0]["cpf"] == "01234567890"


def test_duplicate_cpf_headers_are_named_by_position():
    assert detect_model("Controle Convocação PROMULTI.xls", "Convocação",
                        ["CÓDIGO DA VAGA", "DESLIGADOS", "CPF", "CONVOCADOS", "CPF"]) == "promulti_convocacoes"


def test_header_normalization():
    assert normalize_header("AUXÍLIO TRANSPORTE") == "auxiliotransporte"
