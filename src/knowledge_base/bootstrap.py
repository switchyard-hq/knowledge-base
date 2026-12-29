"""Builds everything from the settings and runs one of the two processes."""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from threading import Event, Thread

import boto3
import httpx
import uvicorn
from psycopg_pool import ConnectionPool
from qdrant_client import QdrantClient

from knowledge_base.answering.answer import AnswerQuestion
from knowledge_base.config import Config, read_secret, read_token
from knowledge_base.infra.embedding import Embedder
from knowledge_base.infra.file_text import FileText
from knowledge_base.infra.gateway_model import GatewayModel
from knowledge_base.infra.key_directory import KeyDirectory
from knowledge_base.infra.personal_data_detector import PersonalDataDetector
from knowledge_base.infra.postgres_register import PostgresRegister, migrate
from knowledge_base.infra.qdrant_index import QdrantIndex
from knowledge_base.infra.rest import create_app
from knowledge_base.infra.rest_admin import add_admin_routes
from knowledge_base.infra.s3_bucket import S3Bucket
from knowledge_base.infra.sqs_worker import SqsQueue, SqsWorker
from knowledge_base.ingestion.files import ManageFiles
from knowledge_base.ingestion.ingest import Ingest
from knowledge_base.protection.filter import Filter

_LOG = logging.getLogger(__name__)


@contextmanager
def _storage(config: Config, embedder: Embedder) -> Iterator[tuple[PostgresRegister, QdrantIndex]]:
    """Open the register and the index, ready to use."""
    dsn = read_secret(config.database.dsn_env)
    migrate(dsn)
    qdrant = QdrantClient(
        url=config.qdrant.url,
        api_key=read_secret(config.qdrant.api_key_env),
        timeout=config.qdrant.timeout_seconds,
    )
    index = QdrantIndex(qdrant, config.qdrant.collection, embedder, config.qdrant.minimum_score)
    index.prepare()
    with ConnectionPool(dsn, min_size=1, max_size=config.database.max_connections, open=True) as pool:
        try:
            yield PostgresRegister(pool), index
        finally:
            qdrant.close()


def run_api(config: Config, stop: Event) -> None:
    """Answer questions until stop is set, then finish those in hand."""
    embedder = Embedder(config.embedding.cache_dir)
    sensitive = Filter(PersonalDataDetector(config.protection.company_email_domains))
    team_manager = httpx.Client(
        base_url=config.team_manager.url,
        headers={"Authorization": f"Bearer {read_token(config.team_manager.service_token_env)}"},
        timeout=config.team_manager.timeout_seconds,
    )
    gateway = httpx.Client(base_url=config.llm_gateway.url, timeout=config.llm_gateway.timeout_seconds)
    with team_manager, gateway, _storage(config, embedder) as (register, index):
        keys = KeyDirectory(team_manager, config.team_manager.refresh_seconds)
        refresher = Thread(target=keys.run, args=(stop,))
        refresher.start()
        answerer = AnswerQuestion(index, register, GatewayModel(gateway), sensitive)
        sqs = boto3.client("sqs", region_name=config.aws.region, endpoint_url=config.aws.endpoint_url)
        files = ManageFiles(register, SqsQueue(sqs, config.aws.queue_url))
        app = create_app(answerer, keys, config.llm_gateway.default_model, [register.ping, index.ping])
        add_admin_routes(app, files, read_token(config.admin_api.admin_token_env))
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
    sensitive = Filter(PersonalDataDetector(config.protection.company_email_domains))
    session = boto3.Session(region_name=config.aws.region)
    bucket = S3Bucket(session.client("s3", endpoint_url=config.aws.endpoint_url), config.aws.bucket)
    with _storage(config, embedder) as (register, index):
        ingest = Ingest(bucket, FileText(), register, index, sensitive, embedder.count_tokens)
        queue = session.client("sqs", endpoint_url=config.aws.endpoint_url)
        _LOG.info("worker started")
        SqsWorker(queue, config.aws.queue_url, config.aws.hold_seconds, ingest.reconcile).run(stop)
        _LOG.info("worker stopped")
