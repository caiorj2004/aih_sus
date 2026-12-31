"""Prompts versionados: versão publicada não muda e todos os campos são preenchidos."""
import datetime
import hashlib

import pytest

import assistente
import dados

# hash de cada arquivo publicado; acrescente uma linha por versão nova, nunca altere as existentes
PUBLICADAS = {"v1": "067a876228dc", "v2": "1db5fc6e74ba"}


def _versoes():
    return sorted(p.stem.removeprefix("sistema-") for p in assistente.PASTA_PROMPTS.glob("sistema-*.md"))


def test_versoes_publicadas_nao_foram_editadas():
    atuais = {v: hashlib.sha256((assistente.PASTA_PROMPTS / f"sistema-{v}.md").read_text(encoding="utf-8").encode())
              .hexdigest()[:12] for v in _versoes()}
    assert atuais == PUBLICADAS, "Não edite uma versão publicada: crie outra (prompts/README.md)."
    assert assistente.VERSAO_PROMPT in PUBLICADAS


@pytest.mark.parametrize("versao", _versoes())
def test_prompt_montado_traz_os_dados_reais(versao):
    p = assistente.montar_prompt(dados.consultar, versao)
    assert p.versao == versao and "{{" not in p.texto
    assert "- 2025: 12 mês(es) (Jan, Fev" in p.texto and f"limitados a {assistente.MAX_LINHAS} linhas" in p.texto


def test_campo_desconhecido_no_arquivo_e_erro(tmp_path, monkeypatch):
    (tmp_path / "sistema-x.md").write_text("Olá {{nao_existe}}", encoding="utf-8")
    monkeypatch.setattr(assistente, "PASTA_PROMPTS", tmp_path)
    with pytest.raises(KeyError):
        assistente.montar_prompt(dados.consultar, "x")


def test_v2_informa_a_data_e_o_hash_so_muda_com_os_dados():
    a = assistente.montar_prompt(dados.consultar, "v2", datetime.date(2026, 12, 29))
    b = assistente.montar_prompt(dados.consultar, "v2", datetime.date(2027, 1, 1))
    assert 'HOJE: 29/12/2026. "Este ano" é 2026 e "ano passado" é 2025.' in a.texto
    assert 'HOJE: 01/01/2027. "Este ano" é 2027 e "ano passado" é 2026.' in b.texto
    assert a.hash == b.hash and a.texto != b.texto


def test_v1_continua_com_o_hash_que_esta_nos_logs():
    assert assistente.montar_prompt(dados.consultar, "v1").hash == "9ca8e893e1e8"
