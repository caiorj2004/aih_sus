"""Extração: robô contra um TabNet local, staging e carga. O resultado precisa ser igual aos dados do app."""
import asyncio
import glob
import os
import shutil
import sqlite3
import sys
from pathlib import Path

import pandas as pd
import pytest
from sqlalchemy import create_engine, text

sys.path.insert(0, str(Path(__file__).parent.parent / "extracao"))
import atualizar_app  # noqa: E402
import carga_postgres  # noqa: E402
import dados  # noqa: E402
import staging  # noqa: E402
from tabnet_falso import Servidor, texto_tabnet  # noqa: E402

coleta = pytest.importorskip("coleta", reason="playwright não instalado (extracao/requirements.txt)")
MESES = [("2024", "Mar"), ("2026", "Jan")]
CHAVES = ["ano", "mes", "cod_municipio"]


def _conferir_com_os_dados_do_app(df, tabela):
    app = dados.consultar(f"SELECT * FROM {tabela} WHERE (ano, mes) IN (('2024', 'Mar'), ('2026', 'Jan'))")
    a, b = (x.set_index(CHAVES).sort_index() for x in (df, app))
    assert a.index.equals(b.index) and (a["municipio"] == b["municipio"]).all()
    numeros = [c for c in b.columns if c != "municipio"]
    assert set(a.columns) <= set(b.columns)  # grupo sem registro nesses meses não aparece
    dif = a.reindex(columns=numeros).fillna(0).astype(float) - b[numeros].fillna(0).astype(float)
    assert dif.abs().max().max() < 0.005


@pytest.fixture(scope="module")
def banco(tmp_path_factory):
    """Staging com 2 meses, sem navegador."""
    arq = tmp_path_factory.mktemp("staging") / "h.db"
    con = sqlite3.connect(arq)
    for ano, mes in MESES:
        for metrica in coleta.METRICAS:
            coleta.ler_tabela(texto_tabnet(ano, mes, "Valor" in metrica)).to_sql(
                coleta.nome_tabela(f"{mes}/{ano}", metrica), con, index=False)
    con.close()
    return arq


@pytest.mark.parametrize("tabela", ["aih_qtd", "aih_vl"])
def test_staging_reproduz_os_dados_do_app(banco, tabela):
    _conferir_com_os_dados_do_app(staging.montar(sqlite3.connect(banco), tabela), tabela)


def test_texto_que_nao_e_numero_interrompe_em_vez_de_virar_zero():
    df = pd.DataFrame({"vl_0201": ["1,5", "erro"]})
    with pytest.raises(ValueError):
        staging.tratar_valores_numericos(df, inteiro=False)
    assert staging.tratar_valores_numericos(pd.DataFrame({"vl_0201": ["1234,56", "-", None]}), False)["vl_0201"].tolist() == [1234.56, 0, 0]


def test_resposta_cortada_e_recusada():
    linhas = texto_tabnet("2026", "Jan", False).splitlines()
    assert len(coleta.ler_tabela("\n".join(linhas))) == 5573  # 5.571 e duas linhas de ignorados
    with pytest.raises(ValueError):
        coleta.ler_tabela("\n".join(linhas[:5300]))


def test_intervalo_de_meses():
    meses = coleta.intervalo("Jan/2024", "Jan/2026")
    assert len(meses) == 25 and meses[0] == "Jan/2024" and meses[11:13] == ["Dez/2024", "Jan/2025"] and meses[-1] == "Jan/2026"


def test_mes_novo_entra_e_mes_revisado_e_trocado(banco, tmp_path):
    con = sqlite3.connect(banco)
    for t in staging.DESTINOS:
        staging.montar(con, t).to_sql(t, con, if_exists="replace", index=False)
    con.close()
    data, chave, antes = tmp_path / "data", ["ano", "mes", "cod_municipio"], {}
    shutil.copytree(dados.DATA_DIR, data)
    for t in staging.DESTINOS:  # app "de dezembro de 2025": jan/2026 é novo; mar/2024 está 3% menor que no site
        df = pd.read_parquet(data / f"{t}.parquet")
        antes[t] = df[(df["ano"] < "2026") | (df["mes"] == "Jan")].sort_values(chave).reset_index(drop=True)
        velho = df[df["ano"] < "2026"].copy()
        marco = (velho["ano"] == "2024") & (velho["mes"] == "Mar")
        velho["total"] = velho["total"].where(~marco, (velho["total"] * 0.97).astype(velho["total"].dtype))
        velho.to_parquet(data / f"{t}.parquet", index=False)
    resumo = atualizar_app.atualizar(banco, data)
    assert [r.split(",")[0] for r in resumo] == ["Mar/2024: revisado", "Jan/2026: novo"]
    for t, original in antes.items():
        novo = pd.read_parquet(data / f"{t}.parquet").sort_values(chave).reset_index(drop=True)
        pd.testing.assert_frame_equal(novo, original[novo.columns.tolist()])
    assert atualizar_app.atualizar(banco, data) == []


def test_dado_estranho_nao_e_gravado():
    df = dados.consultar("SELECT * FROM aih_qtd WHERE ano < '2026'")
    dez = df[(df["ano"] == "2025") & (df["mes"] == "Dez")]
    menor = dez.assign(total=dez["total"] // 10)
    novo = pd.concat([menor, menor.assign(ano="2026", mes="Fev")])  # dez encolhido e fev/2026 sem jan/2026
    erros = atualizar_app.problemas(atualizar_app.juntar(df, novo), df, novo,
                                    set(df["cod_municipio"]) - {"530010"}, {"0101"}, "aih_qtd")
    esperado = ("faltam meses no meio da série: Jan/2026", "530010", "0201", "Dez/2025 encolheu", "Fev/2026 (")
    assert [any(x in e for e in erros) for x in esperado] == [True] * 5


def _coletar(servidor, banco, **k):
    exe = sorted(glob.glob("/opt/pw-browsers/chromium-*/chrome-linux*/chrome"))  # navegador já instalado no ambiente
    return asyncio.run(coleta.coletar("Jan/2024", k.pop("fim", "Jan/2026"), banco, url=servidor.url, pausa=0,
                                      executavel=exe[-1] if exe else None, **k))


@pytest.mark.skipif(not os.environ.get("TESTE_NAVEGADOR"), reason="defina TESTE_NAVEGADOR=1 (precisa do Chromium do Playwright)")
def test_robo_no_formulario_real_tenta_de_novo_e_retoma(tmp_path):
    servidor, banco = Servidor(falhar=1), tmp_path / "h.db"
    outros = set(coleta.intervalo("Jan/2024", "Jan/2026")) - {"Mar/2024", "Jan/2026"}
    assert _coletar(servidor, banco, pular=outros) == (["Mar/2024", "Jan/2026"], [])
    assert len(servidor.pedidos) == 5  # 4 tabelas + 1 nova tentativa
    ultimo = servidor.pedidos[-1]
    assert ultimo["Arquivos"] == ["spabr2601.dbf"]  # só o mês pedido, sem o pré-selecionado (Out/2026)
    assert ultimo["Incremento"] == ["Valor_aprovado"] and ultimo["Coluna"] == ["Subgrupo_proced."]
    assert "prn" in ultimo["formato"] and ultimo["zeradas"] == ["exibirlz"]
    assert _coletar(servidor, banco, pular=outros)[1] == [] and len(servidor.pedidos) == 5  # tudo no banco
    sem_fim = _coletar(servidor, banco, fim=None, pular=set(coleta.intervalo("Jan/2024", "Out/2026")))
    assert sem_fim == ([], [])  # sem --fim, vai até o mais recente do site (Out/2026)
    for tabela in staging.DESTINOS:
        _conferir_com_os_dados_do_app(staging.montar(sqlite3.connect(banco), tabela), tabela)


@pytest.mark.skipif(not os.environ.get("TEST_POSTGRES_URL"), reason="defina TEST_POSTGRES_URL (banco descartável)")
def test_carga_tipa_as_colunas_e_nao_substitui_sem_pedir(banco):
    url = os.environ["TEST_POSTGRES_URL"]
    eng = create_engine(url)
    with eng.begin() as con:
        con.execute(text("DROP TABLE IF EXISTS aih_qtd, aih_vl"))
    con = sqlite3.connect(banco)
    for t in staging.DESTINOS:
        staging.montar(con, t).to_sql(t, con, if_exists="replace", index=False)
    con.close()
    try:
        assert carga_postgres.carregar(banco, url) == {"aih_qtd": 11142, "aih_vl": 11142}
        with pytest.raises(SystemExit):
            carga_postgres.carregar(banco, url)
        carga_postgres.carregar(banco, url, substituir=True)
        with eng.begin() as con:
            t = dict(con.execute(text("SELECT table_name || '.' || column_name, data_type || coalesce(character_maximum_length::text, '') "
                                      "FROM information_schema.columns WHERE table_name IN ('aih_qtd', 'aih_vl')")).all())
            _conferir_com_os_dados_do_app(pd.read_sql(text("SELECT * FROM aih_vl"), con), "aih_vl")
        assert (t["aih_qtd.total"], t["aih_vl.total"], t["aih_vl.cod_municipio"]) == ("integer", "numeric", "character6")
    finally:
        with eng.begin() as con:
            con.execute(text("DROP TABLE IF EXISTS aih_qtd, aih_vl"))
        eng.dispose()
