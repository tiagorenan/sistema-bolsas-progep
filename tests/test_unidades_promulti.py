import sqlite3
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.data.unidades_promulti import UNIDADES_PROMULTI, seed_unidades_promulti


def test_catalog_has_expected_centers_and_preserves_exact_names():
    assert {"BC", "CAA", "CAC", "CAP", "CAV", "CB", "CCEN", "CCJ", "CCM",
            "CCS", "CCSA", "CE", "CFCH", "CTG", "EDITORA", "GR", "HC",
            "PROAD", "PROAES", "PROEXT", "PROGEPE", "PROGRAD", "PROPESQI",
            "PROPG", "PROPLAN", "SINFRA", "SSI", "SUPERCOM", "SUPERCULT"} == set(UNIDADES_PROMULTI)
    assert "DIVISÃO DE ACERVOS E ATENDIMENTO AO PÚBLICO" in UNIDADES_PROMULTI["BC"]
    assert "COORDENACAO DA GRADUACAO EM DESIGN (BACHARELADO)" in UNIDADES_PROMULTI["CAC"]


def test_seed_is_idempotent_and_does_not_override_existing_ceilings():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("""CREATE TABLE unidades (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        centro TEXT NOT NULL, nome TEXT NOT NULL,
        teto_estagios INTEGER DEFAULT 0, teto_bolsas INTEGER DEFAULT 0,
        UNIQUE(centro, nome)
    )""")
    conn.execute("INSERT INTO unidades (centro,nome,teto_estagios,teto_bolsas) VALUES (?,?,?,?)",
                 ("BC", "DIVISÃO DE ACERVOS E ATENDIMENTO AO PÚBLICO", 4, 7))
    conn.commit()

    first = seed_unidades_promulti(conn)
    count_after_first = conn.execute("SELECT COUNT(*) FROM unidades").fetchone()[0]
    second = seed_unidades_promulti(conn)
    count_after_second = conn.execute("SELECT COUNT(*) FROM unidades").fetchone()[0]
    existing = conn.execute("SELECT teto_estagios,teto_bolsas FROM unidades WHERE centro='BC'").fetchone()

    assert first > 0
    assert second == 0
    assert count_after_first == count_after_second
    assert tuple(existing) == (4, 7)
