"""Monta os handlers de content e review com as dependências compartilhadas."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from content_agent.handler import ContentStepHandler
from review_agent.handler import ReviewStepHandler
from shared.execution import StepHandler
from shared.llm import OllamaClient
from shared.prompts import PromptLoader
from shared.rag import LocalReranker, OllamaEmbedder, PgVectorRetriever
from shared.repair import RepairService
from shared.tracing import TraceWriter

from app.config import Settings


@asynccontextmanager
async def build_step_handlers(settings: Settings) -> AsyncIterator[dict[str, StepHandler]]:
    embedder = OllamaEmbedder(
        base_url=settings.ollama_base_url,
        model=settings.ollama_embed_model,
    )
    llm_client = OllamaClient(
        base_url=settings.ollama_base_url,
        main_model=settings.ollama_main_model,
        repair_model=settings.ollama_repair_model,
    )
    prompt_loader = PromptLoader()
    dependencies = {
        "retriever": PgVectorRetriever(database_url=settings.database_url, embedder=embedder),
        # Um modelo só em memória para os dois passos.
        "reranker": LocalReranker(model_name=settings.reranker_model),
        "prompt_loader": prompt_loader,
        "llm_client": llm_client,
        "repair_service": RepairService(llm_client=llm_client, prompt_loader=prompt_loader),
        "trace_writer": TraceWriter(database_url=settings.database_url),
    }

    try:
        yield {
            "content": ContentStepHandler(**dependencies),
            "review": ReviewStepHandler(**dependencies),
        }
    finally:
        await llm_client.close()
        await embedder.close()
