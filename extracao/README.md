# Extração e staging

Como os dados do projeto saíram do TabNet (DATASUS) e como são atualizados. O app lê só `data/*.parquet`.

| Etapa | Script | O que faz |
|---|---|---|
| 1. Coleta | `coleta.py` | Robô em Playwright que preenche o formulário do SIH/SUS e grava uma tabela por mês e métrica no SQLite `hospitalar.db` (na carga original, 25 meses × quantidade e valor = 50 tabelas) |
| 2. Staging | `staging.py` | Une as tabelas em `aih_qtd` e `aih_vl`, remove "IGNORADO", separa o código IBGE, padroniza as colunas e converte os números |
| 3. App | `atualizar_app.py` | Acrescenta os meses novos a `data/*.parquet` e troca os revisados, depois de conferir cadastro, meses faltando e totais fora do habitual |
| 3b. Banco (opcional) | `carga_postgres.py` | Envia as duas tabelas ao PostgreSQL com tipos definidos |

```bash
pip install -r extracao/requirements.txt
playwright install chromium

python extracao/coleta.py --novos     # sem --novos: de jan/2024 até o mês mais recente do site
python extracao/staging.py
python extracao/atualizar_app.py
```

## Atualização automática

O workflow *Atualização dos dados* roda todo dia 20: coleta os meses que faltam, refaz os 6 últimos, testa, mede a memória do app e abre uma PR com os dados. Nada vai para o app sem o merge. Também roda sob demanda, em *Actions > Atualização dos dados > Run workflow*. O PostgreSQL do IESB não é alterado.

Para abrir a PR, o repositório precisa da opção *Settings > Actions > General > Allow GitHub Actions to create and approve pull requests*.

**Por que refazer os últimos meses:** o DATASUS continua recebendo registros depois de publicar um mês. Comparando os dados coletados quando jan/2026 era o mês mais recente com o site em 31/12/2026, a quantidade cresceu 7,0% em jan/2026, 1,5% em dez/2025, 0,3% em nov/2025 e menos de 0,1% de set/2025 para trás; os meses de 2024 conferidos não mudaram. O mês mais recente do app, portanto, sempre parece menor do que será.

## Origem do código

`original/` guarda os scripts usados no trabalho acadêmico (1º semestre de 2026), como exportados do Colab, só sem o link do notebook: `coleta.py` (robô) e `aih_sql.py` (staging, carga no PostgreSQL e geração dos arquivos do app).

Os scripts desta pasta são a revisão desses originais, feita em dezembro de 2026. O que mudou:

- **Meses pelo nome, não pela posição.** O original pegava os 25 primeiros da lista, que começa no mês mais recente: em 31/12/2026 ele traria out/2024 a out/2026.
- **Falha não passa em silêncio.** O original seguia em frente quando um mês falhava. Agora há novas tentativas, a coleta retoma do que falta e termina com erro se algo não veio.
- **Texto inesperado interrompe o staging,** em vez de virar zero. No original, o que não era número virava zero sem aviso; durante o desenvolvimento, isso chegou a zerar a tabela de valores.
- **Conferência:** um registro por município e mês, e total igual à soma dos grupos.

## Validação

Os testes (`tests/test_extracao.py`) rodam o robô num TabNet local, com o formulário real salvo em 31/12/2026 e respostas montadas a partir dos dados do app. O resultado do staging precisa ser idêntico a `data/*.parquet`. No site de verdade, a coleta de 31/12/2026 trouxe jan, jul e dez/2024 idênticos aos dados do app, município por município. O workflow ensaia a atualização completa no site em toda PR que mexe nesta pasta.
