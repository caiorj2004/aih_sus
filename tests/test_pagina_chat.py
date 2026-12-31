"""Aba do assistente de ponta a ponta (AppTest, modelo falso): o que chega ao log em cada caso."""
from langchain_core.messages import AIMessage
from streamlit.testing.v1 import AppTest
from test_assistente import _chamada, _ModeloFalso

import assistente
import pagina_chat
import registro_logs


def _pagina():
    import pagina_chat
    pagina_chat.render_chat_page()


def _preparar(monkeypatch, mensagens):
    registros = []
    monkeypatch.setattr(pagina_chat, "salvar_log",
                        lambda *a: registros.append(a) or registro_logs.ResultadoLog("postgresql"))
    monkeypatch.setattr(pagina_chat, "_llm", lambda *a: _ModeloFalso(messages=iter(mensagens)))
    monkeypatch.setattr(pagina_chat, "_config_llm", lambda: {
        "provedor": "groq", "modelo": "openai/gpt-oss-120b", "api_key": "x", "regiao": ""})
    pagina_chat._resposta_em_cache.clear()
    return registros


def _perguntar(texto):
    at = AppTest.from_function(_pagina, default_timeout=60).run()
    at.chat_input[0].set_value(texto).run()
    assert not at.exception
    return at


def test_pergunta_repetida_e_registrada_como_acerto_de_cache(monkeypatch):
    final = AIMessage(content="Fim.", usage_metadata={"input_tokens": 200, "output_tokens": 30, "total_tokens": 230})
    registros = _preparar(monkeypatch, [_chamada(1), final])
    _perguntar("Valor total por ano?")
    _perguntar("valor TOTAL  por ano?")  # outra sessão, mesma pergunta normalizada
    (_, _, primeira), (_, texto, repetida) = registros
    assert primeira["cache_app"] is False and primeira["tokens_entrada"] == 300 and primeira["n_consultas"] == 1
    assert repetida["cache_app"] is True and repetida["tokens_entrada"] == 0 and texto == "Fim."
    assert repetida["resposta_id"] == primeira["resposta_id"]


def test_mudar_o_prompt_nao_reaproveita_resposta_do_prompt_antigo(monkeypatch):
    registros = _preparar(monkeypatch, [AIMessage(content="Fim.")])
    _perguntar("Valor total por ano?")
    novo = assistente.Prompt("outro texto", "v99")
    monkeypatch.setattr(pagina_chat, "_prompt", lambda versao, hoje: novo)
    _perguntar("Valor total por ano?")
    assert [r[2]["cache_app"] for r in registros] == [False, False]
    assert [r[2]["versao_prompt"] for r in registros] == [assistente.VERSAO_PROMPT, "v99"]


def test_erro_do_modelo_e_registrado_com_medidas_e_aviso_de_cota(monkeypatch):
    def roteiro():
        yield _chamada(1)
        raise RuntimeError("429 cota")
    registros = _preparar(monkeypatch, roteiro())
    at = _perguntar("Pergunta que falha")
    assert "cota gratuita" in at.error[0].value
    _, texto, m = registros[0]
    assert texto == "ERRO: RuntimeError: 429 cota"
    assert m["situacao"] == "erro" and m["erro"] == "RuntimeError: 429 cota" and m["tokens_entrada"] == 100
