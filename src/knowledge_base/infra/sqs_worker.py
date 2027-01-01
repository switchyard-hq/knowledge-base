"""Takes S3 notifications from SQS and has each file they name looked at again; also sends such notifications."""

from __future__ import annotations

import json
import logging
from contextlib import contextmanager
from threading import Event, Thread
from typing import TYPE_CHECKING
from urllib.parse import quote_plus, unquote_plus

from botocore.exceptions import BotoCoreError, ClientError

from knowledge_base.errors import UnavailableError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    # Only installed for development.
    from mypy_boto3_sqs import SQSClient

_LOG = logging.getLogger(__name__)
# Also the longest a worker takes to notice that it should stop.
_LONGEST_POLL_SECONDS = 5
_PAUSE_AFTER_ERROR_SECONDS = 5


class SqsQueue:
    """Implements ingestion.manage_files.Queue."""

    def __init__(self, client: SQSClient, queue_url: str) -> None:
        self._client = client
        self._queue_url = queue_url

    def ask_for(self, key: str) -> None:
        """Send what S3 would send if the file had just changed."""
        body = json.dumps({"Records": [{"s3": {"object": {"key": quote_plus(key)}}}]})
        try:
            self._client.send_message(QueueUrl=self._queue_url, MessageBody=body)
        except (BotoCoreError, ClientError) as err:
            raise UnavailableError from err


class SqsWorker:
    """Handles one message at a time; add workers to go faster.

    A message is removed only when every file in it is done. One that fails
    comes back after hold_seconds, and the queue's redrive policy moves it to
    the failed-message queue after its last try.
    """

    def __init__(
        self, client: SQSClient, queue_url: str, hold_seconds: int, reconcile: Callable[[str], object]
    ) -> None:
        self._client = client
        self._queue_url = queue_url
        self._hold_seconds = hold_seconds
        self._reconcile = reconcile

    def run(self, stop: Event) -> None:
        """Work until stop is set, finishing the message in hand."""
        while not stop.is_set():
            try:
                self._take_one()
            except (BotoCoreError, ClientError):
                _LOG.exception("queue unavailable")
                stop.wait(_PAUSE_AFTER_ERROR_SECONDS)

    def _take_one(self) -> None:
        received = self._client.receive_message(
            QueueUrl=self._queue_url,
            MaxNumberOfMessages=1,
            WaitTimeSeconds=_LONGEST_POLL_SECONDS,
            VisibilityTimeout=self._hold_seconds,
        )
        for message in received.get("Messages", []):
            message_id, receipt = message["MessageId"], message["ReceiptHandle"]
            try:
                with self._held(receipt):
                    results = [self._reconcile(key) for key in read_keys(message["Body"])]
            except Exception:  # noqa: BLE001 - whatever broke, the message must come back
                _LOG.exception("message failed", extra={"message_id": message_id})
                continue
            self._client.delete_message(QueueUrl=self._queue_url, ReceiptHandle=receipt)
            _LOG.info("message done", extra={"message_id": message_id, "results": [str(result) for result in results]})

    @contextmanager
    def _held(self, receipt: str) -> Iterator[None]:
        """Keep the message hidden from other workers for as long as the block runs."""
        done = Event()

        def extend() -> None:
            while not done.wait(self._hold_seconds / 2):
                try:
                    self._client.change_message_visibility(
                        QueueUrl=self._queue_url, ReceiptHandle=receipt, VisibilityTimeout=self._hold_seconds
                    )
                except (BotoCoreError, ClientError):
                    _LOG.exception("message hold not extended")

        extender = Thread(target=extend, daemon=True)
        extender.start()
        try:
            yield
        finally:
            done.set()
            extender.join()


def read_keys(body: str) -> list[str]:
    """Return the files a notification names; none for S3's test message and for folders."""
    event = json.loads(body)
    if event.get("Event") == "s3:TestEvent":
        return []
    keys = [unquote_plus(record["s3"]["object"]["key"]) for record in event["Records"]]
    return [key for key in dict.fromkeys(keys) if not key.endswith("/")]
