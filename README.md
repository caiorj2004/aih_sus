# aih_sus — Dashboard AIH SUS com assistente de IA 📊🤖

[![CI](https://github.com/caiorj2004/aih_sus/actions/workflows/ci.yml/badge.svg)](https://github.com/caiorj2004/aih_sus/actions/workflows/ci.yml)

Dashboard interativo em **Streamlit** sobre os procedimentos aprovados no **SIH/SUS** (DATASUS), com um **assistente de IA** que responde perguntas em português escrevendo e executando consultas SQL nos mesmos dados. Trabalho acadêmico do curso de Ciência de Dados e IA do IESB.

**App publicado:** https://aihsus-nf7jpftw8cba5pcupt6uoo.streamlit.app/

---

## Em resumo

| Camada | O que faz | Tecnologia |
|---|---|---|
| Extração | Robô assíncrono que preenche o formulário TabNet, um mês e uma métrica por vez, e captura a tabela gerada ([`extracao/`](extracao/README.md)) | Playwright |
| Staging e produção | Uma tabela por mês e métrica, limpeza (IGNORADO, código IBGE, separadores) e carga das matrizes `aih_qtd` e `aih_vl` com tipagem forte | SQLite → PostgreSQL (IESB) |
| Dados do app | Snapshot das tabelas de produção em Parquet, com municípios, UF e região do IBGE | `scripts/atualizar_dados.py` |
| Consulta | SQL direto sobre os Parquet, só com as colunas e linhas do recorte | DuckDB (somente leitura) |
| Dashboard | Filtros Ano → Mês → UF → Município (abre com todos os dados), KPIs com delta, estatísticas descritivas, 6 gráficos, export CSV | Streamlit + Plotly |
| Assistente | Agente com *tool calling* que consulta os dados e mostra cada SQL executado | LangChain `create_agent` + Groq |

---

## O que mudou na versão 2 (e por quê)

A versão publicada no semestre tinha três problemas, resolvidos aqui:

1. **"End of Service" no Streamlit Cloud (estouro de memória).** O app trazia do PostgreSQL as matrizes largas (cerca de 110 colunas) várias vezes por tela, o cache guardava uma cópia nova a cada combinação de filtros (sem limite), a aba de lista convertia cada célula em texto e o assistente copiava os Parquets inteiros para um SQLite em memória. Agora:
   * o **DuckDB** lê o Parquet do disco e devolve só o recorte, já com UF;
   * o recorte é carregado **uma vez** e compartilhado pelas abas, com no máximo 2 recortes em cache;
   * a tabela mostra as primeiras 1.000 linhas, e o CSV completo é gerado **só quando o botão é clicado**.

   Medido com o `AppTest` do Streamlit: o recorte padrão (DF, 2026) usa cerca de 310 MB, e o pior caso (Brasil inteiro, todos os anos, 139 mil linhas) fica em cerca de 760 MB, abaixo do limite de 1 GB.
2. **Credenciais que expiravam.** O assistente usava credenciais temporárias da AWS (STS, com `AWS_SESSION_TOKEN`) e parava com `ExpiredTokenException` até alguém renovar a chave no console; isso aparece na tabela `agente_logs`. O provedor padrão agora é o **Groq**, com plano gratuito e chave que não expira. O AWS Bedrock continua disponível como opção, com usuário IAM de chave permanente.
3. **Agente frágil.** O agente ReAct por texto (`zero-shot-react-description`, até 15 iterações) foi trocado por um agente com *tool calling* (`langchain.agents.create_agent`), que chama uma ferramenta de SQL com argumentos estruturados.

Também saíram a dependência do banco para abrir o app e o "modo offline" sem UF: os Parquets agora trazem município, UF e região. O delta dos KPIs também foi corrigido: ele procurava o mês anterior com abreviações em inglês ("Dec") e ficava vazio.

---

## Assistente de IA

* **Como responde:** o modelo recebe o esquema real das tabelas, os períodos disponíveis e o dicionário dos 54 grupos de procedimento, e escreve SQL que a ferramenta `consultar_sql` executa no DuckDB.
* **Transparência:** cada resposta mostra as consultas SQL executadas, o número de linhas, o tempo e o modelo. Dá para conferir de onde veio cada número.
* **Segurança:**
  * o banco é aberto em **modo somente leitura**;
  * a ferramenta aceita uma única instrução `SELECT`/`WITH`;
  * funções que leem arquivos ou variáveis de ambiente (`read_csv`, `glob`, `getenv`...) são bloqueadas;
  * o resultado é limitado a 200 linhas.
* **Prompt versionado:** o prompt de sistema fica em `prompts/sistema-vN.md`. Uma versão publicada não é editada (um teste garante isso), e cada resposta registra a versão usada. Como criar outra: [`prompts/README.md`](prompts/README.md).
* **Avaliação:** 40 perguntas com resposta conhecida medem o acerto de cada versão do prompt. Método e resultados: [`avaliacao/README.md`](avaliacao/README.md).
* **Cota gratuita:** há um limite de perguntas por sessão (padrão 15), e perguntas repetidas são respondidas do cache, sem nova chamada ao modelo.
* **Logs:** cada conversa vai para a tabela `agente_logs` do PostgreSQL (bloco `[connections.postgresql]` nos secrets) ou, sem esse bloco, para `logs/agente_logs.csv`. A aba do assistente mostra o destino; se a gravação no banco falhar, aparece um aviso com o motivo, o log vai para o CSV e a falha fica registrada nos logs do app.
* **O que é medido em cada resposta:** modelo, versão e hash do prompt, chamadas ao modelo, tokens de entrada e de saída, custo estimado, latência, SQL executado (com linhas, tempo e erro), recusas da trava de SQL, erros e acerto do cache do app. Quando o agente falha no meio, o que ele já gastou também é registrado. O custo é o preço de tabela do plano pago (`custos.py`); no plano gratuito a cobrança é zero. As linhas anteriores a essa mudança ficam com essas colunas vazias. `data_hora` está no horário de Brasília; até 29/12/2026, o app publicado gravava em UTC (3 horas a mais).

---

## Executar localmente

```bash
pip install -r requirements.txt
streamlit run app.py
```

O dashboard funciona sem nenhuma configuração. Para o assistente, copie `.streamlit/secrets.toml.example` para `.streamlit/secrets.toml` e preencha `GROQ_API_KEY` (gratuita em https://console.groq.com/keys).

Testes: `pip install pytest && pytest`. Os testes cobrem os totais conferidos com o PostgreSQL, a UF de todos os municípios, o banco somente leitura, a trava de SQL e o laço do agente com um modelo falso, que não gasta cota. A CI no GitHub Actions roda os testes e sobe o dashboard a cada push.

### Atualizar os dados

Quando o PostgreSQL receber meses novos:

```bash
python scripts/atualizar_dados.py --postgres "postgresql+psycopg2://usuario:senha@host:5432/banco"
```

O script regrava `data/` (matrizes em Parquet, municípios com UF e região, dicionário de procedimentos) e avisa se aparecer um município sem cadastro.

### Publicar no Streamlit Community Cloud

Aponte o app para o repositório `caiorj2004/aih_sus`, branch **`main`**, arquivo `app.py`, e cole o conteúdo do `secrets.toml` em *Settings > Secrets*. A CI testa em Python 3.12 e 3.14 (a versão que o Community Cloud usa hoje).

---

## Funcionalidades do dashboard

| Aba | Conteúdo |
|-----|----------|
| 🏠 Introdução | Descrição do projeto e do pipeline |
| 📋 Lista dos Dados Armazenados | KPIs com delta, tabela do recorte, export CSV, dicionário de variáveis |
| 📈 Estatísticas Descritivas | Média, desvio-padrão, percentis, variância, assimetria e curtose por coluna |
| 📊 Gráficos Analíticos | Série temporal, ranking Top 10 (município ou UF), scatter com correlação de Pearson/Spearman, treemap por categoria e heatmap sazonal (mês × ano ou mês × UF) |
| 🤖 Assistente IA | Perguntas em linguagem natural, com as consultas SQL exibidas |

---

## Estrutura

```
aih_sus/
├── app.py                       # Interface Streamlit
├── dados.py                     # DuckDB (somente leitura) sobre os Parquet; consultas do dashboard
├── assistente.py                # Agente de IA: prompt com esquema, ferramenta SQL com trava, Groq/Bedrock
├── pagina_chat.py               # Aba do assistente: limites, cache, exibição das consultas
├── registro_logs.py             # Registro das conversas e medidas: agente_logs (PostgreSQL) ou CSV local
├── avaliacao/                   # Conjunto de avaliação, corretor e execução
├── prompts/                     # Prompt de sistema, um arquivo por versão
├── extracao/                    # Robô do TabNet, staging em SQLite e carga no PostgreSQL
├── custos.py                    # Preço de tabela por modelo e custo estimado por resposta
├── scripts/atualizar_dados.py   # PostgreSQL (ou CSVs exportados) -> data/
├── data/
│   ├── aih_qtd.parquet          # quantidades aprovadas (município × mês × grupo de procedimento)
│   ├── aih_vl.parquet           # valores aprovados (R$)
│   ├── municipios.parquet       # municípios do IBGE com UF, região e coordenadas
│   └── dic_geral.csv            # grupos de procedimento (nome e código)
├── tests/                       # pytest
├── .github/workflows/ci.yml     # CI: testes + dashboard sobe sem erros
├── .streamlit/config.toml       # tema
├── .streamlit/secrets.toml.example
└── relatorio.tex                # relatório acadêmico do projeto
```

---

## Limitações conhecidas

* **Atualização:** a carga inicial (jan/2024 a jan/2026) veio do PostgreSQL do IESB. Os meses seguintes são coletados no TabNet por um workflow mensal e entram por PR. O DATASUS publica com cerca de dois meses de atraso e completa os meses recentes aos poucos: o último sai uns 7% menor do que será, então uma queda no mês mais recente pode não ser real.
* **Extração:** o robô e o staging estão em [`extracao/`](extracao/README.md). Dependem do formulário do TabNet, que pode mudar sem aviso.
* **Cota gratuita do Groq:** com muito uso simultâneo, o assistente pode responder que a cota foi atingida. O dashboard não é afetado.
* **Qualidade das respostas:** perguntas vagas ("problemas do coração") dependem da escolha do grupo de procedimento pelo modelo. O prompt pede que ele diga quais grupos usou, e as consultas ficam visíveis para conferência.
* **Logs no Streamlit Cloud:** sem PostgreSQL configurado, o CSV de logs se perde quando o app reinicia.
