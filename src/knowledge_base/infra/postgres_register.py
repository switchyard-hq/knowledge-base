"""The file register in PostgreSQL, and its migrations."""

from collections.abc import Collection, Iterator, Sequence
from contextlib import contextmanager
from importlib.resources import as_file, files
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import TupleRow
from psycopg_pool import ConnectionPool
from yoyo import get_backend, read_migrations

from knowledge_base.documents.register import Document, Status
from knowledge_base.ingestion.files import FileRecord
from knowledge_base.unavailable import UnavailableError

type Pool = ConnectionPool[psycopg.Connection[TupleRow]]

# Held while migrating, so two processes starting together take turns.
_MIGRATION_LOCK = 0x6B6E6F77  # "know"
# Well within a Prometheus scrape, which would otherwise lose every metric.
_COUNT_TIMEOUT_SECONDS = 2


def migrate(dsn: str) -> None:
    """Apply the migrations that are not in the migrations table yet."""
    with psycopg.connect(dsn) as connection, as_file(files("knowledge_base") / "resources/migrations") as folder:
        connection.execute("SELECT pg_advisory_xact_lock(%s)", (_MIGRATION_LOCK,))
        # yoyo picks its driver by the scheme.
        backend = get_backend(f"postgresql+psycopg://{dsn.partition('://')[2]}", migration_table="migrations")
        backend.apply_migrations(backend.to_apply(read_migrations(str(folder))))


class PostgresRegister:
    """Implements ingestion.ingest.Register, ingestion.files.FileRecords and answering.answer.LiveVersions."""

    def __init__(self, pool: Pool) -> None:
        self._pool = pool

    @contextmanager
    def lock(self, key: str) -> Iterator[None]:
        """Hold an advisory lock on the file; a crashed worker's lock ends with its connection."""
        with self._pool.connection() as connection:
            connection.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (key,))
            yield

    def find(self, key: str) -> Document | None:
        """Return the file's record, if it has one."""
        with self._pool.connection() as connection:
            row = connection.execute(
                "SELECT id, status, etag, live_version FROM documents WHERE object_key = %s", (key,)
            ).fetchone()
        return Document(row[0], Status(row[1]), row[2], row[3]) if row else None

    def start(self, key: str, etag: str) -> Document:
        """Record that this content is being processed; the live version stays live."""
        with self._pool.connection() as connection:
            row = connection.execute(
                """
                INSERT INTO documents (id, object_key, status, etag) VALUES (%s, %s, 'processing', %s)
                ON CONFLICT ON CONSTRAINT uq_documents_object_key
                DO UPDATE SET status = 'processing', status_reason = NULL, etag = EXCLUDED.etag, updated_at = now()
                RETURNING id, live_version
                """,
                (uuid4(), key, etag),
            ).fetchone()
        if row is None:
            raise UnavailableError
        return Document(row[0], Status.PROCESSING, etag, row[1])

    def publish(self, document_id: UUID, version: UUID, passages: int) -> None:
        """Make version the live one."""
        self._execute(
            """
            UPDATE documents SET status = 'ready', live_version = %s, passage_count = %s, updated_at = now()
            WHERE id = %s
            """,
            (version, passages, document_id),
        )

    def refuse(self, document_id: UUID, reason: str) -> None:
        """Record why the file is refused; no version is live from then on."""
        self._execute(
            """
            UPDATE documents
            SET status = 'refused', status_reason = %s, live_version = NULL, passage_count = 0, updated_at = now()
            WHERE id = %s
            """,
            (reason, document_id),
        )

    def fail(self, document_id: UUID) -> None:
        """Record that processing broke; the live version stays live."""
        self._execute("UPDATE documents SET status = 'failed', updated_at = now() WHERE id = %s", (document_id,))

    def delete(self, document_id: UUID) -> None:
        """Record that the file is gone; no version is live from then on."""
        self._execute(
            """
            UPDATE documents
            SET status = 'deleted', status_reason = NULL, live_version = NULL, passage_count = 0, updated_at = now()
            WHERE id = %s
            """,
            (document_id,),
        )

    def list_files(self, status: Status | None, after: str, limit: int) -> Sequence[FileRecord]:
        """Return the files whose key follows after, in the order of their keys (uq_documents_object_key)."""
        try:
            with self._pool.connection() as connection:
                rows = connection.execute(
                    """
                    SELECT id, object_key, status, status_reason, passage_count, updated_at FROM documents
                    WHERE object_key > %(after)s AND (%(status)s::text IS NULL OR status = %(status)s)
                    ORDER BY object_key LIMIT %(limit)s
                    """,
                    {"after": after, "status": status, "limit": limit},
                ).fetchall()
        except psycopg.OperationalError as err:
            raise UnavailableError from err
        return [FileRecord(row[0], row[1], Status(row[2]), row[3], row[4], row[5]) for row in rows]

    def count_files(self) -> dict[Status, int]:
        """Return how many files are in each state; a state without files is left out."""
        try:
            with self._pool.connection(timeout=_COUNT_TIMEOUT_SECONDS) as connection:
                rows = connection.execute("SELECT status, count(*) FROM documents GROUP BY status").fetchall()
        except psycopg.OperationalError as err:
            raise UnavailableError from err
        return {Status(row[0]): row[1] for row in rows}

    def reopen(self, file_id: UUID) -> str | None:
        """Mark the file as not processed yet and return its key, None if it is unknown; what is live stays live."""
        try:
            with self._pool.connection() as connection:
                row = connection.execute(
                    """
                    UPDATE documents SET status = 'processing', status_reason = NULL, updated_at = now()
                    WHERE id = %s RETURNING object_key
                    """,
                    (file_id,),
                ).fetchone()
        except psycopg.OperationalError as err:
            raise UnavailableError from err
        return row[0] if row else None

    def reopen_all(self) -> Sequence[str]:
        """Mark every file as not processed yet and return their keys; what is live stays live."""
        with self._pool.connection() as connection:
            rows = connection.execute(
                """
                UPDATE documents SET status = 'processing', status_reason = NULL, updated_at = now()
                RETURNING object_key
                """
            ).fetchall()
        return [row[0] for row in rows]

    def live_versions(self, document_ids: Collection[UUID]) -> set[UUID]:
        """Return the live versions of these documents (pk_documents)."""
        try:
            with self._pool.connection() as connection:
                rows = connection.execute(
                    "SELECT live_version FROM documents WHERE id = ANY(%s) AND live_version IS NOT NULL",
                    (list(document_ids),),
                ).fetchall()
        except psycopg.OperationalError as err:
            raise UnavailableError from err
        return {row[0] for row in rows}

    def ping(self) -> None:
        """Raise UnavailableError unless the database answers."""
        self.live_versions([])

    def _execute(self, statement: str, values: tuple[object, ...]) -> None:
        with self._pool.connection() as connection:
            connection.execute(statement.encode(), values)
