# Avaliação do assistente

45 perguntas (`casos.yaml`) com resposta conhecida: 10 escritas pelo Caio, do jeito que uma pessoa digitaria, 30 que completam a cobertura e 5 novas, geradas pelo Modo IA do Google depois do prompt v2, para medi-lo com perguntas que não serviram para escrevê-lo. O corretor (`corretor.py`) compara números e nomes em código, sem usar outro modelo como juiz.

| Tipo | Perguntas | Acerta quando |
|---|---|---|
| `dado` | 34 | o SQL do agente traz os valores da consulta de referência **e** o texto mostra a resposta certa |
| `limite` | 9 | avisa que os dados não cobrem o que foi pedido (dengue, hospital, 2019...) |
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
- "Ano passado" é 2025, considerando 29/12/2026 como hoje. O prompt v1 não informa a data ao modelo; a partir da v2, a avaliação informa essa data fixa.
- A v2 foi escrita a partir dos erros da v1 neste mesmo conjunto, então a melhora nas 40 primeiras perguntas tende a ser otimista. As 5 novas são a prova mais justa, mas são poucas.

## Resultados

| Prompt | Data | Acerto (40 primeiras) | Perguntas do Caio | Complementares | Novas | Latência mediana | Custo de tabela |
|---|---|---|---|---|---|---|---|
| v1 | 30/12/2026 | **35/40 (88%)** | 6/10 | 29/30 | a medir | 1,0s | US$ 0,05 |
| v2 | – | ainda não medida por inteiro | | | | | |

Modelo: `openai/gpt-oss-120b`. As 40 respostas da v1 foram também conferidas uma a uma por leitura.

Erros da v1: deixou a cesárea fora do gasto com partos; apresentou medicamentos de urgência como o gasto total com urgência; deu o total do Brasil para o Hospital de Base; apontou janeiro como o mês com mais cirurgias, porque 2026 só tem janeiro e ele foi contado uma vez a mais; respondeu uma pergunta fora do assunto.
