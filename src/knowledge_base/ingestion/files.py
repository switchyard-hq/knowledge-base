"""What an admin sees of the files, and can do about them."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from knowledge_base.documents.register import Status


@dataclass(frozen=True, slots=True)
class FileRecord:
    """A file as admins see it; reason says why it is refused."""

    id: UUID
    key: str
    status: Status
    reason: str | None
    passages: int
    updated_at: datetime


class FileRecords(Protocol):
    """The record of every file."""

    def list_files(self, status: Status | None, after: str, limit: int) -> Sequence[FileRecord]:
        """Return the files whose key follows after, in the order of their keys."""
        ...

    def reopen(self, file_id: UUID) -> str | None:
        """Mark the file as not processed yet and return its key, None if it is unknown; what is live stays live."""
        ...


class Queue(Protocol):
    """Where the workers get their work."""

    def ask_for(self, key: str) -> None:
        """Have a worker look at the file."""
        ...


class ManageFiles:
    """The admins' use case."""

    def __init__(self, records: FileRecords, queue: Queue) -> None:
        self._records = records
        self._queue = queue

    def list_files(self, status: Status | None, after: str, limit: int) -> Sequence[FileRecord]:
        """Return the files whose key follows after, in the order of their keys."""
        return self._records.list_files(status, after, limit)

    def check_again(self, file_id: UUID) -> bool:
        """Have the file processed from the start, even if it has not changed; False if it is unknown."""
        key = self._records.reopen(file_id)
        if key is None:
            return False
        self._queue.ask_for(key)
        return True
