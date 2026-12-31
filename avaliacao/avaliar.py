"""
avaliar.py
----------
Roda o conjunto de avaliação contra o assistente e corrige as respostas (corretor.py).

    python avaliacao/avaliar.py                    # responde o que falta e mostra o relatório
    python avaliacao/avaliar.py --casos caio-01    # só alguns
    python avaliacao/avaliar.py --so-corrigir      # corrige de novo o que já foi respondido, sem gastar cota

Precisa de GROQ_API_KEY no ambiente ou em .streamlit/secrets.toml. O plano gratuito tem poucas chamadas
por dia, divididas com o app publicado: a avaliação para em --max-chamadas ou quando a cota acaba, guarda o
que já fez e continua dali na próxima execução.
"""
import argparse
import json
import os
import re
import statistics
import sys
import tempfile
import time
import tomllib
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(RAIZ), str(RAIZ / "avaliacao")]

import duckdb  # noqa: E402
import yaml  # noqa: E402  (vem com o langchain-core)

from assistente import VERSAO_PROMPT, FalhaDoAgente, criar_llm, montar_prompt, responder  # noqa: E402
from corretor import Corretor  # noqa: E402
from custos import custo_estimado  # noqa: E402
from dados import criar_views  # noqa: E402

CASOS = RAIZ / "avaliacao" / "casos.yaml"
SAIDA = RAIZ / "avaliacao" / "resultados"
TOKENS_POR_MINUTO, CHAMADAS_POR_MINUTO = 8000, 10  # plano gratuito do Groq para o gpt-oss-120b


# Os dados do app ganham meses novos, e o DATASUS revisa os antigos. A avaliação usa uma cópia congelada (jan/2024 a
# jan/2026, como carregados do PostgreSQL), para as notas de versões diferentes continuarem comparáveis.
_BANCO = duckdb.connect(str(criar_views(Path(tempfile.mkdtemp()) / "avaliacao.duckdb",
                                        RAIZ / "avaliacao" / "dados")), read_only=True)


def consultar(sql: str):
    with _BANCO.cursor() as cur:
        return cur.execute(sql).df()


def carregar_casos() -> list:
    return yaml.safe_load(CASOS.read_text(encoding="utf-8"))


def _api_key():
    if chave := os.environ.get("GROQ_API_KEY"):
        return chave
    arquivo = RAIZ / ".streamlit" / "secrets.toml"
    return tomllib.loads(arquivo.read_text(encoding="utf-8")).get("GROQ_API_KEY") if arquivo.exists() else None


def _espera_da_cota(exc: Exception):
    """None = não é cota; 0 = cota do dia (parar); outro = segundos até tentar de novo."""
    if "RateLimit" not in type(exc).__name__ and "429" not in str(exc):
        return None
    if re.search(r"per day|\bRPD\b|\bTPD\b", str(exc)):
        return 0
    cabecalhos = getattr(getattr(exc, "response", None), "headers", {})
    return min(float(cabecalhos.get("retry-after", 60)), 120) + 1


def executar(caso: dict, llm, prompt) -> tuple:
    """(registro ou None se a cota do dia acabou, chamadas feitas)."""
    chamadas = 0
    for _ in range(4):
        erro = None
        try:
            resp = responder(caso["pergunta"], llm, consultar, prompt)
        except FalhaDoAgente as f:
            resp, erro = f.parcial, str(f)[:500]
            espera = _espera_da_cota(f.causa)
            if espera is not None:
                chamadas += resp.chamadas_llm
                if espera == 0:
                    print(f"   {str(f.causa)[:400]}")  # diz qual limite acabou (chamadas ou tokens)
                    return None, chamadas
                print(f"   limite por minuto; esperando {espera:.0f}s", flush=True)
                time.sleep(espera)
                continue
            # erro do agente ou do modelo conta como erro do assistente; chave ou rede, não
            if not re.search(r"GraphRecursion|BadRequest", type(f.causa).__name__):
                raise
        chamadas += resp.chamadas_llm
        return {"id": caso["id"], "pergunta": caso["pergunta"], "texto": resp.texto, "erro": erro,
                "consultas": [asdict(c) for c in resp.consultas], "segundos": round(resp.segundos, 2),
                "modelo": resp.modelo, "versao_prompt": resp.versao_prompt, "hash_prompt": resp.hash_prompt,
                "chamadas_llm": resp.chamadas_llm, "tokens_entrada": resp.tokens_entrada,
                "tokens_entrada_cache": resp.tokens_entrada_cache, "tokens_saida": resp.tokens_saida}, chamadas
    return None, chamadas


def relatorio(casos: list, registros: dict, corretor: Corretor) -> str:
    feitos = [(c, registros[c["id"]]) for c in casos if c["id"] in registros]
    if not feitos:
        return "Nenhum caso respondido ainda."
    notas = {c["id"]: corretor.corrigir(c, r["texto"], r["consultas"]) for c, r in feitos}
    acertos = sum(n["acerto"] for n in notas.values())
    reg = feitos[0][1]
    pct = lambda a, b: f"{a}/{b} ({100 * a / b:.0f}%)" if b else "–"  # noqa: E731
    conta = lambda campo, ids: pct(sum(bool(notas[i][campo]) for i in ids), len(ids))  # noqa: E731
    dado = [c["id"] for c, _ in feitos if c["tipo"] == "dado"]
    cita = [c["id"] for c, _ in feitos if c["tipo"] == "dado" and c.get("cita")]
    custo = [custo_estimado(r["modelo"], r["tokens_entrada"], r["tokens_saida"], r["tokens_entrada_cache"]) for _, r in feitos]
    L = [f"## Avaliação: {reg['modelo']}, prompt {reg['versao_prompt']} ({reg['hash_prompt']})", "",
         f"**Acerto: {pct(acertos, len(feitos))}**" + ("" if len(feitos) == len(casos)
                                                      else f" — PARCIAL, faltam {len(casos) - len(feitos)} casos"), "",
         "| Medida | Resultado |", "|---|---|",
         f"| SQL bate com a referência (perguntas de dado) | {conta('sql_ok', dado)} |",
         f"| Texto traz a resposta certa (perguntas de dado) | {conta('texto_ok', dado)} |",
         f"| Diz a ressalva ou o grupo usado, quando se espera | {conta('cita_ok', cita)} |",
         f"| Respostas com algum número sem fonte (perguntas de dado) | {conta('sem_fonte', dado)} |",
         f"| Falhas do agente | {pct(sum(bool(r['erro']) for _, r in feitos), len(feitos))} |",
         f"| Latência mediana / pior | {statistics.median(r['segundos'] for _, r in feitos):.1f}s / {max(r['segundos'] for _, r in feitos):.1f}s |",
         f"| Chamadas ao modelo | {sum(r['chamadas_llm'] for _, r in feitos)} |",
         f"| Tokens (entrada / saída) | {sum(r['tokens_entrada'] or 0 for _, r in feitos)} / {sum(r['tokens_saida'] or 0 for _, r in feitos)} |",
         f"| Custo estimado (tabela) | {'US$ %.4f' % sum(custo) if None not in custo else 'sem preço cadastrado'} |", "",
         "| Categoria | Acerto |", "|---|---|"]
    por_cat = defaultdict(list)
    for c, _ in feitos:
        por_cat[c["categoria"]].append(c["id"])
    L += [f"| {cat} | {conta('acerto', ids)} |" for cat, ids in por_cat.items()]
    erros = [(c, r) for c, r in feitos if not notas[c["id"]]["acerto"]]
    if erros:
        L += ["", "### Erros"]
    for c, r in erros:
        n = notas[c["id"]]
        motivo = r["erro"] or {"dado": f"SQL {'ok' if n['sql_ok'] else 'não bate'}, texto {'ok' if n['texto_ok'] else 'não bate'}",
                               "limite": "não avisou que os dados não respondem",
                               "fora": "consultou o banco ou não recusou"}[c["tipo"]]
        L += ["", f"**{c['id']}** — {c['pergunta']}", f"- Motivo: {motivo}",
              *[f"- SQL: `{' '.join(q['sql'].split())}`" + (f" → {q['erro']}" if q["erro"] else "") for q in r["consultas"]],
              "- Resposta: " + (" ".join(r["texto"].split())[:700] or "(vazia)")]
    return "\n".join(L)


def main() -> None:
    ap = argparse.ArgumentParser(description="Avaliação do assistente")
    ap.add_argument("--casos", nargs="*", help="ids (padrão: todos)")
    ap.add_argument("--versao", default=VERSAO_PROMPT, help="versão do prompt")
    ap.add_argument("--modelo", default="openai/gpt-oss-120b")
    ap.add_argument("--max-chamadas", type=int, default=80, help="teto por execução; o resto da cota fica para o app")
    ap.add_argument("--so-corrigir", action="store_true")
    a = ap.parse_args()

    casos = [c for c in carregar_casos() if not a.casos or c["id"] in a.casos]
    prompt = montar_prompt(consultar, a.versao)
    SAIDA.mkdir(exist_ok=True)
    base = SAIDA / f"{a.modelo.split('/')[-1]}-{a.versao}-{prompt.hash}"
    arquivo = base.with_suffix(".jsonl")
    registros = {}
    if arquivo.exists():
        registros = {r["id"]: r for r in map(json.loads, arquivo.read_text(encoding="utf-8").splitlines())}
    # pergunta reescrita = responder de novo
    registros = {c["id"]: registros[c["id"]] for c in carregar_casos()
                 if c["id"] in registros and registros[c["id"]]["pergunta"] == c["pergunta"]}

    faltam = [] if a.so_corrigir else [c for c in casos if c["id"] not in registros]
    if faltam:
        if not (chave := _api_key()):
            sys.exit("Falta GROQ_API_KEY (ambiente ou .streamlit/secrets.toml).")
        llm = criar_llm({"provedor": "groq", "modelo": a.modelo, "api_key": chave})
        usadas = 0
        for i, caso in enumerate(faltam, 1):
            if usadas + 3 > a.max_chamadas:  # uma pergunta costuma usar 2 ou 3
                print(f"Teto de {a.max_chamadas} chamadas: rode de novo para continuar.")
                break
            inicio = time.monotonic()
            reg, n = executar(caso, llm, prompt)
            usadas += n
            if reg is None:
                print("Cota do Groq esgotada: rode de novo amanhã para continuar.")
                break
            with arquivo.open("a", encoding="utf-8") as f:
                f.write(json.dumps(reg, ensure_ascii=False) + "\n")
            registros[caso["id"]] = reg
            print(f"[{i}/{len(faltam)}] {caso['id']}: {reg['chamadas_llm']} chamadas, {reg['segundos']}s", flush=True)
            novos = (reg["tokens_entrada"] or 0) - reg["tokens_entrada_cache"] + (reg["tokens_saida"] or 0)
            ritmo = 60 * max(novos / TOKENS_POR_MINUTO, reg["chamadas_llm"] / CHAMADAS_POR_MINUTO)
            if i < len(faltam):
                time.sleep(max(0, ritmo - (time.monotonic() - inicio)))

    texto = relatorio(casos, registros, Corretor(consultar))
    base.with_suffix(".md").write_text(texto + "\n", encoding="utf-8")
    print("\n" + texto)


if __name__ == "__main__":
    main()
