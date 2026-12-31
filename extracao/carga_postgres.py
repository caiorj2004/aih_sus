"""
carga_postgres.py
-----------------
Envia aih_qtd e aih_vl do SQLite para o PostgreSQL com tipos definidos.

    set POSTGRES_URL=postgresql+psycopg2://usuario:senha@host:5432/banco    (Windows)
    python extracao/carga_postgres.py --substituir

--substituir apaga e recria as duas tabelas no destino. Sem ele, o script para se elas já existirem.
A URL vem do ambiente: não a escreva no código nem passe na linha de comando.
"""
import argparse
import os
import sqlite3
from pathlib import Path

import pandas as pd
from sqlalchemy import create_engine, inspect, types

BANCO = Path(__file__).parent / "hospitalar.db"
TABELAS = ["aih_qtd", "aih_vl"]


def tipos(df: pd.DataFrame, tabela: str) -> dict:
    numero = types.Integer() if tabela == "aih_qtd" else types.Numeric(20, 4)
    t = {c: numero for c in df.columns if c == "total" or c.startswith(("qtd_", "vl_"))}
    return {**t, "ano": types.CHAR(4), "mes": types.CHAR(3), "cod_municipio": types.CHAR(6), "municipio": types.Text()}


def carregar(banco: Path, url: str, substituir: bool = False) -> dict:
    """Linhas gravadas por tabela. As duas entram na mesma transação: ou carregam as duas, ou nenhuma."""
    con = sqlite3.connect(banco)
    dados = {t: pd.read_sql(f"SELECT * FROM {t}", con) for t in TABELAS}
    con.close()
    eng = create_engine(url)
    existentes = [t for t in TABELAS if inspect(eng).has_table(t)]
    if existentes and not substituir:
        raise SystemExit(f"já existem no destino: {', '.join(existentes)}. Use --substituir para apagar e recriar.")
    with eng.begin() as destino:
        for t, df in dados.items():
            df.to_sql(t, destino, if_exists="replace", index=False, chunksize=1000, dtype=tipos(df, t))
    eng.dispose()
    return {t: len(df) for t, df in dados.items()}


def main() -> None:
    ap = argparse.ArgumentParser(description="Carga no PostgreSQL")
    ap.add_argument("--banco", type=Path, default=BANCO)
    ap.add_argument("--substituir", action="store_true")
    a = ap.parse_args()
    url = os.environ.get("POSTGRES_URL")
    if not url:
        raise SystemExit("Defina POSTGRES_URL no ambiente.")
    for tabela, n in carregar(a.banco, url, a.substituir).items():
        print(f"{tabela}: {n} linhas gravadas")


if __name__ == "__main__":
    main()
