"""What the service remembers of each file: its state, and which version of it is live."""

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID


class Status(StrEnum):
    """Where a file is on its way to being searchable."""

    PROCESSING = "processing"
    READY = "ready"
    REFUSED = "refused"
    FAILED = "failed"
    DELETED = "deleted"


@dataclass(frozen=True, slots=True)
class Document:
    """A file as registered. Only passages of its live version may be found."""

    id: UUID
    status: Status
    etag: str
    live_version: UUID | None
