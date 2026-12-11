# RuleTrace

**Qual regra valia nesta data, para esta categoria, e onde ela está escrita?** RuleTrace é um assistente RAG de um festival fictício. Combina regulamentos versionados com uma consulta de inscrição de somente leitura. Uma resposta precisa apontar para trechos recuperados; quando falta evidência, o sistema se abstém.

| Se você quer revisar… | Comece por… |
| --- | --- |
| O desenho e as fronteiras de autorização | [Arquitetura](docs/architecture.md) |
| Como as métricas são calculadas e o que o modelo errou | [Metodologia](docs/evaluation.md) e [baseline v2](docs/results.md) |
| O significado dos spans e o que pode sair do processo | [Observabilidade](docs/observability.md) |
| O que foi implementado, testado e confirmado no provedor | [Evolução e evidências](docs/verification.md) |

## Demonstração local

Requer Python 3.11+, Docker e Docker Compose. O modelo de geração e o de embeddings somam cerca de 3 GB de download, além das imagens. A inferência é local e pode demorar em CPU, principalmente na primeira consulta.

```sh
python3 scripts/bootstrap.py
docker compose up -d --build --wait
docker compose exec -T ollama ollama pull embeddinggemma
docker compose exec -T ollama ollama pull qwen3:4b-instruct-2507-q4_K_M
docker compose --profile ops build index
docker compose run --rm --no-deps index
python3 scripts/demo.py
```

A demo verifica três cenários: a inscrição `EVT-042` sob a regra retificada, a regra antiga em maio e uma pergunta sem fonte. A API local tem OpenAPI em `http://127.0.0.1:8120/docs`.

```sh
curl -sS http://127.0.0.1:8120/ask \
  -H 'Content-Type: application/json' \
  -d '{"question":"Posso corrigir a inscrição EVT-042?","as_of":"2026-06-03"}'
```

Trecho de uma execução real, para `EVT-042` em 3 de junho de 2026:

> Sim, ainda é possível corrigir a inscrição EVT-042, pois a inscrição está em status "incompleta" e o prazo para correção de expositor é até 15 de junho de 2026, inclusive.
>
> Fonte: `retificacao-expositor.md` v2.0 — Art. 4 — Correção de expositor.

## MCP local: consulta a regras

Depois de preparar o índice e os modelos na demonstração acima, construa a imagem opcional:

```sh
docker compose --profile mcp build mcp
```

No cliente MCP, use `docker` como comando, com os argumentos
`compose --profile mcp run --rm --no-deps -T mcp` e o diretório do repositório como `cwd`.
Não há porta MCP; o cliente inicia o processo e usa `stdio`. No Hermes, por exemplo:

```yaml
mcp_servers:
  ruletrace:
    command: docker
    args: [compose, --profile, mcp, run, --rm, --no-deps, -T, mcp]
    cwd: /caminho/absoluto/ruletrace
    timeout: 160
    supports_parallel_tool_calls: false
```

Use um timeout de cliente de pelo menos 160 segundos para o laboratório em CPU.
As duas ferramentas aceitam `question`, `as_of` (`AAAA-MM-DD`) e `category` (padrão `geral`).
`search_rules` retorna fontes e trechos sem gerar uma resposta; `ask_rule` gera uma resposta
com citações ou se abstém. Experimente **“Qual é o prazo para corrigir a inscrição?”** na
categoria `expositor` em `2026-05-31` e `2026-06-01`. A fonte muda de
`correcao-expositor-v1.md` para `retificacao-expositor.md`. Nenhuma ferramenta consulta
uma inscrição individual, reindexa o corpus ou altera dados.

## Como funciona

```mermaid
flowchart LR
    A[Markdown e PDF] --> B[Ingestão e chunking]
    B --> C[(PostgreSQL e pgvector)]
    D[Pergunta e data] --> E[Pipeline FastAPI]
    E -->|Consulta tipada opcional| F[Inscrições fictícias]
    E -->|Busca com vigência e categoria| C
    E -->|Evidências sem ferramentas| G[Modelo local via LangChain]
    G --> H[Validação das referências]
    H --> I[Resposta ou abstenção]
```

Veja também as [fronteiras de arquitetura](docs/architecture.md).

- **Ingestão** lê Markdown e PDFs textuais a partir de um manifesto local. Valida sobreposição de versões, caminhos e limites; mantém seção/página. Compara uma divisão por seção com janelas fixas sobrepostas dentro da mesma seção ou página.
- **Indexação** preserva chunks, metadados, embeddings e índice textual GIN em PostgreSQL. A geração é identificada pelo conteúdo, parâmetros de chunking e digest do embedding; o ponteiro ativo só muda junto com o commit da geração completa. Reingerir o mesmo corpus reutiliza a geração.
- **Recuperação** filtra vigência e categoria no banco antes de ranquear. A busca textual usa termos normalizados em português; a busca vetorial usa distância cosseno do pgvector. A híbrida funde rankings por RRF, sem comparar diretamente pontuações incompatíveis. A busca vetorial é exata: o corpus pequeno não justifica HNSW ou o trade-off de recall aproximado.
- **Tool calling** é limitado a uma consulta tipada `lookup_registration` com o mesmo ID que veio na pergunta ou no campo estruturado. O modelo não recebe shell, navegador ou SQL. A chamada de geração não recebe ferramentas.
- **Resposta** usa um prompt versionado e schema fechado. Citações são resolvidas no servidor somente a partir dos trechos desta consulta. Isso verifica a procedência do identificador, **não** garante que a fonte sustente cada afirmação. Consulte a [metodologia](docs/evaluation.md).

O backend usa FastAPI, LangChain Core, LangChain Text Splitters e a integração LangChain Ollama. O modelo é separado do índice, e a API roda com uma identidade PostgreSQL de leitura; o comando de ingestão usa uma identidade própria. As credenciais não são versionadas, o Postgres e Ollama não publicam portas e a API fica em loopback. Dados de inscrição são fictícios e a data da pergunta filtra **a regra**, não o histórico cadastral; a ferramenta retorna o status do fixture atual. Se atualizar o modelo de embeddings, rode a indexação novamente e reinicie a API para que ela reconheça a revisão ativa.

## Observabilidade opcional no LangSmith

Por padrão, API, MCP, avaliação e ingestão não enviam traces. Para um laboratório
com o corpus fictício e autorização de envio, configure na `.env` local (não versionada)
`RULETRACE_LANGSMITH_ENABLED=1` e `RULETRACE_LANGSMITH_API_KEY` com uma chave de um
workspace pessoal de teste na região **GCP US**. Use uma chave restrita a esse workspace
e com validade curta. Se a chave der acesso a mais de um workspace, preencha também
`RULETRACE_LANGSMITH_WORKSPACE_ID` com o UUID mostrado em **Settings → General**.
O exemplo usa o endpoint oficial `https://api.smith.langchain.com`; não configure um URL
arbitrário. Não use `LANGSMITH_TRACING`: a captura automática fica desativada.

Com modelos e índice já preparados:

```sh
docker compose up -d --build --wait api
python3 scripts/demo.py --langsmith
```

O script aguarda `/health`, faz **uma** consulta fictícia via `/ask` e imprime o ID de
`X-RuleTrace-Trace-Id`. O cabeçalho só aparece quando a API instrumenta o pedido, mas
**não confirma ingestão**. No projeto `ruletrace-lab`, confira o mesmo ID e os spans
`retrieval`, `generation` e `citation_validation`. O envio é assíncrono. Se o trace não
aparecer, procure `trace_export_failed` ou `trace_dropped` pelo ID em
`docker compose logs --tail 100 api`. `401/403` indicam checar chave, permissões e
workspace; `429`, limites do provedor; `timeout` ou `transport`, conectividade.
Não compartilhe a chave nem o conteúdo da `.env`.

O exportador envia apenas metadados operacionais, não prompts, respostas, trechos ou erros
brutos. Veja [como interpretar o trace](docs/observability.md) e por que ele não substitui
[o benchmark de qualidade](docs/results.md).

Para desativar, volte `RULETRACE_LANGSMITH_ENABLED=0`, remova a chave local e recrie/reinicie
os processos. Isso interrompe novas exportações; não exclui traces já enviados.
Fila cheia ou provedor indisponível não interrompem a consulta. A fila é local e volátil:
em encerramento, descartes ou falhas podem omitir traces ou etapas de um trace.

## Avaliação e testes

Veja a [comparação medida entre busca textual, semântica e híbrida](docs/results.md).

```sh
# Busca real + geração local; stdout é JSON.
docker compose exec -T api python -m ruletrace evaluate --generation-eval

# CI local sem baixar modelos: banco dedicado e testes determinísticos.
docker compose -p ruletrace-qa up -d --wait db
docker compose -p ruletrace-qa run --rm --no-deps --build checks
docker compose -p ruletrace-qa down --volumes
```

A CI configurada cobre validação de entradas, chunking, ferramentas e citações, além de testar SQL, vigência, permissões e persistência num PostgreSQL real. Os testes de integração usam vetores controlados; métricas de qualidade vêm da execução separada com modelos reais. Todo o corpus e o dataset de perguntas são fictícios e estão versionados.

## Limites

Não é um serviço implantado. Não há upload público, OCR, acesso a inscrições reais, nem automação para alterar inscrições. Os documentos são dados, não comandos. O sistema pode errar mesmo com uma referência válida; não é aconselhamento jurídico. Desligue a stack com `docker compose stop` para preservar os modelos e o índice.
