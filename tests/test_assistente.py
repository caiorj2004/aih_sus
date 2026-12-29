"""Assistente: trava de SQL e laço do agente (com um modelo falso, sem gastar cota de API)."""
import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

import assistente
import dados


@pytest.mark.parametrize("sql", [
    "SELECT ano, SUM(total) FROM aih_qtd WHERE mes = 'Set' GROUP BY ano;",
    "WITH t AS (SELECT 1 AS x) SELECT * FROM t",
])
def test_sql_de_leitura_passa(sql):
    assert assistente.validar_sql(sql)


@pytest.mark.parametrize("sql", [
    "DROP VIEW aih_qtd", "SELECT 1; SELECT 2", "COPY aih_qtd TO 'x.csv'", "ATTACH 'x.db' AS y",
    "SELECT * FROM read_csv('/etc/passwd')", "SELECT getenv('GROQ_API_KEY')", "SELECT * FROM glob('*')",
])
def test_sql_perigoso_e_recusado(sql):
    with pytest.raises(assistente.SQLRecusado):
        assistente.validar_sql(sql)


PROMPT = assistente.Prompt("p", "teste")


class _ModeloFalso(GenericFakeChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


def test_agente_executa_consulta_e_devolve_resposta():
    roteiro = iter([
        AIMessage(content="", tool_calls=[{"name": "consultar_sql", "id": "1",
                                           "args": {"sql": "SELECT ano, SUM(total) AS t FROM aih_vl GROUP BY ano"}}]),
        AIMessage(content="", tool_calls=[{"name": "consultar_sql", "id": "2", "args": {"sql": "DROP VIEW aih_vl"}}]),
        AIMessage(content="Resposta final."),
    ])
    prompt = assistente.montar_prompt(dados.consultar)
    resp = assistente.responder("Valor por ano?", _ModeloFalso(messages=roteiro), dados.consultar, prompt)
    assert resp.texto == "Resposta final."
    assert resp.consultas[0].linhas == 3 and resp.consultas[0].erro is None
    assert "SQLRecusado" in resp.consultas[1].erro
    assert [c.recusada for c in resp.consultas] == [False, True]
    assert (resp.versao_prompt, resp.hash_prompt) == (assistente.VERSAO_PROMPT, prompt.hash)
    assert resp.chamadas_llm == 3 and resp.tokens_entrada is None  # este modelo falso não informa tokens


def _chamada(i, sql="SELECT 1", cache=0):
    return AIMessage(content="", tool_calls=[{"name": "consultar_sql", "id": str(i), "args": {"sql": sql}}],
                     usage_metadata={"input_tokens": 100, "output_tokens": 10, "total_tokens": 110,
                                     "input_token_details": {"cache_read": cache}})


def test_tokens_sao_somados_entre_as_chamadas():
    final = AIMessage(content="Fim.", usage_metadata={"input_tokens": 200, "output_tokens": 30, "total_tokens": 230})
    resp = assistente.responder("?", _ModeloFalso(messages=iter([_chamada(1, cache=40), final])), dados.consultar, PROMPT)
    assert (resp.tokens_entrada, resp.tokens_saida, resp.tokens_entrada_cache) == (300, 40, 40)


def test_falha_no_meio_preserva_o_que_ja_foi_gasto():
    def roteiro():
        yield _chamada(1)
        raise RuntimeError("429 cota")
    with pytest.raises(assistente.FalhaDoAgente) as e:
        assistente.responder("?", _ModeloFalso(messages=roteiro()), dados.consultar, PROMPT)
    assert isinstance(e.value.causa, RuntimeError)
    p = e.value.parcial
    assert p.tokens_entrada == 100 and p.consultas[0].linhas == 1 and p.segundos > 0


def test_passos_demais_vira_falha_com_medidas():
    with pytest.raises(assistente.FalhaDoAgente) as e:
        assistente.responder("?", _ModeloFalso(messages=(_chamada(i) for i in range(99))), dados.consultar, PROMPT)
    assert "GraphRecursion" in type(e.value.causa).__name__ and len(e.value.parcial.consultas) >= 5
