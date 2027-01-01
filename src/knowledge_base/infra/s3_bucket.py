"""Reads files from S3."""

from __future__ import annotations

from typing import TYPE_CHECKING

from botocore.exceptions import ClientError

from knowledge_base.ingestion.ingest_files import FileInfo

if TYPE_CHECKING:
    from collections.abc import Iterator

    # Only installed for development.
    from mypy_boto3_s3 import S3Client

# Also the prefix of the bucket's event notification.
_REPORTED_PREFIX = "knowledge/"


class S3Bucket:
    """Implements ingestion.ingest_files.Bucket and ingestion.manage_files.Folder.

    It needs read and list rights: without list, S3 calls a missing file 403.
    """

    def __init__(self, client: S3Client, name: str) -> None:
        self._client = client
        self._name = name

    def describe(self, key: str) -> FileInfo | None:
        """Return the file's current state, or None when it is gone."""
        try:
            head = self._client.head_object(Bucket=self._name, Key=key)
        except ClientError as err:
            if err.response["Error"]["Code"] in {"404", "NoSuchKey"}:
                return None
            raise
        return FileInfo(head["ETag"], head["ContentLength"])

    def list_keys(self) -> Iterator[str]:
        """Return every file the bucket reports to the queue; folders are not files."""
        for page in self._client.get_paginator("list_objects_v2").paginate(Bucket=self._name, Prefix=_REPORTED_PREFIX):
            yield from (file["Key"] for file in page.get("Contents", []) if not file["Key"].endswith("/"))

    def read(self, key: str, etag: str) -> bytes:
        """Return the content etag names; S3 answers 412 if the file has changed since."""
        with self._client.get_object(Bucket=self._name, Key=key, IfMatch=etag)["Body"] as body:
            return body.read()
