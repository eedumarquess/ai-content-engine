import json
import mimetypes
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import parse_qsl, urlsplit

from fastapi import Depends, FastAPI, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from psycopg_pool import AsyncConnectionPool
from starlette.exceptions import HTTPException

from app.auth import AuthService
from app.config import Settings
from app.database.connection import configure_connection
from app.database.ollama import embed_text
from app.errors import ApiErrorsException, api_error
from app.health import HealthService
from app.pipeline import GenerationDispatcher, PipelineExecutor, recover_pending_generations
from app.repositories import (
    GenerationsRepository,
    PerformanceEventsRepository,
    PipelinePresetsRepository,
)
from app.services.generations import GenerateService, GenerationsQueryService
from app.services.performance import PerformanceEventsService
from app.steps import LocalStepRunner

MAX_BODY_BYTES = 100 * 1024
BODY_TYPES = ("application/json", "application/x-www-form-urlencoded")
WEB_DIR = Path(__file__).resolve().parent / "web"
# No Windows o tipo vem do registro, que pode dizer text/plain e o navegador recusa o script.
mimetypes.add_type("text/javascript", ".js")
PAGE_HEADERS = {
    "Cache-Control": "no-cache",
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'",
}


class Utf8JSONResponse(JSONResponse):
    # Como o Express. Sem o charset, o Windows PowerShell lê a resposta como Latin-1.
    media_type = "application/json; charset=utf-8"


class WebFiles(StaticFiles):
    """Arquivos da tela, sempre revalidados: sem build, o nome não muda com o conteúdo."""

    def file_response(self, *args: Any, **kwargs: Any) -> Response:
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


@dataclass
class Services:
    auth: Any
    generate: Any
    query: Any
    performance: Any
    health: Any


def build_embedder(settings: Settings) -> Callable[[str], Awaitable[list[float]]]:
    async def embed(text: str) -> list[float]:
        embedding = await embed_text(
            settings.ollama_base_url, settings.ollama_embed_model, text, timeout=30.0
        )
        if len(embedding) != settings.embedding_dim:
            raise RuntimeError(
                f"Embedding dimension mismatch. Expected {settings.embedding_dim}, "
                f"received {len(embedding)}."
            )
        return embedding

    return embed


@asynccontextmanager
async def build_services(settings: Settings) -> AsyncIterator[Services]:
    pool = AsyncConnectionPool(
        settings.database_url,
        kwargs={"autocommit": True},
        configure=configure_connection,
        min_size=1,
        max_size=10,
        open=False,
    )
    health = HealthService(settings)
    # Importado aqui porque puxa o PyTorch, que os testes da API não precisam carregar.
    from app.agents import build_step_handlers

    try:
        await pool.open(wait=True)

        async with build_step_handlers(settings) as handlers:
            repository = GenerationsRepository(pool)
            dispatcher = GenerationDispatcher(
                PipelineExecutor(
                    model=settings.ollama_main_model,
                    repository=repository,
                    runner=LocalStepRunner(handlers),
                )
            )
            try:
                await recover_pending_generations(repository, dispatcher)

                yield Services(
                    auth=AuthService(pool=pool, realm=settings.auth_realm),
                    generate=GenerateService(
                        presets=PipelinePresetsRepository(pool),
                        repository=repository,
                        dispatcher=dispatcher,
                    ),
                    query=GenerationsQueryService(repository),
                    performance=PerformanceEventsService(
                        repository=repository,
                        events=PerformanceEventsRepository(pool),
                        embed=build_embedder(settings),
                    ),
                    health=health,
                )
            finally:
                # Antes de fechar os clientes que os passos em andamento usam.
                await dispatcher.close()
    finally:
        await pool.close()


def create_app(settings: Settings | None = None, services: Services | None = None) -> FastAPI:
    """Passe `services` para montar o app sem infraestrutura (testes)."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if services is not None:
            app.state.services = services
            yield
            return
        assert settings is not None
        async with build_services(settings) as built:
            app.state.services = built
            yield

    app = FastAPI(
        lifespan=lifespan,
        default_response_class=Utf8JSONResponse,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    _register_error_handlers(app)
    _register_routes(app)
    return app


def reject_cross_site(request: Request) -> None:
    """O navegador manda a senha guardada sozinho; sem isto, outro site escreveria por ele."""
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD") and origin:
        if urlsplit(origin).netloc != request.headers.get("host"):
            raise ApiErrorsException(
                403, [api_error("cross_site_request", "Cross-site requests are not allowed.")]
            )


async def current_user(request: Request) -> dict[str, str]:
    reject_cross_site(request)
    auth = request.app.state.services.auth
    return await auth.authenticate(request.headers.get("authorization"))


User = Annotated[dict[str, str], Depends(current_user)]


async def read_body(request: Request) -> object:
    """Como o body parser do Express: sem corpo ou de outro tipo, None (o `undefined` de lá)."""
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    has_body = "content-length" in request.headers or "transfer-encoding" in request.headers
    if content_type not in BODY_TYPES or not has_body:
        return None

    raw = await request.body()
    if len(raw) > MAX_BODY_BYTES:
        raise HTTPException(413, "request entity too large")

    if content_type == "application/x-www-form-urlencoded":
        return dict(parse_qsl(raw.decode("utf-8", errors="replace")))
    if not raw:
        return {}

    try:
        payload = json.loads(raw)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    if not isinstance(payload, (dict, list)):
        raise HTTPException(400, "Invalid JSON body.")
    return payload


def _register_routes(app: FastAPI) -> None:
    # Pedir login já na página faz o navegador reenviá-lo nas chamadas da tela.
    @app.get("/")
    async def page(_: User) -> Any:
        return FileResponse(WEB_DIR / "index.html", headers=PAGE_HEADERS)

    app.mount("/web", WebFiles(directory=WEB_DIR), name="web")

    @app.post("/generate-content", status_code=202)
    async def generate_content(request: Request, user: User) -> Any:
        return await request.app.state.services.generate.create_generation(
            user, await read_body(request)
        )

    @app.get("/generations")
    async def list_generations(
        request: Request, user: User, offset: Annotated[int, Query(ge=0)] = 0
    ) -> Any:
        return await request.app.state.services.query.list_generations(user, offset)

    @app.get("/generations/{generation_id}")
    async def get_generation(request: Request, generation_id: str, user: User) -> Any:
        return await request.app.state.services.query.get_generation(user, generation_id)

    @app.get("/generations/{generation_id}/details")
    async def get_details(request: Request, generation_id: str, user: User) -> Any:
        return await request.app.state.services.query.get_details(user, generation_id)

    @app.delete("/generations/{generation_id}", status_code=204)
    async def delete_generation(request: Request, generation_id: str, user: User) -> Response:
        await request.app.state.services.query.delete_generation(user, generation_id)
        return Response(status_code=204)

    @app.post("/performance-events", status_code=201)
    async def create_performance_event(request: Request, user: User) -> Any:
        return await request.app.state.services.performance.create_event(
            user, await read_body(request)
        )

    @app.get("/health/live")
    async def live(request: Request) -> Any:
        return request.app.state.services.health.liveness()

    @app.get("/health/ready")
    async def ready(request: Request) -> Any:
        payload = await request.app.state.services.health.readiness()
        return Utf8JSONResponse(payload, status_code=200 if payload["status"] == "ok" else 503)


def _register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiErrorsException)
    async def api_errors(_: Request, error: ApiErrorsException) -> JSONResponse:
        return Utf8JSONResponse(error.payload, status_code=error.status_code, headers=error.headers)

    @app.exception_handler(RequestValidationError)
    async def invalid_parameters(_: Request, error: RequestValidationError) -> JSONResponse:
        errors = [
            api_error("validation_error", item["msg"], str(item["loc"][-1]))
            for item in error.errors()
        ]
        return Utf8JSONResponse({"errors": errors}, status_code=400)

    @app.exception_handler(HTTPException)
    async def http_errors(request: Request, error: HTTPException) -> JSONResponse:
        # Formato padrão do NestJS; método não permitido também é 404 nele.
        status = 404 if error.status_code == 405 else error.status_code
        message = error.detail
        if status == 404:
            message = f"Cannot {request.method} {request.url.path}"
        reason = {400: "Bad Request", 404: "Not Found", 413: "Payload Too Large"}.get(status)
        return Utf8JSONResponse(
            {"message": message, "error": reason, "statusCode": status}, status_code=status
        )

    @app.exception_handler(Exception)
    async def unexpected(_: Request, __: Exception) -> JSONResponse:
        return Utf8JSONResponse(
            {"statusCode": 500, "message": "Internal server error"}, status_code=500
        )
