"""What Prometheus reads from each process: how much was done, how long it took, and what is waiting."""

from __future__ import annotations

import logging
from time import perf_counter
from typing import TYPE_CHECKING

from botocore.exceptions import BotoCoreError, ClientError
from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, ProcessCollector, disable_created_metrics
from prometheus_client.core import GaugeMetricFamily
from prometheus_client.registry import Collector

from knowledge_base.documents.document import Status
from knowledge_base.errors import UnavailableError

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
    from uuid import UUID

    # Only installed for development.
    from mypy_boto3_sqs import SQSClient

    from knowledge_base.answering.answer_question import Answer, Model, Question, Search, SearchHit
    from knowledge_base.documents.location import Audience
    from knowledge_base.infra.rest_api import Answerer

_LOG = logging.getLogger(__name__)

# The same names as the other services' (switchyard-platform's README lists them all).
_METRIC_PREFIX = "switchyard_"
_SERVICE_PREFIX = f"{_METRIC_PREFIX}knowledge_"

_REQUEST_BUCKETS = (0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60)
_FILE_BUCKETS = (0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 300, 900)


def new_registry() -> CollectorRegistry:
    """Return a registry holding the process's own memory and CPU."""
    # Else every counter has a second series, which nothing reads.
    disable_created_metrics()  # type: ignore[no-untyped-call]
    registry = CollectorRegistry()
    ProcessCollector(registry=registry)
    return registry


class HttpMetrics:
    """Implements rest.RequestObserver."""

    def __init__(self, registry: CollectorRegistry) -> None:
        self._requests = Counter(
            f"{_METRIC_PREFIX}http_requests",
            "HTTP requests, by route pattern, method and status.",
            ["route", "method", "status"],
            registry=registry,
        )
        self._duration = Histogram(
            f"{_METRIC_PREFIX}http_request_duration_seconds",
            "HTTP request duration, by route pattern and method.",
            ["route", "method"],
            buckets=_REQUEST_BUCKETS,
            registry=registry,
        )
        self._inflight = Gauge(f"{_METRIC_PREFIX}inflight_requests", "HTTP requests being served.", registry=registry)

    def request_started(self) -> None:
        """Count a request in flight."""
        self._inflight.inc()

    def request_finished(self, route: str, method: str, status: int, seconds: float) -> None:
        """Count a finished request."""
        self._inflight.dec()
        self._requests.labels(route, method, str(status)).inc()
        self._duration.labels(route, method).observe(seconds)


class CountedAnswerer:
    """An Answerer that counts how often something was found."""

    def __init__(self, answerer: Answerer, registry: CollectorRegistry) -> None:
        self._answerer = answerer
        self._questions = Counter(
            f"{_SERVICE_PREFIX}questions",
            "Questions, by result: answered, or nothing (none found, or the answer was withheld).",
            ["result"],
            registry=registry,
        )
        for result in ("answered", "nothing"):
            self._questions.labels(result)

    def answer(self, question: Question) -> Answer:
        """Return a sourced answer, or say that none was found."""
        answer = self._answerer.answer(question)
        self._questions.labels("answered" if answer.found else "nothing").inc()
        return answer


class TimedSearch:
    """A Search that measures itself."""

    def __init__(self, search: Search, registry: CollectorRegistry) -> None:
        self._search = search
        self._duration = Histogram(
            f"{_SERVICE_PREFIX}search_duration_seconds",
            "Time to find a question's passages.",
            buckets=_REQUEST_BUCKETS,
            registry=registry,
        )

    def find(self, question: str, audiences: Collection[Audience], limit: int) -> list[SearchHit]:
        """Return the passages open to any of these audiences that fit the question, best first."""
        with self._duration.time():
            return self._search.find(question, audiences, limit)


class TimedModel:
    """A Model that measures itself."""

    def __init__(self, model: Model, registry: CollectorRegistry) -> None:
        self._model = model
        self._duration = Histogram(
            f"{_SERVICE_PREFIX}model_duration_seconds",
            "Time the gateway took to return a model's reply.",
            buckets=_REQUEST_BUCKETS,
            registry=registry,
        )

    def complete(self, key_id: UUID, model: str, instructions: str, message: str) -> str:
        """Return the model's reply."""
        with self._duration.time():
            return self._model.complete(key_id, model, instructions, message)


class TimedReconcile:
    """IngestFiles.reconcile, measured: the count of its results says whether files still get done."""

    def __init__(self, reconcile: Callable[[str], Status], registry: CollectorRegistry) -> None:
        self._reconcile = reconcile
        self._duration = Histogram(
            f"{_SERVICE_PREFIX}file_duration_seconds",
            "Time to process a file, by result: ready, refused, deleted or failed.",
            ["result"],
            buckets=_FILE_BUCKETS,
            registry=registry,
        )
        # Present from the start, so that the first file already counts as an increase.
        for result in (Status.READY, Status.REFUSED, Status.DELETED, Status.FAILED):
            self._duration.labels(result)

    def __call__(self, key: str) -> Status:
        """Bring the search index in line with the file."""
        started = perf_counter()
        result = Status.FAILED
        try:
            result = self._reconcile(key)
        finally:
            self._duration.labels(result).observe(perf_counter() - started)
        return result


def add_key_age(age_seconds: Callable[[], float], registry: CollectorRegistry) -> None:
    """Report how old the key snapshot is; the gateways' alert on it covers this service too."""
    gauge = Gauge(
        f"{_METRIC_PREFIX}policy_snapshot_age_seconds",
        "Age of the key snapshot; 0 before the first load.",
        registry=registry,
    )
    gauge.set_function(age_seconds)


class _ReadWhenAsked(Collector):
    """Reads state kept elsewhere at each scrape."""

    def describe(self) -> Iterable[GaugeMetricFamily]:
        """Return nothing, so that registering reads nothing yet."""
        return []


class QueueMetrics(_ReadWhenAsked):
    """The queues' lengths.

    The api reports them, not the worker: a worker that is down could not say
    that its messages pile up.
    """

    def __init__(self, client: SQSClient, queue_url: str, failed_queue_url: str) -> None:
        self._client = client
        self._queue_url = queue_url
        self._failed_queue_url = failed_queue_url

    def collect(self) -> Iterator[GaugeMetricFamily]:
        """Ask SQS; without an answer say so, and leave the lengths out."""
        up = GaugeMetricFamily(f"{_SERVICE_PREFIX}queue_up", "1 if the queues' lengths could be read.")
        try:
            waiting, in_work = self._count(self._queue_url)
            failed = sum(self._count(self._failed_queue_url))
        except (BotoCoreError, ClientError):
            _LOG.exception("queue lengths not read")
            up.add_metric([], 0)
            yield up
            return
        up.add_metric([], 1)
        yield up
        messages = GaugeMetricFamily(
            f"{_SERVICE_PREFIX}queue_messages",
            "Messages about changed files: waiting, in_work (or waiting to be tried again), or failed for good.",
            labels=["state"],
        )
        for state, count in (("waiting", waiting), ("in_work", in_work), ("failed", failed)):
            messages.add_metric([state], count)
        yield messages

    def _count(self, queue_url: str) -> tuple[int, int]:
        attributes = self._client.get_queue_attributes(
            QueueUrl=queue_url,
            AttributeNames=["ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"],
        )["Attributes"]
        return (
            int(attributes["ApproximateNumberOfMessages"]),
            int(attributes["ApproximateNumberOfMessagesNotVisible"]),
        )


class FileMetrics(_ReadWhenAsked):
    """How many files are in each state."""

    def __init__(self, count_files: Callable[[], Mapping[Status, int]]) -> None:
        self._count_files = count_files

    def collect(self) -> Iterator[GaugeMetricFamily]:
        """Ask the register; without an answer leave the numbers out."""
        try:
            counts = self._count_files()
        except UnavailableError:
            _LOG.warning("files not counted", exc_info=True)
            return
        files = GaugeMetricFamily(f"{_SERVICE_PREFIX}files", "Files, by status.", labels=["status"])
        for status in Status:
            files.add_metric([status], counts.get(status, 0))
        yield files
