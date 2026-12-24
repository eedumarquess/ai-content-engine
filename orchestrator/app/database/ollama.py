import math
from typing import Any

import httpx


def to_vector_literal(embedding: list[float]) -> str:
    """Formato de texto que o pgvector aceita em `%s::vector`."""
    return "[" + ",".join(repr(float(value)) for value in embedding) + "]"


async def embed_text(
    base_url: str, model: str, text: str, timeout: float = 300.0
) -> list[float]:
    attempts = [
        ("/api/embed", {"model": model, "input": text}),
        ("/api/embeddings", {"model": model, "prompt": text}),
    ]
    errors: list[str] = []

    async with httpx.AsyncClient(timeout=timeout) as client:
        for path, body in attempts:
            response = await client.post(f"{base_url.rstrip('/')}{path}", json=body)
            if not response.is_success:
                errors.append(f"{path} returned {response.status_code}")
                continue

            embedding = _extract_embedding(response.json())
            if embedding is not None:
                return embedding
            errors.append(f"{path} returned an unexpected payload")

    raise RuntimeError(
        f"Unable to generate embeddings through Ollama. Attempts: {'; '.join(errors)}"
    )


def _extract_embedding(payload: Any) -> list[float] | None:
    if _is_number_list(payload.get("embedding")):
        return payload["embedding"]
    embeddings = payload.get("embeddings")
    if isinstance(embeddings, list) and embeddings and _is_number_list(embeddings[0]):
        return embeddings[0]
    return None


def _is_number_list(value: Any) -> bool:
    return isinstance(value, list) and all(
        isinstance(item, (int, float)) and math.isfinite(item) for item in value
    )
