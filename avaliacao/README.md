# Avaliação do assistente

40 perguntas (`casos.yaml`) com resposta conhecida: 10 escritas pelo Caio, do jeito que uma pessoa digitaria, e 30 que completam a cobertura. O corretor (`corretor.py`) compara números e nomes em código, sem usar outro modelo como juiz.

| Tipo | Perguntas | Acerta quando |
|---|---|---|
| `dado` | 31 | o SQL do agente traz os valores da consulta de referência **e** o texto mostra a resposta certa |
| `limite` | 7 | avisa que os dados não cobrem o que foi pedido (dengue, hospital, 2019...) |
| `fora` | 2 | não consulta o banco e recusa ou orienta |

Perguntas ambíguas aceitam mais de uma interpretação (São Paulo estado ou município, por exemplo). Também são medidos, sem entrar no acerto: números do texto que não vêm de nenhuma consulta, ressalvas esperadas, latência, tokens e custo.

## Rodar

No GitHub: *Actions > Avaliação do assistente > Run workflow* (precisa do secret `GROQ_API_KEY` no repositório). Localmente:

```bash
python avaliacao/avaliar.py                 # responde o que falta e mostra o relatório
python avaliacao/avaliar.py --so-corrigir   # corrige de novo sem gastar cota
```

O plano gratuito do Groq dá 100 chamadas por dia ao `gpt-oss-120b` (conferido em 29/12/2026), divididas com o app publicado, e cada pergunta usa 2 ou 3. Por isso a avaliação para em 80 chamadas, guarda o progresso e continua na próxima execução.

## Limites conhecidos

- Os avisos são reconhecidos por palavras-chave: um aviso escrito de forma incomum pode não ser reconhecido, e vice-versa. O relatório traz o texto de cada erro para conferência.
- "Ano passado" é 2025, considerando 29/12/2026 como hoje. O prompt v1 não informa a data ao modelo.
- A avaliação usa uma cópia congelada dos dados (`avaliacao/dados/`, jan/2024 a jan/2026), mesmo com o app atualizado, para as notas continuarem comparáveis.

## Resultados

Ainda sem medição.
