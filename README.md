# AI Content Engine

MVP local de geracao de conteudo com orquestracao em Python (FastAPI), pipeline fixo `content -> review`, agents Python, RabbitMQ, Postgres + `pgvector`, Ollama e tracing completo por step.

## MVP atual

- API assincrona com `POST /generate-content` e retorno imediato de `generation_id`
- consulta de status e resultado por `GET /generations/:id`
- ingestao autenticada de performance por `POST /performance-events`; cada evento vira documento de RAG do dono e alimenta as proximas geracoes (so a medicao mais recente de cada post)
- pipeline preset global `content_review_v1`
- retrieval + rerank + repair loop em `content_agent` e `review_agent`
- tracing, custo, latencia e metadados tecnicos persistidos no banco
- stack 100% local via Docker Compose

## Componentes

- `orchestrator/`: API FastAPI, auth, execucao do pipeline, retries, DLQ e persistencia; usa os contratos de `agents/shared`
- `agents/`: workers Python, retrieval, reranker, repair e prompts versionados
- `infra/`: bootstrap de Postgres, RabbitMQ, Ollama e cache do reranker
- `scripts/`: scripts de reproducao funcional e execucao das suites de teste
- `docs/`: documentacao operacional e historico de implementacao do MVP

## Setup rapido

1. Revise `/.env.example` e alinhe `/.env` com as portas e credenciais locais.
2. Suba a stack:

```powershell
docker compose up --build -d
```

3. Aguarde a conclusao de `ollama-model-init` e `db-bootstrap`.
4. Valide a stack:

```powershell
docker compose ps
powershell -ExecutionPolicy Bypass -File .\scripts\test-health.ps1
```

O preset global seedado para o fluxo principal e `content_review_v1` com UUID fixo `c7d7f8a1-5e54-4fb3-9a9a-0c0a9fd0f7d1`.

## Desenvolvimento local sem build de imagens

Postgres e RabbitMQ rodam em containers com imagens prontas; o orquestrador e os workers rodam direto na maquina. Depois de mudar o codigo basta reiniciar o processo.

Requisitos: Docker (no Windows ou dentro do WSL), Python com `uv` (`python -m pip install --user uv`) e, de preferencia, o Ollama instalado no Windows para usar a GPU. Sem ele, o script sobe o Ollama em container.

```powershell
.\scripts\dev.ps1 up                    # prepara o que faltar, sobe tudo e espera ficar pronto
.\scripts\dev.ps1 restart orchestrator  # ou content, review
.\scripts\dev.ps1 status
.\scripts\dev.ps1 logs content
.\scripts\dev.ps1 test
.\scripts\dev.ps1 down                  # -Infra para tambem os containers
```

Os logs ficam em `.dev/logs/`. O `.env` continua o mesmo: o script usa as variaveis `*_LOCAL`.

## Credenciais e endpoints

As rotas autenticadas usam o admin bootstrap definido em `AUTH_BOOTSTRAP_ADMIN_EMAIL` e `AUTH_BOOTSTRAP_ADMIN_PASSWORD`.

- `GET /health/live`
- `GET /health/ready`
- `POST /generate-content`
- `GET /generations/:id`
- `POST /performance-events`

Payload de exemplo para geracao: `scripts/payloads/generate-content.sample.json`

Payload de exemplo para performance: `scripts/payloads/performance-event.sample.json`

## Testes e reproducao

### Reproducao funcional da stack local

Smoke test de healthchecks e modelos Ollama:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\test-health.ps1
```

Fluxo funcional completo do app:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\test-mvp-flow.ps1
```

O script acima:

- cria uma geracao
- acompanha o `generation_id` ate `completed` ou `failed`
- valida `content` e `review`
- envia um `performance-event`

### Suites automatizadas

Tests do orchestrator:

```powershell
Push-Location .\orchestrator
uv run pytest -q
Pop-Location
```

Tests dos agents:

```powershell
Push-Location .\agents
python -m unittest discover -s tests
Pop-Location
```

Runner consolidado:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\run-test-suites.ps1
```

Para incluir tambem os testes contra a stack local:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\run-test-suites.ps1 -IncludeStackTests
```

## Documentacao

- [Indice da documentacao](./docs/README.md)
- [Infra local](./docs/infra-local.md)
- [Plano do MVP](./docs/plano-de-acao-mvp.md)
- [Alteracoes da Parte 12](./docs/parte-12-alteracoes.md)
