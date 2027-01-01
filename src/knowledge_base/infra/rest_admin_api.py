"""The admins' routes: the files' states, and a way to have one checked again."""

import logging
from hmac import compare_digest
from typing import Annotated, Protocol
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Query
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import AwareDatetime, BaseModel
from starlette.exceptions import HTTPException
from starlette.requests import Request

from knowledge_base.documents.document import Status
from knowledge_base.infra.console_sessions import Person
from knowledge_base.ingestion.manage_files import ManageFiles

_LOG = logging.getLogger(__name__)
# Holds the session of a person signed in to the console; team-manager sets it.
_SESSION_COOKIE = "switchyard_session"


class Sessions(Protocol):
    """Tells who is signed in to the console."""

    def person_of(self, session: str) -> Person | None:
        """Return who is signed in with session, None if nobody is."""
        ...


class FileBody(BaseModel):
    """A file's state; reason says why it is refused."""

    id: UUID
    key: str
    status: Status
    reason: str | None
    passages: int
    updated_at: AwareDatetime


class FilesBody(BaseModel):
    """Some files, and the key to pass as after for the next ones; null after the last."""

    files: list[FileBody]
    next_after: str | None


class _RefusedError(Exception):
    """The caller may not do this."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


_bearer = HTTPBearer(
    auto_error=False,
    scheme_name="AdminToken",
    description="the admin token; the console sends its session cookie instead",
)


def _check_person(request: Request, sessions: Sessions) -> Person:
    """Return the person signed in, if they may do what the request asks."""
    session = request.cookies.get(_SESSION_COOKIE)
    person = sessions.person_of(session) if session else None
    if person is None:
        raise _RefusedError(401, "unauthorized", "sign in, or send the admin token")
    if request.method != "GET":
        if person.role != "admin":
            raise _RefusedError(403, "forbidden", "only an admin may do this")
        # The browser sends the cookie by itself, so check that this site sent the request.
        if request.headers.get("Sec-Fetch-Site", "same-origin") not in {"same-origin", "none"}:
            raise _RefusedError(403, "forbidden", "requests from another site are refused")
    return person


def add_admin_routes(app: FastAPI, files: ManageFiles, admin_token: str, sessions: Sessions) -> None:
    """Add the routes under /admin/v1/knowledge/: anyone signed in may look, an admin may also act."""

    def caller(
        request: Request, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]
    ) -> Person | None:
        """Let in a person, or whoever holds the admin token (None)."""
        if "Authorization" not in request.headers:
            return _check_person(request, sessions)
        given = credentials.credentials if credentials else ""
        if not compare_digest(given.encode(), admin_token.encode()):
            _LOG.warning("admin token refused")
            raise _RefusedError(401, "unauthorized", "a valid admin token is required")
        return None

    @app.exception_handler(_RefusedError)
    def refused(_: Request, error: _RefusedError) -> JSONResponse:
        body = {"message": str(error), "type": "invalid_request_error", "code": error.code}
        headers = {"WWW-Authenticate": "Bearer"} if error.status == 401 else None  # noqa: PLR2004 - an HTTP status
        return JSONResponse({"error": body}, error.status, headers)

    routes = APIRouter(prefix="/admin/v1/knowledge", dependencies=[Depends(caller)])

    @routes.get("/files")
    def list_files(
        status: Status | None = None,
        after: Annotated[str, Query(max_length=1024)] = "",
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
    ) -> FilesBody:
        """List the files in the order of their keys."""
        found = files.list_files(status, after, limit + 1)
        page = [
            FileBody(
                id=file.id,
                key=file.key,
                status=file.status,
                reason=file.reason,
                passages=file.passages,
                updated_at=file.updated_at,
            )
            for file in found[:limit]
        ]
        return FilesBody(files=page, next_after=page[-1].key if len(found) > limit else None)

    @routes.post("/files/{file_id}/check-again", status_code=202)
    def check_again(file_id: UUID, person: Annotated[Person | None, Depends(caller)]) -> None:
        """Have a file processed from the start, even if it has not changed."""
        if not files.check_again(file_id):
            raise HTTPException(404, "no such file")
        _LOG.info(
            "file to be checked again",
            extra={"document_id": str(file_id), "by": str(person.id) if person else "admin token"},
        )

    app.include_router(routes)
