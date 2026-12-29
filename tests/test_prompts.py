"""Prompts versionados: versão publicada não muda e todos os campos são preenchidos."""
import hashlib

import pytest

import assistente
import dados

# hash de cada arquivo publicado; acrescente uma linha por versão nova, nunca altere as existentes
PUBLICADAS = {"v1": "067a876228dc"}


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
