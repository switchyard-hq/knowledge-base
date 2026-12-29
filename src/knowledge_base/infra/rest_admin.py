"""The admins' routes: the files' states, and a way to have one checked again."""

import logging
from hmac import compare_digest
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Query
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import AwareDatetime, BaseModel
from starlette.exceptions import HTTPException
from starlette.requests import Request

from knowledge_base.documents.register import Status
from knowledge_base.ingestion.files import ManageFiles

_LOG = logging.getLogger(__name__)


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


class _NotAdminError(Exception):
    """The request carries no valid admin token."""


_bearer = HTTPBearer(auto_error=False, scheme_name="AdminToken", description="the admin token")


def add_admin_routes(app: FastAPI, files: ManageFiles, admin_token: str) -> None:
    """Add the routes under /admin/v1/knowledge/."""

    def admin(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]) -> None:
        given = credentials.credentials if credentials else ""
        if not compare_digest(given.encode(), admin_token.encode()):
            _LOG.warning("admin token refused")
            raise _NotAdminError

    @app.exception_handler(_NotAdminError)
    def not_admin(_: Request, __: _NotAdminError) -> JSONResponse:
        error = {"message": "a valid admin token is required", "type": "invalid_request_error", "code": "unauthorized"}
        return JSONResponse({"error": error}, 401, {"WWW-Authenticate": "Bearer"})

    routes = APIRouter(prefix="/admin/v1/knowledge", dependencies=[Depends(admin)])

    @routes.get("/files")
    def list_files(
        status: Status | None = None,
        after: Annotated[str, Query(max_length=1024)] = "",
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
    ) -> FilesBody:
        """List the files in the order of their keys."""
        found = files.list_files(status, after, limit + 1)
        page = [
            FileBody(id=f.id, key=f.key, status=f.status, reason=f.reason, passages=f.passages, updated_at=f.updated_at)
            for f in found[:limit]
        ]
        return FilesBody(files=page, next_after=page[-1].key if len(found) > limit else None)

    @routes.post("/files/{file_id}/check-again", status_code=202)
    def check_again(file_id: UUID) -> None:
        """Have a file processed from the start, even if it has not changed."""
        if not files.check_again(file_id):
            raise HTTPException(404, "no such file")
        _LOG.info("file to be checked again", extra={"document_id": str(file_id)})

    app.include_router(routes)
