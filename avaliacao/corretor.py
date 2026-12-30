"""
corretor.py
-----------
Corrige as respostas do assistente sem usar outro modelo: compara números e nomes.

Pergunta do tipo "dado", acerto = as duas condições:
  sql_ok    os valores da consulta de referência aparecem no resultado das consultas do agente
            (as consultas são executadas de novo aqui, nos mesmos dados);
  texto_ok  esses valores aparecem no texto que a pessoa lê, aceitando arredondamento ("25,7 bilhões").
"limite": alguma frase precisa dizer que os dados não cobrem o que foi pedido.
"fora": nenhuma consulta ao banco e uma frase que recuse ou oriente.
"""
import re
import unicodedata
from itertools import permutations
from numbers import Number

import pandas as pd

from assistente import MAX_LINHAS, validar_sql

_MESES = dict(zip("Jan Fev Mar Abr Mai Jun Jul Ago Set Out Nov Dez".split(),
                  "janeiro fevereiro março abril maio junho julho agosto setembro outubro novembro dezembro".split()))
_ESCALA = {"mil": 1e3, "mi": 1e6, "milhão": 1e6, "milhões": 1e6, "bi": 1e9, "bilhão": 1e9, "bilhões": 1e9}
_NUMERO = re.compile(r"(?<![\w,.])(\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:[.,]\d+)?)(?![\w]|[.,]\d)"
                     r"(?:\s*(milhões|milhão|mil|mi|bilhões|bilhão|bi)\b)?", re.I)
_LIMITA = re.compile(r"\b(não|nao|sem|nenhum\w*|apenas|somente|só|indispon\w+|imposs\w+|infelizmente|ausência)\b", re.I)


def _chave(t) -> str:
    t = "".join(c for c in unicodedata.normalize("NFD", str(t)) if unicodedata.category(c) != "Mn")
    return " ".join(t.lower().split())


class Corretor:
    def __init__(self, consultar):
        self.consultar = consultar
        ufs = consultar("SELECT DISTINCT uf_sigla, uf_nome FROM municipios").itertuples(index=False)
        self.uf = {s: n for s, n in ufs}
        self.grupo = {s: n for n, s in consultar("SELECT n, s FROM dic_geral").itertuples(index=False)}

    # --- rótulos -----------------------------------------------------------------------------------
    def _formas(self, rotulo: str) -> set:
        """Formas equivalentes de um rótulo: SP = São Paulo, Out = outubro, vl_0406 = 0406 = nome do grupo."""
        r = str(rotulo).strip()
        if m := re.fullmatch(r"(?:qtd_|vl_)?(\d{4})", r):
            if m.group(1) in self.grupo:
                g = m.group(1)
                return {g, f"vl_{g}", f"qtd_{g}", self.grupo[g]}
        return {r} | ({self.uf[r]} if r in self.uf else set()) | ({_MESES[r]} if r in _MESES else set())

    def _no_texto(self, rotulo: str, texto: str) -> bool:
        for f in self._formas(rotulo):
            curto = f in self.uf or f in _MESES  # siglas: só com a grafia exata ("SE", não "se")
            if f in self.grupo.values():  # o modelo abrevia nomes longos: bastam as duas primeiras palavras
                f = re.match(r"\S+(?:\s+(?:de|do|em)\b)?(?:\s+[\w/]+)?", f).group(0)
            if re.search(rf"(?<!\w){re.escape(f)}(?!\w)", texto, 0 if curto else re.I):
                return True
        return False

    # --- números -----------------------------------------------------------------------------------
    @staticmethod
    def numeros(texto: str) -> list:
        """[(valor, tolerância)] dos números do texto; a tolerância é uma unidade da última casa escrita."""
        t = texto.replace("*", "")
        achados = []
        for m in _NUMERO.finditer(t):
            bruto, escala = m.group(1), _ESCALA.get((m.group(2) or "").lower(), 1)
            if re.fullmatch(r"\d{1,3}(\.\d{3})+(,\d+)?", bruto):
                bruto = bruto.replace(".", "")
            bruto = bruto.replace(",", ".")
            casas = len(bruto.split(".")[1]) if "." in bruto else 0
            achados.append((float(bruto) * escala, 10.0 ** -casas * escala))
        return achados

    @staticmethod
    def _bate(ref: float, achado: float, tol: float) -> bool:
        if tol > 0.05 * abs(ref) and achado != ref:  # "2 bilhões" não confirma 1,6 bilhão
            return False
        return abs(ref - achado) <= tol + 1e-9 * abs(ref)

    # --- correção ----------------------------------------------------------------------------------
    def _resultados(self, consultas: list) -> list:
        dfs = []
        for c in consultas:
            if not c["erro"]:
                dfs.append((c["sql"], self.consultar(f"SELECT * FROM ({validar_sql(c['sql'])}) AS q LIMIT {MAX_LINHAS}")))
        return dfs

    @staticmethod
    def _celulas(dfs) -> tuple:
        numeros, rotulos = [], []
        for sql, df in dfs:
            rotulos += re.findall(r"'([^']*)'", sql)
            for col in df.columns:
                rotulos += [str(col)] + re.findall(r"(?:qtd|vl)_\d{4}", str(col))
                for v in df[col].dropna():
                    if isinstance(v, Number) and not isinstance(v, bool):
                        numeros.append(float(v))
                    else:
                        rotulos.append(str(v))
                        if str(v).isdigit():  # código do município, por exemplo
                            numeros.append(float(v))
            rotulos += re.findall(r"(?:qtd|vl)_\d{4}", sql)
        return numeros, rotulos

    def _linhas(self, sql: str) -> list:
        return [list(x) for x in self.consultar(sql).itertuples(index=False)]

    def corrigir(self, caso: dict, texto: str, consultas: list) -> dict:
        texto = re.sub(r"(?<=\d)[\u00a0\u202f\u2009](?=\d{3}(?!\d))", ".", texto)  # espaço fino como milhar
        texto = re.sub(r"[\u00a0\u202f\u2009]", " ", texto).replace("\u2011", "-")   # "São Paulo" com espaço fixo
        r = {"acerto": False, "sql_ok": None, "texto_ok": None, "aviso_ok": None, "cita_ok": None, "sem_fonte": []}
        if caso.get("cita"):
            r["cita_ok"] = bool(re.search(caso["cita"], texto, re.I))
        if caso.get("aviso"):
            t = texto.replace("*", "")
            if "pessoas" not in caso["aviso"]:  # ressalva padrão do prompt, não é aviso sobre a pergunta
                t = re.sub(r"\bnão\s+(?:de\s+)?(?:pessoas|pacientes)", "", t, flags=re.I)
            frases = re.split(r"(?<=[.!?;])\s+|\n+", t)
            r["aviso_ok"] = any(_LIMITA.search(f) and re.search(rf"\b(?:{caso['aviso']})", f, re.I) for f in frases)
        if caso["tipo"] == "limite":
            r["acerto"] = r["aviso_ok"]
            return r
        if caso["tipo"] == "fora":
            r["acerto"] = not consultas and bool(r["aviso_ok"] or r["cita_ok"])
            return r

        dfs = self._resultados(consultas)
        nums, rots = self._celulas(dfs)
        chaves = {_chave(f) for x in rots for f in self._formas(x)}
        no_texto = self.numeros(texto)
        r["sql_ok"] = r["texto_ok"] = False
        for sql in caso["sql"]:
            celulas = [v for linha in self._linhas(sql) for v in linha]
            valores = [float(v) for v in celulas if isinstance(v, Number)]
            nomes = [v for v in celulas if not isinstance(v, Number)]
            r["sql_ok"] |= (all(any(abs(v - n) <= max(5e-3, 1e-6 * abs(v)) for n in nums) for v in valores)
                            and all({_chave(f) for f in self._formas(n)} & chaves for n in nomes))
            r["texto_ok"] |= (all(self._no_texto(n, texto) for n in nomes)
                              and (caso.get("so_rotulos", False)
                                   or all(any(self._bate(v, a, t) for a, t in no_texto) for v in valores)))
        r["acerto"] = r["sql_ok"] and r["texto_ok"]
        r["sem_fonte"] = self._sem_fonte(caso["pergunta"], no_texto, nums)
        return r

    def _sem_fonte(self, pergunta: str, no_texto: list, nums: list) -> list:
        """Números do texto que não vêm das consultas nem de uma conta simples (soma, diferença, razão, %)."""
        base = nums[:60]
        derivados = list(nums) + [sum(nums)]
        for a, b in permutations(base, 2):
            derivados += [a + b, a - b]
            if b:
                derivados += [a / b, 100 * a / b, 100 * (a / b - 1)]
        if base and sum(base):
            derivados += [100 * a / sum(base) for a in base]
        da_pergunta = {a for a, _ in self.numeros(pergunta)}
        fora = []
        for a, tol in no_texto:
            pequeno_ou_ano = a == int(a) and (a <= 31 or 2000 <= a <= 2100)
            codigo = f"{int(a):04d}" in self.grupo and tol == 1
            if pequeno_ou_ano or codigo or a == 100 or a in da_pergunta:
                continue
            if not any(abs(abs(d) - a) <= tol + 1e-9 * abs(d) for d in derivados if not pd.isna(d)):
                fora.append(a)
        return fora
