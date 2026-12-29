"""
registro_logs.py
----------------
Registro das conversas do assistente na tabela agente_logs do PostgreSQL, com um CSV local como
reserva. Cada linha guarda a pergunta, a resposta e as medidas da execução (COLUNAS_MEDIDAS):
modelo, versão do prompt, tokens, custo estimado, latência, SQL executado, recusas da trava e erros.

As colunas de medidas são acrescentadas à tabela que já existe e aceitam NULL: as linhas antigas
ficam como estavam. Se o usuário do banco não puder alterar a tabela, a conversa é gravada com as
colunas disponíveis e a interface avisa.

A versão anterior usava `st.connection("postgresql")` e, quando a gravação falhava, só fazia
um print: o usuário via a resposta normalmente e o log se perdia sem aviso. Aqui:
- o engine é montado explicitamente a partir do bloco [connections.postgresql] dos secrets,
  com timeout de conexão (um banco inacessível não trava a resposta);
- o resultado da gravação é devolvido para a interface, que mostra onde o log foi parar e,
  se o banco falhou, o motivo (sem expor credenciais);
- a falha também vai para o log do servidor (Streamlit Cloud > Manage app > Logs).
"""
import csv
import datetime
import json
import logging
import threading
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

import streamlit as st
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import URL

from custos import custo_estimado

LOG_LOCAL = Path(__file__).parent / "logs" / "agente_logs.csv"
_CAMPOS = ("host", "database", "username", "password")
_log = logging.getLogger("aih_sus.logs")
_FUSO = ZoneInfo("America/Sao_Paulo")  # o servidor do Streamlit Cloud usa UTC
_trava_csv = threading.Lock()

COLUNAS_MEDIDAS = {
    "resposta_id": "TEXT",                # igual na resposta original e nas repetições vindas do cache
    "situacao": "TEXT",                   # ok | erro
    "erro": "TEXT",
    "modelo": "TEXT",
    "versao_prompt": "TEXT",
    "hash_prompt": "TEXT",
    "cache_app": "BOOLEAN",               # resposta repetida: nada foi executado, tokens e custo = 0
    "latencia_s": "DOUBLE PRECISION",
    "chamadas_llm": "INTEGER",
    "tokens_entrada": "INTEGER",
    "tokens_entrada_cache": "INTEGER",    # parte de tokens_entrada lida do cache do provedor
    "tokens_saida": "INTEGER",
    "custo_estimado_usd": "DOUBLE PRECISION",
    "n_consultas": "INTEGER",
    "n_erros_sql": "INTEGER",             # erros do banco, sem contar as recusas
    "n_recusas": "INTEGER",               # consultas barradas pela trava de SQL
    "consultas": "JSONB",                 # [{sql, linhas, erro, recusada, segundos}]
}
_BASE = ["data_hora", "pergunta", "resposta"]


def _agora() -> datetime.datetime:
    """Horário de Brasília, sem fuso (a coluna data_hora é TIMESTAMP)."""
    return datetime.datetime.now(_FUSO).replace(tzinfo=None)


def medidas(resp, latencia_s: float, cache_app: bool = False, erro: Optional[str] = None) -> dict:
    """Medidas de uma Resposta (assistente.py), nas colunas de COLUNAS_MEDIDAS."""
    m = {"resposta_id": resp.id, "situacao": "erro" if erro else "ok", "erro": erro, "modelo": resp.modelo,
         "versao_prompt": resp.versao_prompt, "hash_prompt": resp.hash_prompt, "cache_app": cache_app,
         "latencia_s": round(latencia_s, 3)}
    if cache_app:  # o SQL e os tokens estão na linha original, com o mesmo resposta_id
        return {**m, "chamadas_llm": 0, "tokens_entrada": 0, "tokens_entrada_cache": 0, "tokens_saida": 0,
                "custo_estimado_usd": 0.0, "n_consultas": 0, "n_erros_sql": 0, "n_recusas": 0, "consultas": "[]"}
    recusas = sum(c.recusada for c in resp.consultas)
    return {**m, "chamadas_llm": resp.chamadas_llm, "tokens_entrada": resp.tokens_entrada,
            "tokens_entrada_cache": resp.tokens_entrada_cache, "tokens_saida": resp.tokens_saida,
            "custo_estimado_usd": custo_estimado(resp.modelo, resp.tokens_entrada, resp.tokens_saida,
                                                 resp.tokens_entrada_cache),
            "n_consultas": len(resp.consultas), "n_recusas": recusas,
            "n_erros_sql": sum(c.erro is not None for c in resp.consultas) - recusas,
            "consultas": json.dumps([asdict(c) for c in resp.consultas], ensure_ascii=False)}


@dataclass
class ResultadoLog:
    destino: str               # "postgresql", "arquivo local" ou "nenhum"
    erro: Optional[str] = None  # motivo da falha no PostgreSQL, se houve
    aviso: Optional[str] = None  # gravou no PostgreSQL, mas sem todas as medidas


def config_postgres() -> Optional[dict]:
    """Bloco [connections.postgresql] dos secrets, ou None se não existir ou estiver incompleto."""
    try:
        cfg = dict(st.secrets["connections"]["postgresql"])
    except Exception:
        return None
    return cfg if all(cfg.get(c) for c in _CAMPOS) else None


def destino_configurado() -> str:
    return "postgresql" if config_postgres() else "arquivo local"


@st.cache_resource(show_spinner=False)
def _engine(host: str, port: int, database: str, username: str, password: str):
    url = URL.create("postgresql+psycopg2", username=username, password=password,
                     host=host, port=port, database=database)
    eng = create_engine(url, pool_pre_ping=True, pool_size=1, max_overflow=1,
                        connect_args={"connect_timeout": 5})
    # uma vez por processo
    with eng.begin() as con:
        con.execute(text("""CREATE TABLE IF NOT EXISTS agente_logs (
                                id SERIAL PRIMARY KEY, data_hora TIMESTAMP, pergunta TEXT, resposta TEXT)"""))
    faltam = [c for c in COLUNAS_MEDIDAS if c not in _colunas(eng)]
    if faltam:
        try:
            with eng.begin() as con:
                con.execute(text("SET LOCAL lock_timeout = '5s'"))
                con.execute(text("ALTER TABLE agente_logs " + ", ".join(
                    f"ADD COLUMN IF NOT EXISTS {c} {COLUNAS_MEDIDAS[c]}" for c in faltam)))
        except Exception as exc:  # ex.: o usuário não é dono da tabela
            _log.warning("agente_logs sem as colunas de medidas: %s", str(exc).strip().splitlines()[0][:200])
    return eng, _colunas(eng)


def _colunas(eng) -> set:
    return {c["name"] for c in inspect(eng).get_columns("agente_logs")}


def _gravar_postgres(cfg: dict, linha: dict) -> Optional[str]:
    """Grava a linha; devolve um aviso se faltaram colunas de medidas na tabela."""
    eng, existentes = _engine(str(cfg["host"]), int(cfg.get("port", 5432)), str(cfg["database"]),
                              str(cfg["username"]), str(cfg["password"]))
    cols = [c for c in linha if c in existentes]
    valores = [f"CAST(:{c} AS JSONB)" if COLUNAS_MEDIDAS.get(c) == "JSONB" else f":{c}" for c in cols]
    with eng.begin() as con:
        con.execute(text(f"INSERT INTO agente_logs ({', '.join(cols)}) VALUES ({', '.join(valores)})"),
                    {c: linha[c] for c in cols})
    faltam = len(linha) - len(cols)
    return f"{faltam} coluna(s) de medidas não existem em agente_logs" if faltam else None


def _gravar_csv(linha: dict) -> bool:
    cabecalho = _BASE + list(COLUNAS_MEDIDAS)
    linha = {**linha, "data_hora": linha["data_hora"].isoformat(timespec="seconds")}
    try:
        with _trava_csv:
            LOG_LOCAL.parent.mkdir(exist_ok=True)
            antigas = None if LOG_LOCAL.exists() else []
            if antigas is None:
                with LOG_LOCAL.open(encoding="utf-8", newline="") as f:
                    leitor = csv.DictReader(f)
                    if leitor.fieldnames != cabecalho:  # arquivo da versão anterior: ganha as colunas novas
                        antigas = [{c: a.get(c) for c in cabecalho} for a in leitor]
            if antigas is not None:
                novo = LOG_LOCAL.with_suffix(".tmp")
                with novo.open("w", encoding="utf-8", newline="") as f:
                    w = csv.DictWriter(f, cabecalho)
                    w.writeheader()
                    w.writerows(antigas)
                novo.replace(LOG_LOCAL)
            with LOG_LOCAL.open("a", encoding="utf-8", newline="") as f:
                csv.DictWriter(f, cabecalho).writerow(linha)
        return True
    except OSError as exc:
        _log.warning("Log local falhou: %s", exc)
        return False


def salvar_log(pergunta: str, resposta: str, medidas: Optional[dict] = None) -> ResultadoLog:
    """Grava no PostgreSQL se configurado; se não houver configuração ou a gravação falhar, no CSV local."""
    linha = {"data_hora": _agora(), "pergunta": pergunta, "resposta": resposta, **(medidas or {})}
    cfg = config_postgres()
    erro = None
    if cfg:
        try:
            return ResultadoLog("postgresql", aviso=_gravar_postgres(cfg, linha))
        except Exception as exc:
            # a mensagem do driver traz host/porta, nunca a senha
            erro = f"{type(exc).__name__}: {str(exc).strip().splitlines()[0][:200]}"
            _log.warning("Log no PostgreSQL falhou: %s", erro)
            _engine.clear()  # próxima tentativa recria o engine (ex.: secrets corrigidos)
    destino = "arquivo local" if _gravar_csv(linha) else "nenhum"
    return ResultadoLog(destino, erro)
