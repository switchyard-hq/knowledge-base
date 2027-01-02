"""Starts what the service needs, then the service itself: both processes, as __main__ runs them."""

import io
import json
import os
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from dataclasses import dataclass
from pathlib import Path
from threading import Event, Thread

import boto3
import httpx
import psycopg
import pytest
from fake_services import KEYS, SERVICE_TOKEN, FakeServices, run_fake_services
from mypy_boto3_s3 import S3Client
from mypy_boto3_sqs import SQSClient
from mypy_boto3_sqs.literals import QueueAttributeNameType
from qdrant_client import QdrantClient
from testcontainers.core.container import DockerContainer
from testcontainers.core.wait_strategies import ExecWaitStrategy, HttpWaitStrategy

from knowledge_base.bootstrap import run_api, run_worker
from knowledge_base.config import Config, load_config
from knowledge_base.json_logs import set_up_logs

QDRANT_KEY = "qdrant-key-for-tests"
ADMIN_TOKEN = "admin-token-for-tests-0123456789abcdef"
PATIENCE_SECONDS = 30


@dataclass(frozen=True)
class System:
    """The running service, with a view into everything around it."""

    config: Config
    http: httpx.Client
    fake_services: FakeServices
    logs: io.StringIO
    dsn: str
    s3: S3Client
    sqs: SQSClient
    qdrant: QdrantClient
    qdrant_container: DockerContainer

    def put(self, key: str, content: str | bytes, *, expect: str = "ready") -> None:
        """Upload a file and wait until the worker is done with this content."""
        body = content.encode() if isinstance(content, str) else content
        etag = self.s3.put_object(Bucket=self.config.aws.bucket, Key=key, Body=body)["ETag"]
        self.eventually(lambda: self.record(key)[:2] == (expect, etag), f"{key} {expect}")

    def remove(self, key: str) -> None:
        self.s3.delete_object(Bucket=self.config.aws.bucket, Key=key)
        self.eventually(lambda: self.record(key)[0] == "deleted", f"{key} deleted")

    def record(self, key: str) -> tuple[str, str, str | None]:
        """Return the file's status, etag and reason."""
        with psycopg.connect(self.dsn) as connection:
            row = connection.execute(
                "SELECT status, etag, status_reason FROM documents WHERE object_key = %s", (key,)
            ).fetchone()
        return (row[0], row[1], row[2]) if row else ("", "", None)

    def ask(self, question: str, *, team: str = "search", model: str | None = None) -> httpx.Response:
        body = {"question": question} | ({"model": model} if model else {})
        return self.http.post("/v1/knowledge/query", json=body, headers={"Authorization": f"Bearer {KEYS[team]}"})

    def ask_as_service(
        self, key_id: str, question: str, *, token: str = SERVICE_TOKEN, model: str | None = None
    ) -> httpx.Response:
        """Ask as another service does, for the team whose key has the ID."""
        body = {"question": question, "model": model}
        path = f"/internal/v1/keys/{key_id}/knowledge/query"
        return self.http.post(path, json=body, headers={"Authorization": token and f"Bearer {token}"})

    def check_text(self, text: str, *, token: str = SERVICE_TOKEN) -> httpx.Response:
        """Ask as another service does whether text is sensitive."""
        headers = {"Authorization": token and f"Bearer {token}"}
        return self.http.post("/internal/v1/text-check", json={"text": text}, headers=headers)

    def admin(self, method: str, path: str, *, token: str = ADMIN_TOKEN) -> httpx.Response:
        return self.http.request(method, f"/admin/v1/knowledge{path}", headers={"Authorization": f"Bearer {token}"})

    def browse(self, method: str, path: str, session: str, *, site: str = "same-origin") -> httpx.Response:
        """Call the admin API as the console does, signed in with session."""
        headers = {"Cookie": f"switchyard_session={session}", "Sec-Fetch-Site": site}
        return self.http.request(method, f"/admin/v1/knowledge{path}", headers=headers)

    def is_ready(self) -> bool:
        try:
            return self.http.get("/ready").is_success
        except httpx.TransportError:
            return False

    def stored(self) -> str:
        """Return everything Qdrant holds, as text."""
        points, _ = self.qdrant.scroll(self.config.qdrant.collection, limit=1000)
        return json.dumps([point.payload for point in points])

    @staticmethod
    def eventually(condition: Callable[[], bool], what: str) -> None:
        """Check condition again and again until it holds; tests wait with this, never for a fixed time."""
        deadline = time.monotonic() + PATIENCE_SECONDS
        while not condition():
            assert time.monotonic() < deadline, f"not within {PATIENCE_SECONDS} s: {what}"
            time.sleep(0.05)  # between two looks


def _containers() -> list[DockerContainer]:
    # The images the switchyard-platform repo's Compose files run.
    postgres = (
        DockerContainer("postgres:19-alpine")
        .with_env("POSTGRES_PASSWORD", "test")
        .with_exposed_ports(5432)
        # Over TCP: the server that first sets up the database listens only on a socket.
        .waiting_for(ExecWaitStrategy(["pg_isready", "-h", "127.0.0.1", "-U", "postgres"]))
    )
    qdrant = (
        DockerContainer("qdrant/qdrant:v1.21.0")
        .with_env("QDRANT__SERVICE__API_KEY", QDRANT_KEY)
        .with_exposed_ports(6333)
        .waiting_for(HttpWaitStrategy(6333, "/readyz"))
    )
    aws = (
        DockerContainer("motoserver/moto:5.2.7")
        .with_exposed_ports(5000)
        .waiting_for(HttpWaitStrategy(5000, "/moto-api/"))
    )
    return [postgres, qdrant, aws]


def _url(container: DockerContainer, port: int) -> str:
    return f"http://{container.get_container_host_ip()}:{container.get_exposed_port(port)}"


def _create_queue(sqs: SQSClient, name: str, attributes: dict[QueueAttributeNameType, str]) -> tuple[str, str]:
    """Create a queue and return its URL and ARN."""
    url = sqs.create_queue(QueueName=name, Attributes=attributes)["QueueUrl"]
    return url, sqs.get_queue_attributes(QueueUrl=url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]


def _connect_bucket_to_queue(s3: S3Client, sqs: SQSClient, bucket: str) -> tuple[str, str]:
    """Return the URLs of the queue and of its failed-message queue."""
    failed_url, failed_arn = _create_queue(sqs, "knowledge-files-failed", {})
    redrive = json.dumps({"deadLetterTargetArn": failed_arn, "maxReceiveCount": "5"})
    queue_url, arn = _create_queue(sqs, "knowledge-files", {"RedrivePolicy": redrive})
    s3.create_bucket(Bucket=bucket)
    s3.put_bucket_notification_configuration(
        Bucket=bucket,
        NotificationConfiguration={
            "QueueConfigurations": [
                {
                    "QueueArn": arn,
                    "Events": ["s3:ObjectCreated:*", "s3:ObjectRemoved:*"],
                    "Filter": {"Key": {"FilterRules": [{"Name": "prefix", "Value": "knowledge/"}]}},
                }
            ]
        },
    )
    return queue_url, failed_url


def _point_at(config: Config, qdrant: str, aws: str, queues: tuple[str, str], fake_services: str) -> Config:
    return config.model_copy(
        update={
            "qdrant": config.qdrant.model_copy(update={"url": qdrant}),
            "aws": config.aws.model_copy(
                update={"endpoint_url": aws, "queue_url": queues[0], "failed_queue_url": queues[1]}
            ),
            "team_manager": config.team_manager.model_copy(update={"url": fake_services}),
            "llm_gateway": config.llm_gateway.model_copy(update={"url": fake_services}),
        }
    )


@pytest.fixture(scope="session")
def surroundings() -> Iterator[System]:
    """Everything the service needs, without the service."""
    containers = _containers()
    try:
        with ThreadPoolExecutor() as pool:
            postgres, qdrant, aws = pool.map(lambda container: container.start(), containers)
        dsn = f"postgresql://postgres:test@{_url(postgres, 5432).removeprefix('http://')}/postgres"
        os.environ |= {
            "DATABASE_URL": dsn,
            "QDRANT_API_KEY": QDRANT_KEY,
            "SWITCHYARD_SERVICE_TOKEN": SERVICE_TOKEN,
            "SWITCHYARD_ADMIN_TOKEN": ADMIN_TOKEN,
            "AWS_ACCESS_KEY_ID": "test",
            "AWS_SECRET_ACCESS_KEY": "test",
        }
        config = load_config(Path("resources/config/configuration-test.yaml"))
        aws_url = _url(aws, 5000)
        s3 = boto3.client("s3", region_name=config.aws.region, endpoint_url=aws_url)
        sqs = boto3.client("sqs", region_name=config.aws.region, endpoint_url=aws_url)
        queues = _connect_bucket_to_queue(s3, sqs, config.aws.bucket)
        with run_fake_services() as fake_services:
            config = _point_at(config, _url(qdrant, 6333), aws_url, queues, fake_services.url)
            logs = io.StringIO()
            with redirect_stdout(logs):
                set_up_logs(config.log.level)
            client = QdrantClient(url=config.qdrant.url, api_key=QDRANT_KEY)
            http = httpx.Client(base_url=f"http://127.0.0.1:{config.server.port}", timeout=PATIENCE_SECONDS)
            yield System(config, http, fake_services, logs, dsn, s3, sqs, client, qdrant)
    finally:
        for container in containers:
            container.stop()


@pytest.fixture(scope="session")
def system(surroundings: System) -> Iterator[System]:
    """The service in this process, so that its coverage is measured."""
    system = surroundings
    stop = Event()
    processes = [Thread(target=run, args=(system.config, stop)) for run in (run_api, run_worker)]
    for process in processes:
        process.start()

    def ready() -> bool:
        assert all(process.is_alive() for process in processes), system.logs.getvalue()
        return system.is_ready()

    try:
        system.eventually(ready, "ready")
        yield system
    finally:
        stop.set()
        for process in processes:
            process.join(PATIENCE_SECONDS)
        assert not any(process.is_alive() for process in processes)
