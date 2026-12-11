# Observabilidade: o que um trace consegue explicar

O RuleTrace mede a execução local do RAG. Opcionalmente exporta metadados para o LangSmith; o modelo e o índice continuam na máquina local. O [benchmark offline](evaluation.md) mede qualidade sobre respostas esperadas. Um trace operacional, sozinho, não diz se uma resposta está correta.

## Árvore de execução

```text
ask (HTTP) ou ask_rule / search_rules (MCP)
├── registration_lookup  # só no HTTP, quando há tentativa de consulta de inscrição
├── retrieval            # snapshot, embedding quando necessário, SQL e ranqueamento
├── generation           # geração estruturada no Ollama, se houver evidência
└── citation_validation  # decide abstenção ou confere referências na lista recuperada
```

As etapas aparecem apenas se forem executadas. A busca MCP pode chamar o modelo de **embedding**, mas nunca o de geração. Quando não há fontes, `ask` termina após `retrieval`. Um erro de dependência é registrado como falha; não é reclassificado como falta de evidência. Validação de citação confere a procedência do ID, não se o texto implica logicamente cada afirmação.

| Campo | Onde e como é medido | Como interpretar |
| --- | --- | --- |
| `duration_ms` | Na raiz e em cada span; relógio monotônico do processo, em milissegundos. | Raiz mede a execução instrumentada, não o tempo visto pelo cliente. Filas de requisição, transporte e exportação não fazem parte dessa medida. A raiz inclui trabalho fora dos spans; não é sua soma. |
| `source_count` | Raiz; número de chunks retornados pela busca após o corte. | Não conta documentos distintos, nem garante que uma fonte seja relevante. Zero após recuperar é diferente de campo ausente quando a busca nem terminou. |
| `citation_count` | Raiz; número de referências validadas na resposta. | Citações repetidas ao mesmo ID de evidência não contam duas vezes. Não mede precisão factual. Ausente em busca sem geração ou falha antes de uma resposta. |
| `outcome`, `reason` | Raiz; desfecho e motivo normalizado. | Exemplos: `no_retrieved_evidence` é busca vazia; `model_abstained` pode ocorrer mesmo com hits; `no_valid_citations` indica que a saída não passou pela validação. Em `search_rules`, os desfechos normais são `found` e `no_evidence`. |
| `generation_id`, `search_mode`, `chunking` | Raiz; identidade da geração ativa e configuração efetiva da busca. | Permite conferir qual índice foi consultado. A geração é uma identidade técnica, não um score de qualidade. |
| `origin`, `trace_id` | Origem `http` ou `mcp` e UUID de correlação da árvore. | No HTTP, `X-RuleTrace-Trace-Id` ajuda a localizar o mesmo trace no painel. É um ID local de execução, não um recibo de entrega. |

A duração de `retrieval` no trace inclui a obtenção do snapshot e a chamada de embedding quando necessária. A **mediana de busca do baseline** exclui ambas: o benchmark prepara snapshot e vetor antes de ligar o cronômetro. Não compare esses números como se medissem a mesma coisa. A mediana histórica de geração mede apenas a chamada ao modelo, não a duração da raiz.

## Captura, exportação e falhas

- **Off por padrão.** Ativação explícita apenas na API e no MCP; avaliação e indexação não exportam. A captura automática do SDK fica desativada mesmo que `LANGSMITH_TRACING` esteja presente. A requisição ao endpoint oficial usa uma chave local, não versão em Git nem saída de ferramentas.
- `ruletrace/observability.py` serializa uma lista permitida de metadados, com `inputs` e `outputs` vazios. Não envia perguntas, respostas, trechos, IDs de inscrição, URLs fornecidos pelo cliente nem mensagens de exceção. O `X-Tenant-Id` opcional é um UUID usado somente no header de destino.
- A exportação usa `POST /api/v1/runs`, sem redirects, para o endpoint GCP US. Um worker e uma fila de até 32 traces por processo evitam aguardar rede na consulta. Timeout de rede de 2 s por operação e espera de encerramento de até 500 ms. Sem retry do exportador; pode haver descarte ou árvore parcial. Não use a ausência de trace como prova de que a consulta não ocorreu.
- `trace_export_failed` expõe apenas status ou categoria de erro e o ID técnico. `401/403`: conferir chave, região, escopo e workspace. `429`: conferir limites. `timeout`/`transport`: verificar conectividade do container. `trace_dropped`: verificar saturação ou encerramento. Não colete o corpo de erro do provedor nem faça dump das variáveis do container.
- O cliente MCP pode receber timeout antes de o trabalho síncrono terminar. O trace descreve a execução do pipeline, não a entrega do resultado ao cliente.

## Reproduzir e desativar

Siga o [runbook no README](../README.md#observabilidade-opcional-no-langsmith) com um workspace pessoal de laboratório e somente o corpus fictício. O smoke `python3 scripts/demo.py --langsmith` envia uma consulta HTTP e imprime o ID local. Para aceitar o smoke, confira **o mesmo ID** no projeto `ruletrace-lab`, os três spans para uma resposta citada e o I/O vazio. A [evidência de entrega](verification.md) separa isso da suíte automatizada e do benchmark.

Para desativar, configure `RULETRACE_LANGSMITH_ENABLED=0`, remova a chave da configuração ativa e recrie a API (`docker compose up -d --wait --force-recreate api`), ou encerre o subprocesso MCP. Alterar a `.env` sem recriar o container não troca seu ambiente. Desabilitar novas exportações não apaga traces já armazenados; revogue a chave temporária no painel se ela não for mais necessária.
