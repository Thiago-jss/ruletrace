# Avaliação do RuleTrace

O [conjunto versionado](../evals/questions.json) tem **14 casos fictícios**: dez com uma fonte-alvo e quatro com abstenção esperada (vigência anterior ao corpus, assunto ausente, texto não normativo e inscrição inexistente). A unidade de relevância é a tupla `(rule_id, version, locator)`, não o ID do chunk. Isso permite comparar chunking por seção e por janela sem premiar IDs de uma implementação.

## Métricas e denominadores

| Métrica | Cálculo | O que ela não prova |
| --- | --- | --- |
| **Recall@4** | Para cada modo, casos com fonte-alvo no top 4 ÷ dez casos com fonte. Há uma fonte-alvo por caso, então equivale à taxa de acerto no top 4 neste corpus. | Não mede precisão, fontes alternativas nem qualidade da resposta. |
| **MRR@4** | Média de `1 / posição` nos mesmos casos. Posições começam em 1; fonte ausente no top 4 vale zero. | Ganhar posições não prova melhoria na geração. |
| **Mediana da busca (ms)** | Mediana dos dez tempos por combinação de modo e chunking. O cronômetro cobre a chamada à recuperação com vetor e snapshot já fornecidos: consultas ao banco, ranqueamento, fusão e corte. | Exclui cálculo do embedding, leitura do snapshot, geração e ferramenta. Não é tempo HTTP, p95 nem benchmark de carga. |
| **Status correto** | Respostas cujo status bateu com o esperado ÷ 14. Separar os dez casos com fonte dos quatro que pedem abstenção. | A classe `answered` indica que passou pela validação de citações, não que a resposta está certa. |
| **Fonte esperada citada** | Casos com referência à tupla-alvo ÷ dez casos com fonte, incluindo as abstenções indevidas no denominador. Nos outros quatro, a métrica é não aplicável. | Citar a origem esperada não prova que ela sustenta cada afirmação. |
| **Checagem factual lexical** | Nos casos com fonte, exige `answered` e pelo menos uma alternativa de cada grupo de termos no texto, sem diferenciar maiúsculas/minúsculas. Nos outros casos, exige abstenção sem citações. | É uma heurística de regressão: não interpreta negação, contradição ou equivalência semântica. Não há LLM como juiz neste benchmark. |
| **Mediana da geração (s)** | Mediana dos casos que executaram `generation`, incluindo abstenções do modelo; divide `timings_ms.generation` por 1.000. No baseline foram 12 medidas. | Exclui ferramenta, recuperação, validação e transporte; não é latência de produção. |

A avaliação de recuperação compara **três modos de busca × duas estratégias de chunking** na mesma geração, reaproveitando o vetor de cada pergunta. A geração usa apenas o pipeline padrão (`hybrid` + `section`, `k=4`). Inspecione os trechos e respostas no [JSON](../reports/baseline-v2.json) antes de tirar conclusões semânticas. Como o corpus é pequeno e foi criado junto com as perguntas, não há base para extrapolar os resultados para outros domínios ou produção.

## Reproduzir

Com os serviços, modelos e índice preparados conforme o [README](../README.md#demonstração-local):

```sh
mkdir -p reports
docker compose exec -T api python -m ruletrace evaluate --generation-eval > reports/local-evaluation.json
```

O progresso vai para stderr e o JSON para stdout. Sem `--generation-eval`, apenas a recuperação é avaliada. Use `--case <id>`, repetível, para um recorte; não compare denominadores de um recorte com os da suíte completa. A execução com modelo real pode levar vários minutos em CPU. O relatório registra a geração ativa, a revisão do prompt, as versões do embedding e do modelo de chat, o digest do chat quando usado e a revisão do scorer. Compare esses campos e o conjunto de casos antes de atribuir variação a uma alteração no código.

- [Resultados históricos e falsos negativos](results.md)
- [Evolução do projeto e evidências de entrega](verification.md)
- [Diferenças entre métricas offline e traces operacionais](observability.md)
