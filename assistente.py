"""
assistente.py
-------------
Agente de IA (text-to-SQL) sobre os dados do dashboard, independente do Streamlit.

- Modelo: Groq (plano gratuito, chave que não expira) por padrão; AWS Bedrock opcional.
  A versão anterior usava credenciais temporárias da AWS (STS, com AWS_SESSION_TOKEN),
  que expiravam e precisavam ser renovadas à mão no console.
- Agente: `langchain.agents.create_agent` com tool calling (o modelo chama a ferramenta
  `consultar_sql` com argumentos estruturados). Substitui o agente ReAct por texto
  (`zero-shot-react-description`), mais lento e sujeito a erros de parsing.
- Segurança: banco DuckDB aberto em modo somente leitura + validação do SQL (uma única
  instrução SELECT/WITH, sem funções que leem arquivos) + LIMIT automático.
"""
import datetime
import hashlib
import re
import time
import unicodedata
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional
from zoneinfo import ZoneInfo

import pandas as pd
from langchain_core.callbacks import BaseCallbackHandler

PASTA_PROMPTS = Path(__file__).parent / "prompts"
VERSAO_PROMPT = "v2"      # versão em uso: prompts/sistema-<versão>.md (como criar outra: prompts/README.md)
MAX_LINHAS = 200          # linhas devolvidas ao modelo por consulta
MAX_CARACTERES = 6000     # tamanho máximo do resultado enviado ao modelo
MAX_PASSOS = 12           # limite de passos do agente (cada consulta = 2 passos)

_PROIBIDO = re.compile(
    r"\b(insert|update|delete|drop|create|alter|attach|detach|copy|export|import|install|load|"
    r"pragma|set|reset|call|checkpoint|vacuum|use|grant|revoke|truncate)\b"
    r"|\b(read_\w+|glob|sniff_csv|parquet_\w+|query_table|query|getenv|current_setting|duckdb_\w+|"
    r"pragma_\w+|which_secret|load_extension)\s*\(",   # getenv: os secrets do Streamlit viram variáveis de ambiente
    re.IGNORECASE,
)


class SQLRecusado(ValueError):
    pass


def validar_sql(sql: str) -> str:
    """Aceita uma única consulta de leitura (SELECT/WITH). Devolve o SQL limpo ou levanta SQLRecusado."""
    limpo = re.sub(r"--[^\n]*|/\*.*?\*/", " ", sql, flags=re.S).strip().rstrip(";").strip()
    if not limpo:
        raise SQLRecusado("Consulta vazia.")
    sem_textos = re.sub(r"'(?:[^']|'')*'", "''", limpo)  # 'Set' (setembro) é dado, não comando
    if ";" in sem_textos:
        raise SQLRecusado("Envie uma única instrução SQL por vez.")
    if not re.match(r"(?is)^(select|with)\b", sem_textos):
        raise SQLRecusado("Só são permitidas consultas de leitura (SELECT ou WITH).")
    if m := _PROIBIDO.search(sem_textos):
        raise SQLRecusado(f"Comando ou função não permitida: {m.group(0).strip()}")
    return limpo


@dataclass
class RegistroConsulta:
    sql: str
    linhas: Optional[int] = None
    erro: Optional[str] = None
    recusada: bool = False     # barrada pela trava (validar_sql), sem chegar ao banco
    segundos: float = 0.0


@dataclass
class Resposta:
    texto: str
    consultas: List[RegistroConsulta] = field(default_factory=list)
    segundos: float = 0.0
    modelo: str = ""
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    versao_prompt: str = ""
    hash_prompt: str = ""      # do texto montado: muda também quando mudam os dados (períodos, colunas)
    chamadas_llm: int = 0
    tokens_entrada: Optional[int] = None        # None = o provedor não informou
    tokens_saida: Optional[int] = None          # inclui os tokens de raciocínio
    tokens_entrada_cache: int = 0               # parte da entrada que o provedor leu do cache dele


class FalhaDoAgente(Exception):
    """O agente parou com erro. Guarda o que foi medido até ali; o erro original está em `causa`."""

    def __init__(self, causa: Exception, parcial: Resposta):
        super().__init__(f"{type(causa).__name__}: {causa}")
        self.causa = causa
        self.parcial = parcial


class _Medidor(BaseCallbackHandler):
    """Soma os tokens de cada chamada ao modelo na Resposta, inclusive quando o agente falha no meio."""

    def __init__(self, resposta: Resposta):
        self.r = resposta

    def on_llm_end(self, response, **kwargs) -> None:
        self.r.chamadas_llm += 1
        uso = getattr(response.generations[0][0].message, "usage_metadata", None)
        if uso:
            self.r.tokens_entrada = (self.r.tokens_entrada or 0) + uso["input_tokens"]
            self.r.tokens_saida = (self.r.tokens_saida or 0) + uso["output_tokens"]
            self.r.tokens_entrada_cache += (uso.get("input_token_details") or {}).get("cache_read") or 0


def _sem_acento(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn")


@dataclass(frozen=True)
class Prompt:
    """Texto pronto para o modelo e a versão do arquivo de onde ele veio."""
    texto: str
    versao: str
    sem_data: Optional[str] = None  # o texto com os campos de data ainda em branco

    @property
    def hash(self) -> str:
        """Não considera a data: hash diferente na mesma versão = os dados mudaram, não o dia."""
        return hashlib.sha256((self.sem_data or self.texto).encode()).hexdigest()[:12]

    @classmethod
    def montar(cls, versao: str, hoje: datetime.date, **valores: str) -> "Prompt":
        """Preenche os campos {{nome}} de prompts/sistema-<versão>.md; campo sem valor é erro."""
        modelo = (PASTA_PROMPTS / f"sistema-{versao}.md").read_text(encoding="utf-8")
        datas = {"hoje": f"{hoje:%d/%m/%Y}", "ano_atual": str(hoje.year), "ano_passado": str(hoje.year - 1)}

        def preencher(texto, campos):
            return re.sub(r"\{\{(\w+)\}\}", lambda m: campos[m.group(1)], texto)
        sem_data = preencher(modelo, {**{d: "{{" + d + "}}" for d in datas}, **valores})
        return cls(preencher(sem_data, datas), versao, sem_data)


def hoje_brasilia() -> datetime.date:
    return datetime.datetime.now(ZoneInfo("America/Sao_Paulo")).date()  # o servidor usa UTC


def montar_prompt(consultar: Callable[[str], pd.DataFrame], versao: str = VERSAO_PROMPT,
                  hoje: Optional[datetime.date] = None) -> Prompt:
    """Prompt de sistema com o esquema real e o dicionário de procedimentos (evita consultas exploratórias)."""
    qtd = [c for c in consultar("DESCRIBE aih_qtd")["column_name"] if c.startswith("qtd_")]
    vl = [c for c in consultar("DESCRIBE aih_vl")["column_name"] if c.startswith("vl_")]
    periodos = consultar("SELECT ano, list(DISTINCT mes) AS meses FROM aih_qtd GROUP BY ano ORDER BY ano")
    dic = consultar("SELECT s, n FROM dic_geral ORDER BY s")
    sufixos_qtd = {c[4:] for c in qtd}
    sufixos_vl = {c[3:] for c in vl}

    linhas_dic = []
    for s, n in dic.itertuples(index=False):
        nota = "" if (s in sufixos_qtd and s in sufixos_vl) else (
            " [só valor]" if s in sufixos_vl else " [só quantidade]" if s in sufixos_qtd else " [sem coluna]")
        linhas_dic.append(f"- {s}: {n}{nota}")
    linhas_periodo = [f"- {a}: {len(m)} mês(es) ({', '.join(sorted(m, key=lambda x: ['Jan','Fev','Mar','Abr','Mai','Jun','Jul','Ago','Set','Out','Nov','Dez'].index(x)))})"
                      for a, m in periodos.itertuples(index=False)]

    return Prompt.montar(versao, hoje or hoje_brasilia(), periodos="\n".join(linhas_periodo), grupos="\n".join(linhas_dic),
                         max_linhas=str(MAX_LINHAS))


def criar_ferramenta(consultar: Callable[[str], pd.DataFrame], registro: List[RegistroConsulta]):
    from langchain_core.tools import tool

    @tool
    def consultar_sql(sql: str) -> str:
        """Executa UMA consulta SQL de leitura (SELECT ou WITH, dialeto DuckDB) nas tabelas aih_qtd,
        aih_vl e municipios e devolve o resultado em CSV (no máximo 200 linhas)."""
        item = RegistroConsulta(sql=sql)
        registro.append(item)
        inicio = time.perf_counter()
        try:
            limpo = validar_sql(sql)
            df = consultar(f"SELECT * FROM ({limpo}) AS consulta LIMIT {MAX_LINHAS + 1}")
        except Exception as exc:  # o erro volta para o modelo corrigir a consulta
            item.erro = f"{type(exc).__name__}: {exc}"[:500]
            item.recusada = isinstance(exc, SQLRecusado)
            return f"ERRO: {item.erro}"
        finally:
            item.segundos = time.perf_counter() - inicio
        item.linhas = min(len(df), MAX_LINHAS)
        aviso = f"\n(resultado cortado em {MAX_LINHAS} linhas; agregue mais)" if len(df) > MAX_LINHAS else ""
        csv = df.head(MAX_LINHAS).to_csv(index=False)
        if len(csv) > MAX_CARACTERES:
            csv = csv[:MAX_CARACTERES] + "\n...(cortado)"
        return csv + aviso

    return consultar_sql


def criar_llm(config: dict):
    """config: provedor ('groq' ou 'bedrock'), modelo e credenciais (vindas dos secrets)."""
    provedor = config.get("provedor", "groq")
    if provedor == "groq":
        from langchain_groq import ChatGroq
        return ChatGroq(model=config.get("modelo") or "openai/gpt-oss-120b", api_key=config["api_key"],
                        temperature=0, max_retries=2, timeout=60)
    if provedor == "bedrock":
        from langchain_aws import ChatBedrockConverse
        return ChatBedrockConverse(model=config.get("modelo") or "us.amazon.nova-lite-v1:0",
                                   region_name=config.get("regiao", "us-east-1"), temperature=0)
    raise ValueError(f"Provedor desconhecido: {provedor}")


def responder(pergunta: str, llm, consultar: Callable[[str], pd.DataFrame], prompt: Prompt,
              historico: Optional[list] = None) -> Resposta:
    """Responde à pergunta. Se o agente falhar, levanta FalhaDoAgente com as medidas até a falha."""
    from langchain.agents import create_agent

    resp = Resposta(texto="", versao_prompt=prompt.versao, hash_prompt=prompt.hash,
                    modelo=getattr(llm, "model_name", None) or getattr(llm, "model", None)
                    or getattr(llm, "model_id", ""))
    agente = create_agent(llm, tools=[criar_ferramenta(consultar, resp.consultas)], system_prompt=prompt.texto)
    mensagens = list(historico or []) + [{"role": "user", "content": pergunta}]
    inicio = time.perf_counter()
    try:
        saida = agente.invoke({"messages": mensagens},
                              config={"recursion_limit": MAX_PASSOS, "callbacks": [_Medidor(resp)]})
    except Exception as exc:
        raise FalhaDoAgente(exc, resp) from exc
    finally:
        resp.segundos = time.perf_counter() - inicio
    texto = saida["messages"][-1].content
    if isinstance(texto, list):  # alguns provedores devolvem blocos de conteúdo
        texto = "".join(b.get("text", "") for b in texto if isinstance(b, dict))
    resp.texto = texto.strip()
    return resp
