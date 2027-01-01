"""Knows which team an API key belongs to, from team-manager's key snapshot."""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from threading import Event
from time import monotonic
from uuid import UUID

import httpx
from pydantic import BaseModel

_LOG = logging.getLogger(__name__)


class _Team(BaseModel):
    slug: str


class _Credential(BaseModel):
    key_id: UUID
    key_hash: str
    expires_at: datetime | None
    team: _Team


class _Snapshot(BaseModel):
    credentials: list[_Credential]


@dataclass(frozen=True, slots=True)
class Caller:
    """Who asks: a team, through one of its keys."""

    team: str
    key_id: UUID


@dataclass(frozen=True, slots=True)
class _Holder:
    caller: Caller
    expires_at: datetime | None


@dataclass(frozen=True, slots=True)
class _Holders:
    by_hash: dict[str, _Holder]
    by_id: dict[UUID, _Holder]


class KeyDirectory:
    """Holds the last good snapshot, so an outage of team-manager stops nobody."""

    def __init__(self, client: httpx.Client, refresh_seconds: float) -> None:
        self._client = client
        self._refresh_seconds = refresh_seconds
        self._holders: _Holders | None = None
        self._read_at = 0.0

    @property
    def loaded(self) -> bool:
        """Whether a snapshot has ever been read."""
        return self._holders is not None

    def age_seconds(self) -> float:
        """Return how long ago the snapshot was read, 0 before the first one."""
        return monotonic() - self._read_at if self.loaded else 0

    def caller_with(self, key: str) -> Caller | None:
        """Return who holds the key, None for an unknown or expired one."""
        return _active(self._holders.by_hash.get(sha256(key.encode()).hexdigest())) if self._holders else None

    def caller_by_id(self, key_id: UUID) -> Caller | None:
        """Return who holds the key with this ID; an ID is no secret, so only for services."""
        return _active(self._holders.by_id.get(key_id)) if self._holders else None

    def run(self, stop: Event) -> None:
        """Refresh the snapshot until stop is set."""
        while True:
            try:
                self.refresh()
            except (httpx.HTTPError, ValueError):
                _LOG.exception("key snapshot not refreshed")
            if stop.wait(self._refresh_seconds):
                return

    def refresh(self) -> None:
        """Replace the snapshot with the current one."""
        response = self._client.get("/internal/v1/key-snapshot").raise_for_status()
        snapshot = _Snapshot.model_validate_json(response.content)
        self._read_at = monotonic()
        holders = [
            (credential, _Holder(Caller(credential.team.slug, credential.key_id), credential.expires_at))
            for credential in snapshot.credentials
        ]
        self._holders = _Holders(
            {credential.key_hash: holder for credential, holder in holders},
            {credential.key_id: holder for credential, holder in holders},
        )


def _active(holder: _Holder | None) -> Caller | None:
    if holder is None or (holder.expires_at and holder.expires_at <= datetime.now(UTC)):
        return None
    return holder.caller
