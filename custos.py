"""
custos.py
---------
Custo estimado de uma resposta, a partir dos tokens e do preço de tabela do modelo.

É uma estimativa do que a resposta custaria no plano pago: no plano gratuito do Groq a cobrança é
zero. O valor é calculado na hora e gravado no log; mudar a tabela não altera os registros antigos.
"""
from typing import Optional

# US$ por 1 milhão de tokens: (entrada, entrada em cache do provedor, saída).
# Conferido em 29/12/2026. Groq: console.groq.com/docs/models (preços em vigor desde 01/12/2026).
# Nova Lite: preço nas regiões dos EUA, por catálogos de terceiros; confirme em aws.amazon.com/bedrock/pricing.
PRECOS = {
    "openai/gpt-oss-120b": (0.33, 0.17, 0.71),
    "us.amazon.nova-lite-v1:0": (0.06, 0.015, 0.24),
}


def custo_estimado(modelo: str, entrada: Optional[int], saida: Optional[int],
                   entrada_cache: int = 0) -> Optional[float]:
    """Custo em US$, ou None se o preço do modelo ou os tokens não são conhecidos (nunca um zero falso)."""
    if modelo not in PRECOS or entrada is None or saida is None:
        return None
    p_entrada, p_cache, p_saida = PRECOS[modelo]
    return ((entrada - entrada_cache) * p_entrada + entrada_cache * p_cache + saida * p_saida) / 1_000_000
