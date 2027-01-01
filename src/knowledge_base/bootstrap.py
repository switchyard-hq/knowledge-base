"""Builds everything from the settings and runs one of the two processes, or the one-off check of all files."""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from threading import Event, Thread

import boto3
import httpx
import uvicorn
from botocore.config import Config as BotoConfig
from prometheus_client import start_http_server
from psycopg_pool import ConnectionPool
from qdrant_client import QdrantClient

from knowledge_base.answering.answer_question import AnswerQuestion
from knowledge_base.config import Config, read_secret, read_token
from knowledge_base.infra.console_sessions import ConsoleSessions
from knowledge_base.infra.embedding import Embedder
from knowledge_base.infra.file_text import FileText
from knowledge_base.infra.gateway_model import GatewayModel
from knowledge_base.infra.key_directory import KeyDirectory
from knowledge_base.infra.metrics import (
    CountedAnswerer,
    FileMetrics,
    HttpMetrics,
    QueueMetrics,
    TimedModel,
    TimedReconcile,
    TimedSearch,
    add_key_age,
    new_registry,
)
from knowledge_base.infra.personal_data_detector import PersonalDataDetector
from knowledge_base.infra.postgres_register import PostgresRegister, migrate
from knowledge_base.infra.qdrant_index import QdrantIndex
from knowledge_base.infra.rest_admin_api import add_admin_routes
from knowledge_base.infra.rest_api import add_metrics, create_app
from knowledge_base.infra.rest_internal_api import add_internal_routes, add_text_check
from knowledge_base.infra.s3_bucket import S3Bucket
from knowledge_base.infra.sqs_worker import SqsQueue, SqsWorker
from knowledge_base.ingestion.ingest_files import IngestFiles
from knowledge_base.ingestion.manage_files import ManageFiles, check_all
from knowledge_base.protection.sensitive_data_filter import SensitiveDataFilter

_LOG = logging.getLogger(__name__)
# A queue that does not answer must not hold up a Prometheus scrape.
_SHORT_TIMEOUTS = BotoConfig(connect_timeout=2, read_timeout=2, retries={"total_max_attempts": 1})


@contextmanager
def _storage(config: Config, embedder: Embedder) -> Iterator[tuple[PostgresRegister, QdrantIndex]]:
    """Open the register and the index, ready to use."""
    qdrant = QdrantClient(
        url=config.qdrant.url,
        api_key=read_secret(config.qdrant.api_key_env),
        timeout=config.qdrant.timeout_seconds,
    )
    index = QdrantIndex(qdrant, config.qdrant.collection, embedder, config.qdrant.minimum_score)
    index.prepare()
    with _register(config) as register:
        try:
            yield register, index
        finally:
            qdrant.close()


@contextmanager
def _register(config: Config) -> Iterator[PostgresRegister]:
    dsn = read_secret(config.database.dsn_env)
    migrate(dsn)
    with ConnectionPool(dsn, min_size=1, max_size=config.database.max_connections, open=True) as pool:
        yield PostgresRegister(pool)


def run_api(config: Config, stop: Event) -> None:
    """Answer questions until stop is set, then finish those in hand."""
    embedder = Embedder(config.embedding.cache_dir)
    sensitive_data_filter = SensitiveDataFilter(PersonalDataDetector(config.protection.company_email_domains))
    service_token = read_token(config.internal_api.service_token_env)
    service_headers = {"Authorization": f"Bearer {service_token}"}
    team_manager = httpx.Client(
        base_url=config.team_manager.url, headers=service_headers, timeout=config.team_manager.timeout_seconds
    )
    gateway = httpx.Client(
        base_url=config.llm_gateway.url, headers=service_headers, timeout=config.llm_gateway.timeout_seconds
    )
    with team_manager, gateway, _storage(config, embedder) as (register, index):
        keys = KeyDirectory(team_manager, config.team_manager.refresh_seconds)
        refresher = Thread(target=keys.run, args=(stop,))
        refresher.start()
        registry = new_registry()
        search, model = TimedSearch(index, registry), TimedModel(GatewayModel(gateway), registry)
        answerer = CountedAnswerer(AnswerQuestion(search, register, model, sensitive_data_filter), registry)
        sqs = boto3.client("sqs", region_name=config.aws.region, endpoint_url=config.aws.endpoint_url)
        files = ManageFiles(register, SqsQueue(sqs, config.aws.queue_url))
        app = create_app(answerer, keys, config.llm_gateway.default_model, [register.ping, index.ping])
        add_admin_routes(app, files, read_token(config.admin_api.admin_token_env), ConsoleSessions(team_manager))
        add_internal_routes(app, answerer, keys, config.llm_gateway.default_model, service_token)
        add_text_check(app, sensitive_data_filter.kinds_in, service_token)
        add_metrics(app, HttpMetrics(registry), registry)
        add_key_age(keys.age_seconds, registry)
        registry.register(FileMetrics(register.count_files))
        metrics_sqs = boto3.client(
            "sqs", region_name=config.aws.region, endpoint_url=config.aws.endpoint_url, config=_SHORT_TIMEOUTS
        )
        registry.register(QueueMetrics(metrics_sqs, config.aws.queue_url, config.aws.failed_queue_url))
        _serve(
            uvicorn.Config(
                app,
                host="0.0.0.0",  # noqa: S104 - reachable from the other containers
                port=config.server.port,
                log_config=None,
                access_log=False,
                timeout_graceful_shutdown=round(config.server.drain_seconds),
            ),
            stop,
        )
        refresher.join()


def _serve(settings: uvicorn.Config, stop: Event) -> None:
    server = uvicorn.Server(settings)
    serving = Thread(target=server.run)
    serving.start()
    _LOG.info("api started")
    while serving.is_alive() and not stop.wait(0.2):
        pass
    server.should_exit = True
    serving.join()
    stop.set()  # also when the server ended by itself
    _LOG.info("api stopped")


def run_worker(config: Config, stop: Event) -> None:
    """Process notifications until stop is set, finishing the one in hand."""
    embedder = Embedder(config.embedding.cache_dir)
    sensitive_data_filter = SensitiveDataFilter(PersonalDataDetector(config.protection.company_email_domains))
    session = boto3.Session(region_name=config.aws.region)
    bucket = S3Bucket(session.client("s3", endpoint_url=config.aws.endpoint_url), config.aws.bucket)
    with _storage(config, embedder) as (register, index):
        ingest_files = IngestFiles(bucket, FileText(), register, index, sensitive_data_filter, embedder.count_tokens)
        queue = session.client("sqs", endpoint_url=config.aws.endpoint_url)
        registry = new_registry()
        reconcile = TimedReconcile(ingest_files.reconcile, registry)
        metrics, metrics_thread = start_http_server(config.worker.metrics_port, registry=registry)
        _LOG.info("worker started")
        try:
            SqsWorker(queue, config.aws.queue_url, config.aws.hold_seconds, reconcile).run(stop)
        finally:
            metrics.shutdown()
            metrics.server_close()
            metrics_thread.join()
        _LOG.info("worker stopped")


def run_check_all(config: Config) -> None:
    """Have the workers process every file from the start, and return once they are told."""
    session = boto3.Session(region_name=config.aws.region)
    bucket = S3Bucket(session.client("s3", endpoint_url=config.aws.endpoint_url), config.aws.bucket)
    queue = SqsQueue(session.client("sqs", endpoint_url=config.aws.endpoint_url), config.aws.queue_url)
    with _register(config) as register:
        _LOG.info("all files to be checked again", extra={"files": check_all(bucket, register, queue)})
