"""
staging.py
----------
Junta as tabelas mensais do SQLite em aih_qtd e aih_vl, já limpas e com tipos numéricos, no mesmo SQLite.

    python extracao/staging.py

As tabelas mensais não são alteradas, então dá para rodar quantas vezes for preciso.
"""
import argparse
import re
import sqlite3
from pathlib import Path

import pandas as pd

BANCO = Path(__file__).parent / "hospitalar.db"
DESTINOS = {"aih_qtd": ("Quantidade_aprovada", "qtd_"), "aih_vl": ("Valor_aprovado", "vl_")}
CHAVES = ["ano", "mes", "cod_municipio", "municipio"]


def consolidar(con: sqlite3.Connection, metrica: str) -> pd.DataFrame:
    """Une os meses de uma métrica; grupo de procedimento que faltou em um mês fica vazio nele."""
    partes = []
    for (tabela,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name").fetchall():
        if m := re.fullmatch(rf"([A-Z][a-z]{{2}})_(\d{{4}})_{metrica}", tabela):
            df = pd.read_sql(f'SELECT * FROM "{tabela}"', con)
            df.insert(0, "ano", m.group(2))
            df.insert(1, "mes", m.group(1))
            partes.append(df)
    if not partes:
        raise ValueError(f"nenhuma tabela mensal de {metrica}: rode coleta.py antes")
    return pd.concat(partes, ignore_index=True)


def limpar_municipios_ignorados(df: pd.DataFrame) -> pd.DataFrame:
    return df[~df["Município"].str.contains("IGNORADO", case=False)].reset_index(drop=True)


def separar_codigo_municipio(df: pd.DataFrame) -> pd.DataFrame:
    """'110001 ALTA FLORESTA D'OESTE' vira cod_municipio e municipio."""
    partes = df["Município"].str.extract(r"^(\d{6})\s+(.*)$")
    if partes.isna().any(axis=None):
        raise ValueError(f"município fora do padrão: {df.loc[partes[0].isna(), 'Município'].unique()[:5]}")
    df = df.drop(columns="Município")
    df.insert(2, "cod_municipio", partes[0])
    df.insert(3, "municipio", partes[1].str.strip())
    return df


def padronizar_nomes_colunas(df: pd.DataFrame, prefixo: str) -> pd.DataFrame:
    """'0416 Cirurgia em oncologia' vira qtd_0416 ou vl_0416."""
    nomes = {c: "total" if c == "Total" else f"{prefixo}{c[:4]}" for c in df.columns if c not in CHAVES}
    df = df.rename(columns=nomes)
    return df[CHAVES + sorted(c for c in df.columns if c.startswith(prefixo)) + ["total"]]


def tratar_valores_numericos(df: pd.DataFrame, inteiro: bool) -> pd.DataFrame:
    """'-' vira 0 e a vírgula decimal vira ponto. Texto que não é número interrompe o processo:
    trocar o erro por zero já zerou a tabela de valores uma vez, sem aviso."""
    for c in df.columns.difference(CHAVES):
        texto = df[c].fillna("0").astype(str).str.strip().replace("-", "0")
        numeros = pd.to_numeric(texto.str.replace(",", "."), errors="raise")
        if inteiro and (texto.str.contains(r"[.,]").any()):
            raise ValueError(f"{c}: quantidade com separador, esperado inteiro")
        df[c] = numeros.astype("int64" if inteiro else "float64")
    return df


def conferir(df: pd.DataFrame, nome: str) -> None:
    """O que o TabNet garante: um registro por município e mês, e total igual à soma dos grupos."""
    if df.duplicated(["ano", "mes", "cod_municipio"]).any():
        raise ValueError(f"{nome}: município repetido no mesmo mês")
    grupos = df.drop(columns=[*CHAVES, "total"]).sum(axis=1)
    if ((grupos - df["total"]).abs() > 0.05).any():
        raise ValueError(f"{nome}: total diferente da soma dos grupos")


def montar(con: sqlite3.Connection, nome: str) -> pd.DataFrame:
    metrica, prefixo = DESTINOS[nome]
    df = limpar_municipios_ignorados(consolidar(con, metrica))
    df = padronizar_nomes_colunas(separar_codigo_municipio(df), prefixo)
    df = tratar_valores_numericos(df, inteiro=nome == "aih_qtd")
    conferir(df, nome)
    return df


def main() -> None:
    ap = argparse.ArgumentParser(description="Monta aih_qtd e aih_vl a partir das tabelas mensais")
    ap.add_argument("--banco", type=Path, default=BANCO)
    a = ap.parse_args()
    if not a.banco.exists():
        raise SystemExit(f"{a.banco} não existe: rode coleta.py antes")
    con = sqlite3.connect(a.banco)
    tabelas = {nome: montar(con, nome) for nome in DESTINOS}
    periodos = [set(zip(df["ano"], df["mes"])) for df in tabelas.values()]
    if periodos[0] != periodos[1]:
        raise SystemExit(f"meses que só têm uma das métricas: {sorted(periodos[0] ^ periodos[1])}")
    for nome, df in tabelas.items():
        df.to_sql(nome, con, if_exists="replace", index=False)
        print(f"{nome}: {len(df)} linhas, {len(periodos[0])} meses, total {df['total'].sum():,.2f}")
    con.close()


if __name__ == "__main__":
    main()
