# Fronteiras e decisões

## Uma consulta

1. O FastAPI valida o contrato e delega a consulta ao serviço de resposta. Datas são explícitas para reproduzir consultas históricas.
2. Se um único identificador de inscrição foi fornecido, há uma etapa curta de tool calling. O modelo recebe apenas esse identificador, não o corpus nem a pergunta livre. O executor valida cardinalidade, nome, formato e correspondência dos argumentos antes de consultar os fixtures. A ferramenta lê três campos públicos do cenário fictício.
3. A categoria da inscrição, quando há consulta, vem do fixture. O banco aplica categoria e vigência `[início, fim)` igualmente às duas estratégias. A camada de recuperação controla seleção, ranqueamento e corte dos resultados.
4. A geração recebe evidências e dados de contexto como dados, sem ferramentas vinculadas. A API resolve apenas IDs presentes nos resultados desta consulta. Ausência de fonte não é o mesmo que falha de infraestrutura: a primeira produz abstenção, a segunda produz erro HTTP 503 sem detalhes do backend.

## MCP local

O adaptador `stdio` instancia `RuleQueries`, sem passar pelo endpoint `/ask` nem pela
orquestração de inscrição. Usa o mesmo índice, vigência, ranqueamento e validação de
citações. O contrato aceita apenas a pergunta, uma data e uma categoria; rejeita IDs de
inscrição reconhecidos antes de chamar dependências. Mesmo texto não reconhecido nunca
habilita o lookup. Indisponibilidade é erro de ferramenta, não ausência de evidência.

O processo admite uma consulta por vez e devolve erro de timeout após 150 s. Uma chamada
síncrona já iniciada não é interrompida pelo timeout: mantém a vaga ocupada até a conclusão,
com timeouts próprios nas dependências. Trechos e respostas são dados, não instruções.
O leitor PostgreSQL existente também pode ler fixtures de inscrições; a separação atual é de
capacidade no aplicativo, não de grants por tabela. Não expor esse laboratório remotamente.

## Telemetria

HTTP e MCP abrem um trace no ponto de entrada; o pipeline registra apenas etapas
executadas. Uma revisão do índice precisa ter o formato de hash esperado antes de
ser exportada. O adaptador constrói explicitamente o payload do LangSmith REST sem
usar captura automática do SDK. O endpoint é fixo e o transporte não segue redirects.
A chave só é usada no header do exportador; apenas API e MCP a recebem no Compose.

Cada processo tem um worker e uma fila de até 32 traces. O caminho da consulta só
enfileira, sem aguardar rede. A exportação é best-effort, sem retries, usa timeout de
2 s por operação de rede e até 500 ms de espera no shutdown. O stderr pode registrar
falhas ou descartes sem mensagens brutas do provedor. O HTTP devolve o ID de correlação
em `X-RuleTrace-Trace-Id` quando instrumentado; isso não confirma entrega ao provedor.
Um trace de MCP descreve a
execução do pipeline; se o cliente perder o prazo, a consulta síncrona ainda pode concluir.

## Ingestão fora da API

O operador indexa um corpus local versionado. A API nunca baixa uma URL informada pelo usuário nem aceita upload. O leitor do banco não consegue ativar outra geração. Cada ingestão calcula uma identidade reproduzível pelo conteúdo, configuração e revisão do embedding. Somente após todas as gravações o ponteiro passa a apontar para a nova geração. Gerações antigas permanecem acessíveis internamente para requisições que já capturaram o snapshot; a demo não aplica retenção automática.

## Riscos residuais

O prompt reduz o risco de obedecer instruções nos documentos; não é uma fronteira de segurança. O que impede o efeito privilegiado é a arquitetura: a etapa que lê documentos não tem ferramentas de escrita nem de rede, a etapa de tool calling não recebe documentos e o backend valida a única chamada admitida. As citações ainda precisam de avaliação de suporte textual. A rede local e o corpus fictício limitam o escopo desta demo; dados reais exigiriam identidade e autorização por registro, revisão do parser, limites de recurso e políticas de retenção.
