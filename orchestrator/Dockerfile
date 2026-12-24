# Contexto de build: a raiz do repositorio (handlers, prompts e contratos ficam em agents/).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /app

RUN python -m pip install --no-cache-dir uv

COPY orchestrator/pyproject.toml orchestrator/uv.lock ./
RUN uv sync --frozen --no-dev

ENV PATH=/app/.venv/bin:$PATH

COPY agents/shared ./shared
COPY agents/content_agent ./content_agent
COPY agents/review_agent ./review_agent
COPY agents/prompts ./prompts
COPY orchestrator/app ./app

EXPOSE 3000

CMD ["python", "-m", "app"]
