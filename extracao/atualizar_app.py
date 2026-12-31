"""
atualizar_app.py
----------------
Leva para data/*.parquet os meses que estão em aih_qtd e aih_vl no SQLite (depois de staging.py): os novos são
acrescentados e os que o app já tem são trocados, porque o DATASUS completa os meses recentes aos poucos.

    python extracao/coleta.py --novos
    python extracao/staging.py
    python extracao/atualizar_app.py

Para sem gravar nada se aparecer algo que precisa de decisão: mês faltando no meio, município sem cadastro,
grupo de procedimento sem nome, total muito diferente do habitual ou mês que encolheu na revisão.
"""
import argparse
import sqlite3
from pathlib import Path

import pandas as pd

BANCO = Path(__file__).parent / "hospitalar.db"
DATA = Path(__file__).parent.parent / "data"
MESES = "Jan Fev Mar Abr Mai Jun Jul Ago Set Out Nov Dez".split()
TABELAS = ["aih_qtd", "aih_vl"]
VARIACAO_MAXIMA = 0.4  # o total do mês pode se afastar até 40% da mediana dos 12 meses anteriores


def _ordem(ano, mes) -> int:
    return int(ano) * 12 + MESES.index(mes)


def _periodos(df: pd.DataFrame) -> set:
    return {_ordem(a, m) for a, m in df[["ano", "mes"]].drop_duplicates().itertuples(index=False)}


def _nome(n: int) -> str:
    return f"{MESES[n % 12]}/{n // 12}"


def _totais(df: pd.DataFrame) -> pd.Series:
    t = df.groupby(["ano", "mes"])["total"].sum()
    t.index = [_ordem(a, m) for a, m in t.index]
    return t.sort_index()


def juntar(atual: pd.DataFrame, novo: pd.DataFrame) -> pd.DataFrame:
    """Dados atuais com os meses de `novo` acrescentados ou trocados."""
    entram = _periodos(novo)
    fica = atual[[_ordem(a, m) not in entram for a, m in zip(atual["ano"], atual["mes"])]]
    df = pd.concat([fica, novo], ignore_index=True)
    chaves = ["ano", "mes", "cod_municipio", "municipio"]
    numeros = [c for c in df.columns if c not in chaves]
    df[numeros] = df[numeros].fillna(0).astype({c: atual["total"].dtype for c in numeros})  # grupo ausente = zero
    return df[chaves + sorted(c for c in numeros if c != "total") + ["total"]]


def problemas(df: pd.DataFrame, atual: pd.DataFrame, novo: pd.DataFrame, municipios: set, grupos: set, nome: str) -> list:
    p = []
    periodos = sorted(_periodos(df))
    if faltam := sorted(set(range(periodos[0], periodos[-1] + 1)) - set(periodos)):
        p.append(f"{nome}: faltam meses no meio da série: {', '.join(map(_nome, faltam))}")
    if sem := sorted(set(df["cod_municipio"]) - municipios):
        p.append(f"{nome}: municípios sem cadastro em municipios.parquet: {', '.join(sem)}")
    if sem := sorted({c[-4:] for c in df.columns if c.startswith(("qtd_", "vl_"))} - grupos):
        p.append(f"{nome}: grupos sem nome em dic_geral.csv: {', '.join(sem)}")
    totais, antes = _totais(df), _totais(atual)
    for n in sorted(_periodos(novo)):
        base = totais[totais.index < n].tail(12).median()
        if n in antes and totais[n] < 0.98 * antes[n]:
            p.append(f"{nome}: {_nome(n)} encolheu na revisão, de {antes[n]:,.0f} para {totais[n]:,.0f}")
        elif abs(totais[n] / base - 1) > VARIACAO_MAXIMA:
            p.append(f"{nome}: total de {_nome(n)} ({totais[n]:,.0f}) foge do habitual ({base:,.0f})")
    return p


def atualizar(banco: Path, data: Path) -> list:
    """Grava os Parquet e devolve uma linha por mês que mudou (vazio = nada mudou)."""
    con = sqlite3.connect(banco)
    novos = {t: pd.read_sql(f"SELECT * FROM {t}", con) for t in TABELAS}
    con.close()
    municipios = set(pd.read_parquet(data / "municipios.parquet", columns=["cod_municipio"])["cod_municipio"])
    grupos = set(pd.read_csv(data / "dic_geral.csv", dtype=str)["s"])
    atuais = {t: pd.read_parquet(data / f"{t}.parquet") for t in TABELAS}
    prontos = {t: juntar(atuais[t], novos[t]) for t in TABELAS}
    erros = [e for t in TABELAS for e in problemas(prontos[t], atuais[t], novos[t], municipios, grupos, t)]
    if _periodos(novos["aih_qtd"]) != _periodos(novos["aih_vl"]):
        erros.append("quantidade e valor vieram com meses diferentes")
    if erros:
        raise SystemExit("Nada foi gravado:\n- " + "\n- ".join(erros))
    resumo = []
    (q0, q1), (v0, v1) = ((_totais(atuais[t]), _totais(prontos[t])) for t in TABELAS)
    for n in sorted(_periodos(novos["aih_qtd"])):
        if n not in q0:
            resumo.append(f"{_nome(n)}: novo, {q1[n]:,.0f} procedimentos, R$ {v1[n]:,.2f}")
        elif q0[n] != q1[n] or abs(v0[n] - v1[n]) > 0.005:
            resumo.append(f"{_nome(n)}: revisado, quantidade {q1[n] / q0[n] - 1:+.2%}, valor {v1[n] / v0[n] - 1:+.2%}")
    if resumo:
        for t in TABELAS:
            prontos[t].to_parquet(data / f"{t}.parquet", index=False, compression="zstd")
    return resumo


def main() -> None:
    ap = argparse.ArgumentParser(description="Atualiza os dados do app")
    ap.add_argument("--banco", type=Path, default=BANCO)
    a = ap.parse_args()
    if not a.banco.exists():
        raise SystemExit(f"{a.banco} não existe: rode coleta.py e staging.py antes")
    resumo = atualizar(a.banco, DATA)
    print("\n".join(f"- {r}" for r in resumo) if resumo else "nada mudou")


if __name__ == "__main__":
    main()
