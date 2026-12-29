# Prompts do assistente

Cada versão do prompt de sistema é um arquivo `sistema-vN.md`. A versão em uso é `VERSAO_PROMPT`, em `assistente.py`, e fica gravada em cada resposta (`agente_logs.versao_prompt`).

**Uma versão publicada não é editada**, nem para corrigir uma vírgula: os logs e as avaliações antigas apontam para ela. Para mudar o prompt:

1. copie a última versão para `sistema-v(N+1).md` e edite a cópia;
2. rode `pytest`: o teste mostra o hash do arquivo novo; acrescente-o em `PUBLICADAS` (`tests/test_prompts.py`);
3. mude `VERSAO_PROMPT` e descreva a mudança na tabela abaixo.

Para voltar atrás, basta apontar `VERSAO_PROMPT` para a versão anterior.

Campos preenchidos na hora: `{{periodos}}` (anos e meses nos dados), `{{grupos}}` (dicionário dos grupos de procedimento) e `{{max_linhas}}`. Como eles dependem dos dados, os logs guardam também `hash_prompt`, o hash do texto já montado: mesma versão com hash diferente significa que os dados mudaram.

| Versão | Data | Mudança |
|---|---|---|
| v1 | 29/12/2026 | Texto que estava no código, sem alteração |
