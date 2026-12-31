"""TabNet local para os testes: o formulário real (salvo em 31/12/2026, sem as listas de filtros) e respostas no
formato do site, montadas a partir de data/*.parquet."""
import html
import http.server
import re
import threading
import time
import urllib.parse
from pathlib import Path

import dados

MESES = "Jan Fev Mar Abr Mai Jun Jul Ago Set Out Nov Dez".split()
FORM = (Path(__file__).parent / "tabnet_form.html").read_text(encoding="utf-8").encode("latin1", "xmlcharrefreplace")


def texto_tabnet(ano: str, mes: str, valor: bool) -> str:
    """CSV como o TabNet devolve: "-" para zero, vírgula decimal, linhas IGNORADO, total e rodapé."""
    tabela, prefixo = ("aih_vl", "vl_") if valor else ("aih_qtd", "qtd_")
    nomes = dict(dados.consultar("SELECT s, n FROM dic_geral").itertuples(index=False))
    df = dados.consultar(f"SELECT * FROM {tabela} WHERE ano = '{ano}' AND mes = '{mes}' ORDER BY cod_municipio")
    cols = [c for c in df.columns if c.startswith(prefixo) and df[c].sum()]  # grupo sem registro não vira coluna

    def fmt(v):
        return "-" if not v else f"{v:.2f}".replace(".", ",") if valor else str(int(v))
    linhas = [";".join(['"Município"', *(f'"{c[-4:]} {nomes[c[-4:]]}"' for c in cols), '"Total"'])]
    linhas.append(";".join(['" MUNICIPIO IGNORADO - RO"', *["-"] * (len(cols) + 1)]))
    numeros = df[cols + ["total"]].astype(float)
    for cod, nome, vals in zip(df["cod_municipio"], df["municipio"], numeros.values.tolist()):
        linhas.append(";".join([f'"{cod} {nome}"', *map(fmt, vals)]))
    linhas.append(";".join(['"000000 Ignorado ou exterior"', *["-"] * (len(cols) + 1)]))
    linhas += [";".join(['"Total"', *map(fmt, numeros.sum())]), "&"]
    return "\n".join(linhas)


class Servidor(http.server.ThreadingHTTPServer):
    def __init__(self, falhar=0):
        super().__init__(("127.0.0.1", 0), _Pagina)
        self.pedidos, self.falhar = [], falhar
        self.url = f"http://127.0.0.1:{self.server_port}/cgi/deftohtm.exe?sih/cnv/spabr.def"
        threading.Thread(target=self.serve_forever, daemon=True).start()


class _Pagina(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _enviar(self, corpo: bytes):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=ISO-8859-1")
        self.send_header("Content-Length", str(len(corpo)))
        self.end_headers()
        self.wfile.write(corpo)

    def do_GET(self):
        self._enviar(FORM if "deftohtm" in self.path else b"")

    def do_POST(self):
        corpo = self.rfile.read(int(self.headers["Content-Length"])).decode()
        q = urllib.parse.parse_qs(corpo, encoding="latin1")
        self.server.pedidos.append({c: q.get(c) for c in ("Linha", "Coluna", "Incremento", "Arquivos", "formato", "zeradas")})
        if self.server.falhar:
            self.server.falhar -= 1
            return self._enviar(b"<pre>Servidor ocupado</pre>")
        aa, mm = re.search(r"(\d\d)(\d\d)\.dbf", q["Arquivos"][0]).groups()
        texto = texto_tabnet(f"20{aa}", MESES[int(mm) - 1], "Valor" in q["Incremento"][0])
        corpo = f"<pre>{html.escape(texto, quote=False)}</pre>".encode("latin1", "replace")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=ISO-8859-1")
        self.send_header("Content-Length", str(len(corpo)))
        self.end_headers()
        self.wfile.write(corpo[:20_000])  # o site real também manda a tabela aos poucos
        self.wfile.flush()
        time.sleep(1.5)
        self.wfile.write(corpo[20_000:])
