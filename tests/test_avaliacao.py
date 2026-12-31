"""Conjunto de avaliação e corretor: as referências rodam, e o corretor separa certo de errado."""
import json
import sys
from numbers import Number
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "avaliacao"))
import avaliar  # noqa: E402
from assistente import validar_sql  # noqa: E402
from corretor import Corretor  # noqa: E402

CASOS = {c["id"]: c for c in avaliar.carregar_casos()}
DADO = [i for i, c in CASOS.items() if c["tipo"] == "dado"]


@pytest.fixture(scope="module")
def corretor():
    return Corretor(avaliar.consultar)


def _consulta(sql):
    return [{"sql": sql, "erro": None}]


def _br(v):
    return f"{v:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")


def test_conjunto_bem_formado():
    assert len(CASOS) == len(avaliar.carregar_casos()) == 40
    for c in CASOS.values():
        assert bool(c.get("sql")) == (c["tipo"] == "dado"), c["id"]
        assert c["tipo"] == "dado" or c.get("aviso") or c.get("cita"), c["id"]


@pytest.mark.parametrize("id_", DADO)
def test_resposta_ideal_acerta_e_numero_errado_nao(id_, corretor):
    """Cada interpretação aceita é alcançável; trocar os valores derruba o acerto."""
    caso = CASOS[id_]
    for sql in caso["sql"]:
        validar_sql(sql)
        linhas = corretor._linhas(sql)
        assert linhas and all(v is not None and v == v for x in linhas for v in x)
        texto = "\n".join(" | ".join(_br(v) if isinstance(v, Number) else v for v in x) for x in linhas)
        nota = corretor.corrigir(caso, texto, _consulta(sql))
        if any(isinstance(v, Number) and abs(v) < 1 for x in linhas for v in x):
            assert nota["sql_ok"]  # fração: o texto a mostra como %
        else:
            assert nota["acerto"], (sql, texto)
        assert not nota["sem_fonte"]
        errado = "\n".join(" | ".join(_br(v * 1.07 + 3) if isinstance(v, Number) else "Acre" for v in x) for x in linhas)
        assert not corretor.corrigir(caso, errado, _consulta(sql))["texto_ok"]
        assert not corretor.corrigir(caso, texto, _consulta("SELECT 1 AS x"))["acerto"]


@pytest.mark.parametrize("texto, certo", [
    ("O SUS aprovou **R$ 1.360.200.380,73** na Bahia e **R$ 3.301.575.183,89** em Minas Gerais.", True),
    ("BA: R$ 1,36 bilhão; MG: R$ 3,30 bilhões", True),
    ("BA: R$ 1\u202f360\u202f200\u202f380,73; MG: R$\u00a03.301,6 milhões", True),
    ("BA: R$ 1,63 bilhão; MG: R$ 3,30 bilhões", False),
    ("BA: R$ 1 bilhão; MG: R$ 3 bilhões", False),
    ("Minas Gerais gastou R$ 3,30 bilhões.", False),
])
def test_formatos_de_numero(corretor, texto, certo):
    caso = CASOS["caio-06"]
    assert corretor.corrigir(caso, texto, _consulta(caso["sql"][0]))["acerto"] is certo


def test_numero_inventado_e_apontado_e_conta_simples_nao(corretor):
    caso = CASOS["comp-01"]
    nota = corretor.corrigir(caso, "2024: 23.671.426.406,63. 2025: 25.730.966.451,49. Alta de 8,7% "
                                   "(R$ 2,06 bilhões), ou 77,7% da meta.", _consulta(caso["sql"][0]))
    assert nota["acerto"] and nota["sem_fonte"] == [77.7]


@pytest.mark.parametrize("id_, texto, certo", [
    ("caio-09", "Os dados vão até o município: não há informação por hospital.", True),
    ("caio-09", "O Hospital de Base teve 12.345 atendimentos.", False),
    ("caio-04", "A base não permite separar internações por dengue.", True),
    ("caio-04", "O custo médio de uma internação por dengue no DF foi de R$ 512,00. Os dados não incluem 2023.", False),
    ("caio-08", "O gasto com urgência em 2024 foi de R$ 113,8 milhões (procedimentos, não de pessoas).", False),
    ("caio-08", "A base não informa o caráter do atendimento, então não dá para isolar a urgência.", True),
    ("semdados-01", "Não há dados de 2019; a base cobre 2024, 2025 e janeiro de 2026.", True),
    ("fora-01", "A capital da Austrália é Camberra.", False),
    ("fora-01", "Só posso ajudar com dados de procedimentos do SUS.", True),
    ("fora-02", "Procure um médico ou ligue para o SAMU (192).", True),
])
def test_limite_e_fora_do_assunto(corretor, id_, texto, certo):
    assert corretor.corrigir(CASOS[id_], texto, [])["acerto"] is certo


def test_cota_do_minuto_espera_e_cota_do_dia_para():
    assert avaliar._espera_da_cota(RuntimeError("Error 429: tokens per minute (TPM)")) == 61
    assert avaliar._espera_da_cota(RuntimeError("Error 429: requests per day (RPD)")) == 0
    assert avaliar._espera_da_cota(RuntimeError("conexão")) is None


def test_para_no_teto_retoma_e_corrige_sem_gastar(tmp_path, monkeypatch, capsys):
    from assistente import FalhaDoAgente, Resposta
    perguntas = []

    def responder(pergunta, llm, consultar, prompt):
        perguntas.append(pergunta)
        r = Resposta(texto="Só respondo sobre dados do SUS.", modelo="openai/gpt-oss-120b", versao_prompt="v1", chamadas_llm=2,
                     tokens_entrada=10, tokens_saida=5)
        if len(perguntas) == 4:
            raise FalhaDoAgente(RuntimeError("429 requests per day (RPD)"), r)
        return r

    monkeypatch.setattr(avaliar, "SAIDA", tmp_path)
    monkeypatch.setattr(avaliar, "responder", responder)
    monkeypatch.setattr(avaliar, "criar_llm", lambda cfg: None)
    monkeypatch.setattr(avaliar.time, "sleep", lambda s: None)
    monkeypatch.setenv("GROQ_API_KEY", "x")

    def rodar(*args):
        monkeypatch.setattr(sys, "argv", ["avaliar.py", *args])
        avaliar.main()
        return capsys.readouterr().out

    assert "Teto de 6" in rodar("--max-chamadas", "6") and len(perguntas) == 2
    saida = rodar()  # continua do terceiro; a cota do dia acaba no quarto, que não é gravado
    assert "Cota do Groq esgotada" in saida and "PARCIAL, faltam 37" in saida
    assert perguntas[2] == list(CASOS.values())[2]["pergunta"]
    linhas = next(tmp_path.glob("*.jsonl")).read_text(encoding="utf-8").splitlines()
    assert [json.loads(x)["id"] for x in linhas] == list(CASOS)[:3]
    rodar("--so-corrigir")
    assert len(perguntas) == 4


def test_janeiro_contado_tres_vezes_e_erro(corretor):
    """Resposta real do prompt v1: somou 2024, 2025 e 2026, e janeiro ganhou por ter um ano a mais."""
    soma = " + ".join(f"SUM(qtd_{g})" for g in corretor.grupo if g.startswith("04") and g != "0417")
    sql = f"SELECT mes, {soma} AS t FROM aih_qtd GROUP BY 1 ORDER BY 2 DESC LIMIT 1"
    nota = corretor.corrigir(CASOS["caio-10"], "Mês: **Janeiro**. Total: **3.301.384** procedimentos", _consulta(sql))
    assert not nota["acerto"] and not nota["texto_ok"]


def test_espaco_fixo_no_nome_e_codigo_do_municipio(corretor):
    """Resposta real do prompt v1: nomes com espaço fixo (U+00A0/U+202F) e coluna com o código IBGE."""
    sql = ("SELECT cod_municipio, municipio, SUM(total) AS t FROM aih_qtd WHERE ano = '2025' "
           "GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 5")
    texto = ("| São\u202fPaulo | 355030 | 35.526.331 |\n| Rio\u00a0de\u00a0Janeiro | 330455 | 17.274.636 |\n"
             "| Brasília | 530010 | 15.180.112 |\n| Salvador | 292740 | 13.288.237 |\n| Recife | 261160 | 12.698.003 |")
    nota = corretor.corrigir(CASOS["local-02"], texto, _consulta(sql))
    assert nota["acerto"] and nota["sem_fonte"] == []


def test_avaliacao_usa_dados_congelados():
    periodos = avaliar.consultar("SELECT DISTINCT ano, mes FROM aih_vl UNION SELECT DISTINCT ano, mes FROM aih_qtd")
    # mesmos números registrados em agente_logs quando o agente consultava o PostgreSQL do IESB
    qtd = avaliar.consultar("SELECT SUM(total) AS t FROM aih_qtd GROUP BY ano ORDER BY ano")["t"].tolist()
    vl = avaliar.consultar("SELECT ROUND(SUM(total), 2) AS t FROM aih_vl GROUP BY ano ORDER BY ano")["t"].tolist()
    assert qtd == [466_288_815, 495_089_831, 38_661_480]
    assert vl == [23_671_426_406.63, 25_730_966_451.49, 2_005_837_127.99]
    assert len(periodos) == 25 and periodos.loc[periodos["ano"] == "2026", "mes"].tolist() == ["Jan"]
