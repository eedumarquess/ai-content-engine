# 0001: passos no mesmo processo, sem RabbitMQ

Data: 2026-12-23. Status: aceita.

## Contexto

Os passos `content` e `review` rodavam em dois workers separados, chamados pelo orquestrador por RPC sobre RabbitMQ. O pipeline e fixo, sequencial e de uso local. A fila custava um broker, tres processos, duas imagens e uma copia do reranker em cada worker.

## Decisao

O orquestrador chama os handlers de `agents/` no proprio processo (`orchestrator/app/steps.py`). RabbitMQ, workers e a fila `steps.dlq` deixam de existir.

## Consequencias

- Um processo, um ambiente, uma imagem e um reranker em memoria.
- Retries, status `dlq` e retomada apos queda continuam, porque ja liam o banco. Os dados que iam para `steps.dlq` ficam em `generation_steps`.
- O prazo do passo conta a partir do inicio dele, nao da espera na fila, e o estouro cancela a chamada.
- Continua um passo por vez para cada agente.
- API e reranker dividem o processo: falta de memoria no modelo derruba a API.
- Nao da para escalar os passos separadamente. Voltar a separar significa trocar `LocalStepRunner` por um cliente remoto com a mesma interface.
- O campo `queue` de presets e geracoes antigas e ignorado; nao ha migracao.
