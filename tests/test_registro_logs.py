"""Registro das conversas: sem banco configurado vai para o CSV; falha no banco é informada, não silenciosa."""
import csv
import datetime
import os

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

import registro_logs
from assistente import RegistroConsulta, Resposta


def _resposta():
    return Resposta(texto="ok", modelo="openai/gpt-oss-120b", hash_prompt="abc", chamadas_llm=2,
                    tokens_entrada=1_000_000, tokens_saida=100_000, tokens_entrada_cache=400_000, consultas=[
                        RegistroConsulta("SELECT 'coração'", linhas=1),
                        RegistroConsulta("SELECT x", erro="BinderException: x"),
                        RegistroConsulta("DROP VIEW y", erro="SQLRecusado: DROP", recusada=True)])


def test_sem_postgres_grava_no_csv(tmp_path, monkeypatch):
    monkeypatch.setattr(registro_logs, "LOG_LOCAL", tmp_path / "logs.csv")
    monkeypatch.setattr(registro_logs, "config_postgres", lambda: None)
    r = registro_logs.salvar_log("pergunta", "resposta")
    assert (r.destino, r.erro) == ("arquivo local", None)
    linhas = list(csv.reader(open(tmp_path / "logs.csv", encoding="utf-8")))
    assert linhas[0][:3] == ["data_hora", "pergunta", "resposta"] and linhas[1][1:3] == ["pergunta", "resposta"]


def test_falha_no_postgres_e_informada_e_cai_no_csv(tmp_path, monkeypatch):
    monkeypatch.setattr(registro_logs, "LOG_LOCAL", tmp_path / "logs.csv")
    cfg = {"host": "127.0.0.1", "port": 1, "database": "x", "username": "u", "password": "segredo"}
    monkeypatch.setattr(registro_logs, "config_postgres", lambda: cfg)
    r = registro_logs.salvar_log("pergunta", "resposta")
    assert r.destino == "arquivo local"
    assert r.erro and r.erro.startswith("OperationalError")
    assert "segredo" not in r.erro
    assert (tmp_path / "logs.csv").exists()


def test_data_hora_e_de_brasilia_mesmo_com_servidor_em_utc():
    utc = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    assert abs(utc - registro_logs._agora() - datetime.timedelta(hours=3)) < datetime.timedelta(minutes=1)


def test_medidas_contam_tokens_custo_erros_e_recusas():
    m = registro_logs.medidas(_resposta(), 1.23456)
    assert set(m) == set(registro_logs.COLUNAS_MEDIDAS)
    assert (m["n_consultas"], m["n_erros_sql"], m["n_recusas"]) == (3, 1, 1)
    assert m["custo_estimado_usd"] == pytest.approx(0.6 * 0.33 + 0.4 * 0.17 + 0.1 * 0.71)
    assert m["latencia_s"] == 1.235 and m["situacao"] == "ok"


def test_acerto_de_cache_nao_conta_tokens_de_novo():
    resp = _resposta()
    m = registro_logs.medidas(resp, 0.01, cache_app=True)
    assert set(m) == set(registro_logs.COLUNAS_MEDIDAS)
    assert m["cache_app"] and m["resposta_id"] == resp.id
    assert (m["tokens_entrada"], m["custo_estimado_usd"], m["n_recusas"]) == (0, 0, 0)


def test_modelo_sem_preco_ou_sem_tokens_nao_vira_custo_zero():
    resp = _resposta()
    resp.modelo = "outro/modelo"
    assert registro_logs.medidas(resp, 1)["custo_estimado_usd"] is None
    assert registro_logs.medidas(Resposta(texto="", modelo="openai/gpt-oss-120b"), 1)["custo_estimado_usd"] is None


def test_csv_da_versao_anterior_ganha_as_colunas_sem_perder_linhas(tmp_path, monkeypatch):
    arq = tmp_path / "logs.csv"
    arq.write_text('data_hora,pergunta,resposta\n2026-01-01T10:00:00,antiga,"com, vírgula\ne quebra"\n', encoding="utf-8")
    monkeypatch.setattr(registro_logs, "LOG_LOCAL", arq)
    monkeypatch.setattr(registro_logs, "config_postgres", lambda: None)
    for p in ("nova 1", "nova 2"):
        registro_logs.salvar_log(p, "r", registro_logs.medidas(_resposta(), 1))
    linhas = list(csv.DictReader(arq.open(encoding="utf-8", newline="")))
    assert [x["pergunta"] for x in linhas] == ["antiga", "nova 1", "nova 2"]
    assert linhas[0]["resposta"] == "com, vírgula\ne quebra" and linhas[0]["modelo"] == ""
    assert linhas[2]["tokens_entrada"] == "1000000"


# --- PostgreSQL de verdade: na CI sempre; localmente, só com TEST_POSTGRES_URL (use um banco descartável) ---
URL_TESTE = os.environ.get("TEST_POSTGRES_URL")
com_postgres = pytest.mark.skipif(not URL_TESTE, reason="defina TEST_POSTGRES_URL (banco descartável)")


@pytest.fixture
def banco_antigo(monkeypatch):
    """Banco com a agente_logs da versão anterior e uma linha nela."""
    url = make_url(URL_TESTE)
    eng = create_engine(url)
    with eng.begin() as con:
        con.execute(text("DROP TABLE IF EXISTS agente_logs"))
        con.execute(text("CREATE TABLE agente_logs (id SERIAL PRIMARY KEY, data_hora TIMESTAMP, pergunta TEXT, resposta TEXT)"))
        con.execute(text("INSERT INTO agente_logs (data_hora, pergunta, resposta) VALUES (now(), 'antiga', 'r0')"))
    cfg = {"host": url.host, "port": url.port or 5432, "database": url.database,
           "username": url.username, "password": url.password}
    monkeypatch.setattr(registro_logs, "config_postgres", lambda: cfg)
    registro_logs._engine.clear()
    yield eng, cfg
    registro_logs._engine.clear()
    eng.dispose()


@com_postgres
def test_postgres_migra_a_tabela_sem_tocar_nas_linhas_antigas(banco_antigo):
    eng, _ = banco_antigo
    r = registro_logs.salvar_log("nova", "r1", registro_logs.medidas(_resposta(), 1.5))
    assert (r.destino, r.erro, r.aviso) == ("postgresql", None, None)
    registro_logs._engine.clear()  # outro processo: a migração roda de novo sem efeito
    assert registro_logs.salvar_log("sem medidas", "r2").destino == "postgresql"
    with eng.begin() as con:
        antiga, nova, _ = con.execute(text("SELECT * FROM agente_logs ORDER BY id")).mappings().all()
        # a versão anterior do app continua conseguindo gravar durante o deploy
        con.execute(text("INSERT INTO agente_logs (data_hora, pergunta, resposta) VALUES (now(), 'p', 'r')"))
    assert (antiga["pergunta"], antiga["resposta"], antiga["modelo"]) == ("antiga", "r0", None)
    assert nova["tokens_entrada"] == 1_000_000 and nova["cache_app"] is False
    assert nova["consultas"][0]["sql"] == "SELECT 'coração'" and nova["consultas"][2]["recusada"] is True
    assert set(nova) == {"id", "data_hora", "pergunta", "resposta", *registro_logs.COLUNAS_MEDIDAS}


@com_postgres
def test_postgres_sem_permissao_de_alterar_grava_o_basico_e_avisa(banco_antigo, monkeypatch):
    eng, cfg = banco_antigo
    with eng.begin() as con:
        con.execute(text("DROP ROLE IF EXISTS so_insere"))
        con.execute(text("CREATE ROLE so_insere LOGIN PASSWORD 'x'"))
        con.execute(text("GRANT USAGE, CREATE ON SCHEMA public TO so_insere"))
        con.execute(text("GRANT SELECT, INSERT ON agente_logs TO so_insere"))
        con.execute(text("GRANT USAGE ON SEQUENCE agente_logs_id_seq TO so_insere"))
    monkeypatch.setattr(registro_logs, "config_postgres", lambda: {**cfg, "username": "so_insere", "password": "x"})
    try:
        r = registro_logs.salvar_log("nova", "r1", registro_logs.medidas(_resposta(), 1))
        assert r.destino == "postgresql" and r.erro is None and "17 coluna(s)" in r.aviso
    finally:
        registro_logs._engine.clear()
        with eng.begin() as con:
            assert con.execute(text("SELECT count(*) FROM agente_logs")).scalar() == 2
            con.execute(text("DROP OWNED BY so_insere"))
            con.execute(text("DROP ROLE so_insere"))
