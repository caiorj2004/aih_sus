"""
coleta.py
---------
Robô que coleta no TabNet (DATASUS) os procedimentos do SIH/SUS por município e grava cada tabela no
SQLite de staging, uma por mês e métrica (ex.: Jan_2026_Quantidade_aprovada).

    python extracao/coleta.py                                  # jan/2024 até o mês mais recente do site
    python extracao/coleta.py --novos                          # meses que o app não tem e os 6 últimos que ele tem
    python extracao/coleta.py --inicio Fev/2026 --fim Out/2026 # um intervalo
    python extracao/coleta.py --visivel                        # mostra o navegador

Pode ser interrompido: na próxima execução, só busca as tabelas que faltam (--refazer busca todas).
As tabelas ficam como vieram do site, em texto ("-" = zero, vírgula decimal); staging.py faz o tratamento.
"""
import argparse
import asyncio
import re
import sqlite3
import sys
from io import StringIO
from pathlib import Path

import pandas as pd
from playwright.async_api import Page, async_playwright

BANCO = Path(__file__).parent / "hospitalar.db"
DADOS_APP = Path(__file__).parent.parent / "data" / "aih_qtd.parquet"
URL = "http://tabnet.datasus.gov.br/cgi/deftohtm.exe?sih/cnv/spabr.def"
METRICAS = ["Quantidade aprovada", "Valor aprovado"]
MESES = "Jan Fev Mar Abr Mai Jun Jul Ago Set Out Nov Dez".split()
TENTATIVAS = 3
REVISAR = 6  # o DATASUS completa os meses recentes aos poucos: o último sai uns 7% menor (medido em 31/12/2026)
MIN_MUNICIPIOS = 5000  # com "Exibir linhas zeradas" vêm todos (5.571); menos que isso = resposta incompleta


def nome_tabela(mes: str, metrica: str) -> str:
    """'Jan/2026' e 'Quantidade aprovada' viram 'Jan_2026_Quantidade_aprovada'."""
    return re.sub(r"[^a-zA-Z0-9]", "_", f"{mes}_{metrica}")


def intervalo(inicio: str, fim: str) -> list:
    """Meses de 'Jan/2024' a 'Jan/2026', inclusive."""
    def ordem(m):
        mes, ano = m.split("/")
        return int(ano) * 12 + MESES.index(mes)
    return [f"{MESES[n % 12]}/{n // 12}" for n in range(ordem(inicio), ordem(fim) + 1)]


def meses_do_app() -> list:
    """Meses que o app já tem, do mais antigo ao mais recente."""
    df = pd.read_parquet(DADOS_APP, columns=["ano", "mes"]).drop_duplicates()
    return sorted(df["mes"] + "/" + df["ano"], key=lambda m: (m[4:], MESES.index(m[:3])))


def ler_tabela(texto: str) -> pd.DataFrame:
    """Texto do <pre> em DataFrame só com as linhas de município (sem o total e o rodapé)."""
    linhas = texto.strip().splitlines() or [""]
    corpo = [x for x in linhas[1:] if re.match(r'"?\d{6} ', x) or "IGNORADO" in x]
    completa = any(re.match(r'"?Total', x) for x in linhas[1:])  # o total é a última linha da tabela
    if not linhas[0].lstrip('"').startswith("Município") or len(corpo) < MIN_MUNICIPIOS or not completa:
        raise ValueError(f"resposta inesperada do TabNet ({len(corpo)} municípios): {texto[:80]!r}")
    return pd.read_csv(StringIO("\n".join([linhas[0], *corpo])), sep=";", dtype=str)


async def consultar(page: Page, url: str, mes: str, metrica: str) -> pd.DataFrame:
    await page.goto(url, wait_until="networkidle")
    # Escolha pelo texto, não pela posição: a lista de períodos começa no mês mais recente e anda todo mês.
    # select_option deixa marcado só o que foi pedido (o mês mais recente vem pré-selecionado).
    await page.select_option("select#L", label="Município")
    await page.select_option("select#C", label="Subgrupo proced.")
    await page.select_option("select#I", label=metrica)
    await page.select_option("select#A", label=mes)
    # Os botões de formato repetem o mesmo id ("F"), então a busca é pelo value. O evento aciona o onclick da
    # página (selecao_sincrona) sem desmarcar a caixa, o que um clique de verdade faria.
    for valor in ("exibirlz", "prn"):  # linhas zeradas; colunas separadas por ";"
        await page.locator(f'input[value="{valor}"]').evaluate(
            "e => { e.checked = true; e.dispatchEvent(new Event('click', {bubbles: true})); }")
    async with page.expect_popup(timeout=60_000) as aba:  # o resultado abre em outra aba
        await page.locator('input[name="mostre"]').evaluate("e => e.click()")
    resultado = await aba.value
    try:
        # O TabNet envia a tabela aos poucos: sem esperar o fim, o texto vem cortado no meio de uma linha.
        await resultado.wait_for_load_state("load", timeout=180_000)
        return ler_tabela(await resultado.locator("pre").first.inner_text(timeout=30_000))
    finally:
        await resultado.close()


async def coletar(inicio: str, fim: str | None, banco: Path, url: str = URL, visivel: bool = False,
                  refazer: bool = False, pular=(), ultimos: int = 0, pausa: float = 2.0,
                  executavel: str | None = None) -> tuple:
    """Grava as tabelas no SQLite. Devolve (meses pedidos, tabelas que falharam). `fim` None = o mais recente."""
    con = sqlite3.connect(banco)
    existentes = {t for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    falhas = []
    try:
        async with async_playwright() as p:
            navegador = await p.chromium.launch(headless=not visivel, executable_path=executavel)
            page = await navegador.new_page()
            await page.goto(url, wait_until="networkidle")
            no_site = [t.strip() for t in await page.locator("select#A option").all_inner_texts()]
            if not no_site:
                raise RuntimeError("o formulário do TabNet não abriu ou mudou de estrutura")
            meses = [m for m in intervalo(inicio, fim or no_site[0]) if m not in pular][-ultimos:]
            if ausentes := [m for m in meses if m not in no_site]:
                raise ValueError(f"meses que não estão no TabNet: {', '.join(ausentes)}")
            pedidos = [(m, x) for m in meses for x in METRICAS if refazer or nome_tabela(m, x) not in existentes]
            print(f"mais recente no site: {no_site[0]}; {len(meses)} meses pedidos, {len(pedidos)} tabelas a coletar")
            for mes, metrica in pedidos:
                tabela = nome_tabela(mes, metrica)
                for tentativa in range(1, TENTATIVAS + 1):
                    try:
                        df = await consultar(page, url, mes, metrica)
                        df.to_sql(tabela, con, if_exists="replace", index=False)
                        print(f"{tabela}: {len(df)} linhas, {len(df.columns)} colunas", flush=True)
                        break
                    except Exception as exc:
                        print(f"{tabela}: tentativa {tentativa} falhou: {str(exc).splitlines()[0][:200]}", flush=True)
                        await asyncio.sleep(pausa * tentativa)
                else:
                    falhas.append(tabela)
                await asyncio.sleep(pausa)  # sem pressa: o servidor é público e lento
            await navegador.close()
    finally:
        con.close()
    return meses, falhas


def main() -> None:
    ap = argparse.ArgumentParser(description="Coleta o SIH/SUS no TabNet")
    ap.add_argument("--inicio", default="Jan/2024")
    ap.add_argument("--fim", help="padrão: o mês mais recente do site")
    ap.add_argument("--novos", action="store_true", help=f"meses que não estão em data/ e os {REVISAR} últimos que estão")
    ap.add_argument("--ultimos", type=int, default=0, help="só os N últimos do intervalo")
    ap.add_argument("--banco", type=Path, default=BANCO)
    ap.add_argument("--visivel", action="store_true", help="mostra o navegador")
    ap.add_argument("--refazer", action="store_true", help="busca de novo o que já está no banco")
    a = ap.parse_args()
    _, falhas = asyncio.run(coletar(a.inicio, a.fim, a.banco, visivel=a.visivel, refazer=a.refazer,
                                    pular=meses_do_app()[:-REVISAR] if a.novos else (), ultimos=a.ultimos))
    if falhas:
        sys.exit(f"{len(falhas)} tabelas não foram coletadas (rode de novo): {', '.join(falhas)}")


if __name__ == "__main__":
    main()
