"""What Prometheus reads: each metric moves when what it counts happens."""

from collections.abc import Callable
from functools import partial
from uuid import uuid4

import boto3
import httpx
from botocore.config import Config as BotoConfig
from conftest import System
from prometheus_client import CollectorRegistry
from prometheus_client.parser import text_string_to_metric_families

from knowledge_base.documents.register import Status
from knowledge_base.infra.metrics import FileMetrics, QueueMetrics
from knowledge_base.unavailable import UnavailableError

QUERY = "/v1/knowledge/query"


class Scrape:
    """One look at a process's metrics; a metric that is not there reads as None."""

    def __init__(self, text: str) -> None:
        self._samples = {
            (sample.name.removeprefix("switchyard_"), frozenset(sample.labels.items())): sample.value
            for family in text_string_to_metric_families(text)
            for sample in family.samples
        }

    def get(self, name: str, **labels: str) -> float | None:
        return self._samples.get((name, frozenset(labels.items())))

    def value(self, name: str, **labels: str) -> float:
        found = self.get(name, **labels)
        assert found is not None, f"{name} {labels}"
        return found


def _api(system: System) -> Scrape:
    return Scrape(system.http.get("/metrics").raise_for_status().text)


def _worker(system: System) -> Scrape:
    return Scrape(httpx.get(f"http://127.0.0.1:{system.config.worker.metrics_port}/metrics").raise_for_status().text)


def test_questions_are_counted_and_timed(system: System) -> None:
    system.put("knowledge/shared/fountain.txt", "The fountain runs from April to October.")
    before = _api(system)
    assert system.ask("When does the fountain run?").json()["found"]
    assert not system.ask("What is the boiling point of tungsten?").json()["found"]
    after = _api(system)

    def added(name: str, **labels: str) -> float:
        return after.value(name, **labels) - (before.get(name, **labels) or 0)

    assert added("knowledge_questions_total", result="answered") == 1
    assert added("knowledge_questions_total", result="nothing") == 1
    assert added("knowledge_search_duration_seconds_count") == 2
    assert added("knowledge_model_duration_seconds_count") == 1
    assert added("http_requests_total", route=QUERY, method="POST", status="200") == 2
    assert added("http_request_duration_seconds_count", route=QUERY, method="POST") == 2
    assert after.value("inflight_requests") == 1  # the scrape itself


def test_a_path_never_becomes_a_label(system: System) -> None:
    system.http.get("/zanzibar")
    system.admin("POST", f"/files/{uuid4()}/check-again")
    metrics = _api(system)
    assert metrics.value("http_requests_total", route="unmatched", method="GET", status="404") >= 1
    pattern = "/admin/v1/knowledge/files/{file_id}/check-again"
    assert metrics.value("http_requests_total", route=pattern, method="POST", status="404") >= 1


def test_files_are_counted_by_result_and_by_status(system: System) -> None:
    def processed(result: str) -> float:
        return _worker(system).value("knowledge_file_duration_seconds_count", result=result)

    def stored(status: str) -> float:
        return _api(system).value("knowledge_files", status=status)

    assert processed("failed") >= 0  # there before any failure
    contents = {"ready": "The bakery opens at six.", "refused": "| Name | Salary |\n|---|---|\n| Ali | 515151 |"}
    before = {result: (processed(result), stored(result)) for result in contents}
    for result, content in contents.items():
        system.put(f"knowledge/shared/counted-{result}.md", content, expect=result)
        system.eventually(partial(_is_above, processed, result, before[result][0]), f"{result} counted")
        assert stored(result) == before[result][1] + 1


def _is_above(read: Callable[[str], float], name: str, value: float) -> bool:
    return read(name) > value


def test_the_api_reports_what_waits_and_what_failed(system: System) -> None:
    assert _api(system).value("knowledge_queue_up") == 1
    failed = _api(system).value("knowledge_queue_messages", state="failed")
    system.sqs.send_message(QueueUrl=system.config.aws.failed_queue_url, MessageBody="given up on")
    assert _api(system).value("knowledge_queue_messages", state="failed") == failed + 1


def test_waiting_messages_are_told_from_those_in_work(system: System) -> None:
    # A queue of its own: the worker would empty the real one.
    queue_url = system.sqs.create_queue(QueueName=f"idle-{uuid4()}")["QueueUrl"]
    for number in range(3):
        system.sqs.send_message(QueueUrl=queue_url, MessageBody=str(number))
    system.sqs.receive_message(QueueUrl=queue_url, MaxNumberOfMessages=1, VisibilityTimeout=600)
    registry = CollectorRegistry()
    registry.register(QueueMetrics(system.sqs, queue_url, system.config.aws.failed_queue_url))
    counts = [
        registry.get_sample_value("switchyard_knowledge_queue_messages", {"state": state})
        for state in ("waiting", "in_work")
    ]
    assert counts == [2, 1]


def test_a_queue_that_does_not_answer_is_reported_and_the_rest_still_read() -> None:
    nobody = "http://127.0.0.1:1"
    client = boto3.client(
        "sqs", region_name="us-east-1", endpoint_url=nobody, config=BotoConfig(retries={"total_max_attempts": 1})
    )

    def broken() -> dict[Status, int]:
        raise UnavailableError

    registry = CollectorRegistry()
    registry.register(QueueMetrics(client, nobody, nobody))
    registry.register(FileMetrics(broken))
    names = {family.name for family in registry.collect()}
    assert names == {"switchyard_knowledge_queue_up"}
    assert registry.get_sample_value("switchyard_knowledge_queue_up") == 0


def test_the_age_of_the_keys_is_reported(system: System) -> None:
    assert 0 < _api(system).value("policy_snapshot_age_seconds") < 10


def test_metrics_are_not_part_of_the_published_api(system: System) -> None:
    assert "/metrics" not in system.http.get("/openapi.json").json()["paths"]
