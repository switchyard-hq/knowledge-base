"""The routes for other Switchyard services, by the contract knowledge-base-internal.v1.yaml.

The edge never routes /internal/, and these routes are left out of the API's description.
"""

from collections.abc import Callable, Sequence
from hmac import compare_digest
from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field
from starlette.requests import Request

from knowledge_base.infra.key_directory import Caller
from knowledge_base.infra.rest import Answerer, Keys, QueryRequest, QueryResponse, answer_for, error_answer
from knowledge_base.unavailable import UnavailableError


class _InvalidServiceTokenError(Exception):
    """The request does not carry the services' token."""


class _KeyNotActiveError(Exception):
    """No active key has the ID the request names."""


class TextToCheck(BaseModel):
    """A text another service is about to store or send to a model."""

    model_config = ConfigDict(extra="forbid")

    text: Annotated[str, Field(min_length=1, max_length=20_000)]


class TextCheck(BaseModel):
    """What kinds of sensitive data the text holds; never the data itself."""

    sensitive: list[str]


_bearer = HTTPBearer(auto_error=False)


def _service_only(service_token: str) -> Callable[..., None]:
    """Return a dependency that lets only a holder of the token through."""

    def check(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]) -> None:
        given = credentials.credentials if credentials else ""
        if not compare_digest(given.encode(), service_token.encode()):
            raise _InvalidServiceTokenError

    return check


def add_internal_routes(app: FastAPI, answerer: Answerer, keys: Keys, default_model: str, service_token: str) -> None:
    """Let a service that holds the token ask for the team of a key, by the key's ID."""

    def named_caller(key_id: UUID, _: Annotated[None, Depends(_service_only(service_token))]) -> Caller:
        if not keys.loaded:
            raise UnavailableError
        caller = keys.caller_by_id(key_id)
        if caller is None:
            raise _KeyNotActiveError
        return caller

    @app.post("/internal/v1/keys/{key_id}/knowledge/query", include_in_schema=False)
    def query(request: QueryRequest, caller: Annotated[Caller, Depends(named_caller)]) -> QueryResponse:
        return answer_for(answerer, caller, request, default_model)

    @app.exception_handler(_InvalidServiceTokenError)
    def invalid_service_token(_: Request, __: _InvalidServiceTokenError) -> JSONResponse:
        headers = {"WWW-Authenticate": "Bearer"}
        message = "a valid service token is required"
        return error_answer(401, message, "invalid_request_error", "invalid_service_token", headers)

    @app.exception_handler(_KeyNotActiveError)
    def key_not_active(_: Request, __: _KeyNotActiveError) -> JSONResponse:
        return error_answer(403, "no active API key has this ID", "invalid_request_error", "key_not_active")


def add_text_check(app: FastAPI, kinds_in: Callable[[str], Sequence[str]], service_token: str) -> None:
    """Let a service that holds the token learn what a text gives away."""

    @app.post("/internal/v1/text-check", include_in_schema=False, dependencies=[Depends(_service_only(service_token))])
    def check_text(request: TextToCheck) -> TextCheck:
        return TextCheck(sensitive=list(kinds_in(request.text)))
