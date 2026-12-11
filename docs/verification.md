# Evolução e evidências de entrega

## O que mudou

| Entrega | Questão resolvida | Evidência para revisão |
| --- | --- | --- |
| [PR #1](https://github.com/Thiago-jss/ruletrace/pull/1) — RAG local | Qual regra vale na data e categoria consultadas? | Índice versionado em PostgreSQL/pgvector, Ollama local, busca híbrida com RRF e resposta com referências verificadas. Ingestão offline e identidade PostgreSQL separada do runtime. |
| [PR #2](https://github.com/Thiago-jss/ruletrace/pull/2) — baseline v2 | A falha veio do ranking ou da geração? | [JSON versionado](../reports/baseline-v2.json): 60 registros de recuperação, 14 respostas avaliadas. Duas abstenções indevidas apesar de a fonte estar em primeiro lugar. |
| [PR #3](https://github.com/Thiago-jss/ruletrace/pull/3) — MCP | Como consumir a capacidade de regras em um agente sem conceder lookup de inscrição? | Cliente MCP por `stdio` listou e chamou `search_rules` e `ask_rule`. Validou a troca de fonte na fronteira de vigência, resposta citada e abstenção. A API HTTP manteve o fluxo antigo. |
| [PR #4](https://github.com/Thiago-jss/ruletrace/pull/4) — telemetria | Onde uma consulta consumiu tempo ou perdeu evidência? | Traces HTTP e MCP com metadados permitidos; testes verificam payload, modo desligado, fila cheia e exportador indisponível. Captura automática desabilitada. |
| [Issue #5](https://github.com/Thiago-jss/ruletrace/issues/5) — prontidão e prova externa | A demo pode depender de prontidão HTTP? O provedor recebeu o que foi enviado? | Health check local, script que aguarda `/health` e leitura autenticada da árvore exata no LangSmith. |

As entregas de MCP e telemetria adicionam **interfaces e diagnóstico**, não um novo corpus, modelo, ranking ou promessa de ganho de acurácia.

## Evidência funcional e operacional

| Verificação | Resultado observado | Como repetir / limite |
| --- | --- | --- |
| Suíte em Docker | **33 testes** passaram, incluindo integração com PostgreSQL/pgvector real. | Perfil `qa` do [README](../README.md#avaliação-e-testes). Usa vetores determinísticos e transporte controlado, não um provedor pago. |
| HTTP com modelos reais | Regra retificada e inscrição fictícia; regra histórica; abstenção fora do corpus. API em estado saudável antes da primeira consulta. | `python3 scripts/demo.py`, após preparar o índice. Não exige chave de telemetria. |
| MCP com modelos reais | `search_rules` encontrou a regra de expositor v1 em `2026-05-31` e v2 em `2026-06-01`. `ask_rule` respondeu com a fonte retificada e se absteve para data anterior ao corpus. O Hermes descobriu as duas ferramentas em teste de conexão. | [Configuração MCP](../README.md#mcp-local-consulta-a-regras). O smoke funcional usou um cliente do SDK; descoberta pelo Hermes é uma verificação separada. |
| LangSmith real (2026-12-11) | Uma consulta HTTP fictícia teve a árvore lida de volta via API autenticada: `ask`, `retrieval`, `generation` e `citation_validation`. Raiz com **4 chunks**, **1 referência** e duração de **32.314,68 ms**. Inputs/outputs estavam vazios nos quatro runs. | [Runbook de telemetria](observability.md#reproduzir-e-desativar). Um único trace em CPU prova entrega e estrutura, não p95, throughput, custo, qualidade ou SLO. IDs e painel do workspace não são publicados. |

A exportação foi desativada ao final da prova externa, com a API saudável e sem a chave carregada no container de execução. Não houve deploy nem publicação do trace.

## Regressão após MCP e telemetria

O [relatório de verificação](../reports/verification-2026-12-11.json) é uma segunda execução, com a mesma geração do índice, revisão do prompt, modelos e scorer do baseline. Ela usou Ollama local com exportação desligada; não substitui o [baseline v2](../reports/baseline-v2.json).

- **Recuperação:** os 60 registros (dez casos × seis combinações) preservaram posição da fonte-alvo e ordem das fontes retornadas. Recall@4 e MRR@4 ficaram iguais aos do baseline em cada combinação. Por exemplo, `hybrid` + `section` manteve **1,00** e **0,9000**, respectivamente.
- **Latência de busca:** na combinação `hybrid` + `section`, a mediana sem embedding foi **13,28 ms** nesta execução vs. **12,37 ms** no baseline. Uma medição local por versão, sem controle de cache ou carga, não prova ganho nem regressão de desempenho.
- **Geração:** foi reexecutado um recorte, não os 14 casos. `history` e `revision` responderam com a fonte esperada; `absent` se absteve. **3/3** status esperados e **2/2** fontes esperadas citadas, somente nesse recorte. Ele não revalida os dois falsos negativos históricos nem estimativas agregadas de qualidade.

```sh
docker compose exec -T api python -m ruletrace evaluate
docker compose exec -T api python -m ruletrace evaluate --generation-eval \
  --case history --case revision --case absent
```

## Episódio de inicialização

Na primeira repetição local, a conexão HTTP foi resetada logo depois de subir o container. A demo passou ao aguardar `/health`. A ausência de health check HTTP no Compose permitia chamar a API antes da prontidão; isso era uma lacuna verificável, não prova forense da origem do reset isolado. A correção mede prontidão local no Compose e repete apenas o `GET /health` com prazo. A chamada de negócio não é repetida para esconder falhas. `/health` confirma que o processo responde HTTP; não comprova que os modelos já foram baixados ou que o índice foi criado.

## Roteiro de revisão de código

1. [Composição e fronteira HTTP](../ruletrace/api.py): Pydantic, `503` sanitizado para dependência indisponível e ID de correlação opt-in.
2. [Pipeline compartilhado](../ruletrace/answering.py) e [busca](../ruletrace/retrieval.py): contexto de inscrição só no HTTP; compartilhamento de filtro e validação entre as entradas. Veja a [query do PostgreSQL](../ruletrace/storage.py) para vigência `[início, fim)` antes do ranking.
3. [Adaptador MCP](../ruletrace/mcp_server.py) e [teste do subprocesso](../tests/test_mcp.py): ferramentas explícitas, saída estruturada, consulta sem geração e ausência de ferramenta de escrita. O leitor do laboratório ainda tem acesso à tabela de fixtures; o isolamento do MCP é de capacidade no aplicativo, não de grants por tabela.
4. [Exportador](../ruletrace/observability.py) e [testes de transporte](../tests/test_observability.py): lista de dados permitidos, fila limitada e distinção entre aceitação local e entrega externa.
5. [Scorer](../ruletrace/evaluation.py) e [metodologia](evaluation.md): métricas reproduzíveis, denominadores e limites de interpretação.
