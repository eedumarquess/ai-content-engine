# AI Content Engine

MVP local de geracao de conteudo com orquestracao em NestJS, pipeline fixo `content -> review`, agents Python, RabbitMQ, Postgres + `pgvector`, Ollama e tracing completo por step.

## MVP atual

- API assincrona com `POST /generate-content` e retorno imediato de `generation_id`
- consulta de status e resultado por `GET /generations/:id`
- ingestao autenticada de performance por `POST /performance-events`
- pipeline preset global `content_review_v1`
- retrieval + rerank + repair loop em `content_agent` e `review_agent`
- tracing, custo, latencia e metadados tecnicos persistidos no banco
- stack 100% local via Docker Compose

## Componentes

- `orchestrator/`: API NestJS, auth, execucao do pipeline, retries, DLQ e persistencia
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
corepack pnpm test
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
