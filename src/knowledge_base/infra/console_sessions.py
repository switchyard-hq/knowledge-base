"""Knows who is signed in to the console, by asking team-manager every time."""

from typing import Literal
from uuid import UUID

import httpx
from pydantic import BaseModel

from knowledge_base.unavailable import UnavailableError


class Person(BaseModel):
    """Someone signed in to the console."""

    id: UUID
    role: Literal["member", "approver", "admin"]


class _CheckedSession(BaseModel):
    person: Person | None


class ConsoleSessions:
    """Keeps no answer, so signing out, a new role or removing a person counts at once."""

    def __init__(self, client: httpx.Client) -> None:
        self._client = client

    def person_of(self, session: str) -> Person | None:
        """Return who is signed in with session, None if nobody is."""
        try:
            response = self._client.post("/internal/v1/session-check", json={"session": session}).raise_for_status()
            return _CheckedSession.model_validate_json(response.content).person
        except (httpx.HTTPError, ValueError) as error:
            message = "who is signed in cannot be checked"
            raise UnavailableError(message) from error
