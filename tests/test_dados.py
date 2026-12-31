"""Camada de dados (DuckDB sobre Parquet): totais conferidos com o PostgreSQL de produção."""
import duckdb
import pytest

import dados


def test_totais_de_2024_batem_com_o_postgres():
    # 2024 já não é revisado pelo DATASUS (conferido no TabNet em 31/12/2026); a carga inteira é conferida na avaliação
    q, v = (dados.consultar(f"SELECT ROUND(SUM(total), 2) AS t FROM {t} WHERE ano = '2024'")["t"].iloc[0] for t in ("aih_qtd", "aih_vl"))
    assert (q, v) == (466_288_815, 23_671_426_406.63)


def test_todo_municipio_do_sih_tem_uf():
    sem_uf = dados.consultar("""SELECT DISTINCT q.cod_municipio FROM aih_qtd q
                                LEFT JOIN municipios m USING (cod_municipio) WHERE m.uf_sigla IS NULL""")
    assert sem_uf.empty


def test_quantidade_e_valor_tem_os_mesmos_meses_sem_buracos():
    q, v = (dados.consultar(f"SELECT DISTINCT ano, mes FROM {t}") for t in ("aih_qtd", "aih_vl"))
    meses = sorted(int(a) * 12 + dados.month_to_num(m) for a, m in q.itertuples(index=False))
    assert set(q.itertuples(index=False, name=None)) == set(v.itertuples(index=False, name=None))
    assert meses == list(range(2024 * 12 + 1, 2024 * 12 + 1 + len(meses)))


def test_carga_por_semestre_traz_tudo_e_aceita_recorte_vazio():
    anos, meses, _ = dados.load_filter_options()
    df = dados.load_consolidated_data(tuple(anos), tuple(meses), (), ())
    total = dados.consultar("SELECT COUNT(*) AS n, SUM(total) AS t FROM aih_qtd").iloc[0]
    assert len(df) == total["n"] and df["total_qtd"].sum() == total["t"]
    assert dados.load_consolidated_data(("2023",), ("Jan",), (), ()).empty


def test_recorte_consolidado_e_delta():
    df = dados.load_consolidated_data(("2026",), ("Jan",), ("53",), ())
    assert df["uf_sigla"].unique().tolist() == ["DF"]
    assert dados.previous_period("2026", "Jan") == ("2025", "Dez")
    qtd, vl = dados.get_period_totals("2025", "Dez", ("53",), ())
    assert qtd > 0 and vl > 0


def test_banco_e_somente_leitura():
    with pytest.raises(duckdb.Error):
        dados.consultar("CREATE TABLE invasor (x INTEGER)")


def test_aviso_so_aparece_quando_o_recorte_tem_os_meses_mais_recentes(monkeypatch):
    todos = dados.pd.DataFrame({"ano": ["2025", "2026", "2025", "2025"], "mes": ["Dez", "Jan", "Nov", "Jan"]})
    monkeypatch.setattr(dados, "consultar", lambda sql: todos)
    assert "Dez/2025 e Jan/2026" in dados.aviso_meses_recentes(("2025", "2026"), ("Jan", "Nov", "Dez"))
    assert "incompletos: Jan/2026." in dados.aviso_meses_recentes(("2026",), ("Jan",))
    assert dados.aviso_meses_recentes(("2025",), ("Jan", "Nov")) is None
