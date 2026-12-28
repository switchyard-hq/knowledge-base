"""Makes one file searchable, or takes it out, whatever happened to it.

A notification only means "look at this file again": its state in the bucket
now decides what to do. Repeated, late and out-of-order notifications are
therefore harmless, and a run that stopped halfway is finished by the next.
"""

from collections.abc import Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Protocol
from uuid import UUID, uuid4

from knowledge_base.documents.location import Location, MisplacedFileError, locate
from knowledge_base.documents.register import Document, Status
from knowledge_base.documents.text import Passage, TokenCounter, pack, read_blocks
from knowledge_base.protection.filter import Filter, RefusedFileError, normalise

LARGEST_FILE_BYTES = 25 * 1024 * 1024
READABLE_SUFFIXES = frozenset({".md", ".txt"})

# States in which an unchanged file needs no more work.
_SETTLED = frozenset({Status.READY, Status.REFUSED})


@dataclass(frozen=True, slots=True)
class FileInfo:
    """A file in the bucket; etag changes whenever its content does."""

    etag: str
    size: int


class Bucket(Protocol):
    """The files as they are now."""

    def describe(self, key: str) -> FileInfo | None:
        """Return the file's current state, or None when it is gone."""
        ...

    def read(self, key: str, etag: str) -> bytes:
        """Return the content etag names, or fail if the file has changed since."""
        ...


class Register(Protocol):
    """The record of every file; each call is saved before it returns."""

    def lock(self, key: str) -> AbstractContextManager[None]:
        """Keep other workers off this file until the block ends."""
        ...

    def find(self, key: str) -> Document | None:
        """Return the file's record, if it has one."""
        ...

    def start(self, key: str, etag: str) -> Document:
        """Record that this content is being processed; the live version stays live."""
        ...

    def publish(self, document_id: UUID, version: UUID, passages: int) -> None:
        """Make version the live one."""
        ...

    def refuse(self, document_id: UUID, reason: str) -> None:
        """Record why the file is refused; no version is live from then on."""
        ...

    def fail(self, document_id: UUID) -> None:
        """Record that processing broke; the live version stays live."""
        ...

    def delete(self, document_id: UUID) -> None:
        """Record that the file is gone; no version is live from then on."""
        ...


class Index(Protocol):
    """The searchable passages."""

    def add(self, document_id: UUID, version: UUID, location: Location, passages: Sequence[Passage]) -> None:
        """Save a version's passages."""
        ...

    def keep_only(self, document_id: UUID, version: UUID | None) -> None:
        """Remove every passage of the document but this version's; None removes them all."""
        ...


class _UnreadableFileError(Exception):
    """The file cannot be used; the message is the reason an admin reads."""


class Ingest:
    """The worker's use case."""

    def __init__(
        self, bucket: Bucket, register: Register, index: Index, sensitive: Filter, count_tokens: TokenCounter
    ) -> None:
        self._bucket = bucket
        self._register = register
        self._index = index
        self._filter = sensitive
        self._count_tokens = count_tokens

    def reconcile(self, key: str) -> Status:
        """Bring the search index in line with the file; safe to repeat."""
        with self._register.lock(key):
            file = self._bucket.describe(key)
            known = self._register.find(key)
            if file is None:
                return self._remove(known)
            if known and known.etag == file.etag and known.status in _SETTLED:
                # An earlier run may have stopped before clearing old passages.
                self._index.keep_only(known.id, known.live_version)
                return known.status
            document = self._register.start(key, file.etag)
            try:
                return self._process(key, file, document)
            except Exception:
                self._register.fail(document.id)
                raise

    def _remove(self, known: Document | None) -> Status:
        if known:
            self._register.delete(known.id)
            self._index.keep_only(known.id, None)
        return Status.DELETED

    def _process(self, key: str, file: FileInfo, document: Document) -> Status:
        try:
            location = locate(key)
            self._filter.check_name(location.name)
            passages = self._read_passages(location, file)
        except MisplacedFileError:
            return self._refuse(document, "not in a team's folder or the shared folder")
        except RefusedFileError as refused:
            return self._refuse(document, f"holds sensitive data: {', '.join(refused.kinds)}")
        except _UnreadableFileError as unreadable:
            return self._refuse(document, str(unreadable))
        version = uuid4()
        self._index.add(document.id, version, location, passages)
        self._register.publish(document.id, version, len(passages))
        self._index.keep_only(document.id, version)
        return Status.READY

    def _refuse(self, document: Document, reason: str) -> Status:
        self._register.refuse(document.id, reason)
        self._index.keep_only(document.id, None)
        return Status.REFUSED

    def _read_passages(self, location: Location, file: FileInfo) -> list[Passage]:
        if PurePosixPath(location.name).suffix.lower() not in READABLE_SUFFIXES:
            message = "not a kind of file that can be read"
            raise _UnreadableFileError(message)
        if file.size > LARGEST_FILE_BYTES:
            message = "larger than 25 MB"
            raise _UnreadableFileError(message)
        try:
            text = self._bucket.read(location.key, file.etag).decode("utf-8-sig")
        except UnicodeDecodeError as err:
            message = "not UTF-8 text"
            raise _UnreadableFileError(message) from err
        cleaned = self._filter.clean_blocks(read_blocks(normalise(text)))
        # Paragraphs harmless alone can tell something together, so passages are checked as well.
        passages = [p for p in pack(cleaned.blocks, self._count_tokens) if not self._filter.is_sensitive(p.text)]
        if not passages:
            message = "no text left to search"
            raise _UnreadableFileError(message)
        return passages
