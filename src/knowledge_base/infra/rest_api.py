"""The HTTP API. Errors have OpenAI's shape, like the gateway's."""

import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from time import perf_counter
from typing import Annotated, Any, Protocol
from uuid import UUID

from fastapi import Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, generate_latest
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException

from knowledge_base.answering.answer_question import Answer, Question
from knowledge_base.answering.model_reply import MalformedReplyError
from knowledge_base.errors import UnavailableError
from knowledge_base.infra.gateway_model import GatewayRefusedError
from knowledge_base.infra.key_directory import Caller

_LOG = logging.getLogger(__name__)
_RETRY_AFTER_SECONDS = "5"


class Answerer(Protocol):
    """The use case behind the query route."""

    def answer(self, question: Question) -> Answer:
        """Return a sourced answer, or say that none was found."""
        ...


class Keys(Protocol):
    """Tells which team calls."""

    @property
    def loaded(self) -> bool:
        """Whether keys can be told apart yet."""
        ...

    def caller_with(self, key: str) -> Caller | None:
        """Return who holds the key, None if it is not valid."""
        ...

    def caller_by_id(self, key_id: UUID) -> Caller | None:
        """Return who holds the key with this ID, None if it is not valid."""
        ...


class RequestObserver(Protocol):
    """Is told about every request, for metrics."""

    def request_started(self) -> None:
        """Hear that a request came in."""
        ...

    def request_finished(self, route: str, method: str, status: int, seconds: float) -> None:
        """Hear how it ended; route is a pattern, never the path itself."""
        ...


class QueryRequest(BaseModel):
    """A question over the team's files and the shared ones."""

    model_config = ConfigDict(extra="forbid")

    question: Annotated[str, Field(min_length=1, max_length=2000)]
    model: Annotated[str | None, Field(min_length=1, max_length=200, description="a model or alias; default: fast")] = (
        None
    )


class CitationBody(BaseModel):
    """A checked source: the quote stands in the document."""

    id: int
    document: str
    section: str
    quote: str


class QueryResponse(BaseModel):
    """An answer with its sources, or found: false."""

    answer: str
    found: bool
    citations: list[CitationBody]


class StatusBody(BaseModel):
    """The answer of the health routes."""

    status: str


class ErrorDetail(BaseModel):
    """What went wrong, in OpenAI's words."""

    message: str
    type: str
    code: str


class ErrorBody(BaseModel):
    """Every error's answer."""

    error: ErrorDetail


class _InvalidKeyError(Exception):
    """The request carries no valid team key."""


_bearer = HTTPBearer(auto_error=False, description="a team's API key")


# "default" also keeps FastAPI from describing a 422, which is never sent.
_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {"default": {"model": ErrorBody, "description": "Any error"}}


def create_app(answerer: Answerer, keys: Keys, default_model: str, checks: Sequence[Callable[[], None]]) -> FastAPI:
    """Return the API; checks raise UnavailableError while something it needs is down."""
    app = FastAPI(title="Switchyard knowledge base", version="1", redoc_url=None, responses=_ERROR_RESPONSES)
    _add_error_handlers(app)

    def key_holder(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]) -> Caller:
        if not keys.loaded:
            raise UnavailableError
        caller = keys.caller_with(credentials.credentials if credentials else "")
        if caller is None:
            raise _InvalidKeyError
        return caller

    # Plain functions run in worker threads, so a slow search holds up nobody else.
    @app.post("/v1/knowledge/query")
    def query(request: QueryRequest, caller: Annotated[Caller, Depends(key_holder)]) -> QueryResponse:
        """Answer a question from the team's files, with checked sources."""
        return answer_for(answerer, caller, request, default_model)

    @app.get("/health")
    def health() -> StatusBody:
        """Say that the process runs."""
        return StatusBody(status="ok")

    @app.get("/ready")
    def ready() -> StatusBody:
        """Say that questions can be answered."""
        if not keys.loaded:
            raise UnavailableError
        for check in checks:
            check()
        return StatusBody(status="ready")

    return app


def answer_for(answerer: Answerer, caller: Caller, request: QueryRequest, default_model: str) -> QueryResponse:
    """Answer the caller's question."""
    started = perf_counter()
    answer = answerer.answer(Question(caller.team, caller.key_id, request.question, request.model or default_model))
    _LOG.info("question answered", extra={"found": answer.found, "duration_ms": _since(started)})
    citations = [
        CitationBody(id=citation.id, document=citation.document, section=citation.section, quote=citation.quote)
        for citation in answer.citations
    ]
    return QueryResponse(answer=answer.text, found=answer.found, citations=citations)


def add_metrics(app: FastAPI, observer: RequestObserver, registry: CollectorRegistry) -> None:
    """Tell observer about every request, and add the route Prometheus reads."""

    @app.middleware("http")
    async def observe(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        started = perf_counter()
        observer.request_started()
        status = 500  # what an unexpected error becomes further out
        try:
            response = await call_next(request)
            status = response.status_code
        finally:
            route = getattr(request.scope.get("route"), "path", "unmatched")
            observer.request_finished(route, request.method, status, perf_counter() - started)
        return response

    @app.get("/metrics", include_in_schema=False)
    def metrics() -> Response:
        return Response(generate_latest(registry), media_type=CONTENT_TYPE_LATEST)


def _since(started: float) -> int:
    return round((perf_counter() - started) * 1000)


def error_answer(
    status: int, message: str, kind: str, code: str, headers: Mapping[str, str] | None = None
) -> JSONResponse:
    """Return an error in OpenAI's shape."""
    return JSONResponse({"error": {"message": message, "type": kind, "code": code}}, status, headers)


def _add_error_handlers(app: FastAPI) -> None:
    """Map errors to answers that never repeat what was sent or stored."""

    @app.exception_handler(RequestValidationError)
    def invalid(_: Request, error: RequestValidationError) -> Response:
        fields = sorted({".".join(str(part) for part in problem["loc"][1:]) or "body" for problem in error.errors()})
        return error_answer(400, f"invalid: {', '.join(fields)}", "invalid_request_error", "invalid_request")

    @app.exception_handler(_InvalidKeyError)
    def invalid_key(_: Request, __: _InvalidKeyError) -> Response:
        headers = {"WWW-Authenticate": "Bearer"}
        return error_answer(401, "a valid API key is required", "invalid_request_error", "invalid_api_key", headers)

    @app.exception_handler(HTTPException)
    def http(_: Request, error: HTTPException) -> Response:
        code = {404: "not_found", 405: "method_not_allowed"}.get(error.status_code, "invalid_request")
        return error_answer(error.status_code, str(error.detail), "invalid_request_error", code, error.headers)

    @app.exception_handler(GatewayRefusedError)
    def refused(_: Request, error: GatewayRefusedError) -> Response:
        headers = {"Retry-After": error.retry_after} if error.retry_after else None
        return Response(error.body, error.status, headers, media_type="application/json")

    @app.exception_handler(MalformedReplyError)
    def malformed(_: Request, __: MalformedReplyError) -> Response:
        _LOG.warning("the model did not answer in the expected form")
        return error_answer(502, "the model did not answer in the expected form", "upstream_error", "upstream_error")

    @app.exception_handler(UnavailableError)
    def unavailable(_: Request, error: UnavailableError) -> Response:
        _LOG.warning("dependency unavailable", exc_info=error)
        headers = {"Retry-After": _RETRY_AFTER_SECONDS}
        return error_answer(503, "the knowledge base is not available now", "server_error", "not_ready", headers)

    @app.exception_handler(Exception)
    def unexpected(_: Request, __: Exception) -> Response:
        return error_answer(500, "internal error", "server_error", "internal_error")
