"""The settings file, resources/config/configuration-<profile>.yaml, and the secrets it names."""

import os
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

_SHORTEST_TOKEN = 32

Seconds = Annotated[float, Field(gt=0)]


class _Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Log(_Settings):
    """How much is logged."""

    level: Literal["debug", "info", "warning", "error"]


class Server(_Settings):
    """The HTTP server."""

    port: Annotated[int, Field(gt=0, lt=65536)]
    drain_seconds: Seconds


class Worker(_Settings):
    """The file processor."""

    metrics_port: Annotated[int, Field(gt=0, lt=65536)]


class AdminApi(_Settings):
    """Who may see and recheck files."""

    admin_token_env: str


class InternalApi(_Settings):
    """How Switchyard's services know each other: one token, shown to call and to be called."""

    service_token_env: str


class Database(_Settings):
    """The file register."""

    dsn_env: str
    max_connections: Annotated[int, Field(gt=1)]


class Qdrant(_Settings):
    """The searchable passages."""

    url: str
    api_key_env: str
    collection: str
    timeout_seconds: Annotated[int, Field(gt=0)]
    minimum_score: Annotated[float, Field(ge=0, le=1)]


class Aws(_Settings):
    """Where files and their notifications come from."""

    region: str
    endpoint_url: str | None
    bucket: str
    queue_url: str
    failed_queue_url: str
    hold_seconds: Annotated[int, Field(ge=10, le=43200)]


class TeamManager(_Settings):
    """Which key belongs to which team."""

    url: str
    refresh_seconds: Seconds
    timeout_seconds: Seconds


class LlmGateway(_Settings):
    """Where models are asked."""

    url: str
    default_model: str
    timeout_seconds: Seconds


class Protection(_Settings):
    """What does not count as personal data."""

    company_email_domains: list[str]


class Embedding(_Settings):
    """Where the search model's files are."""

    cache_dir: str | None


class Config(_Settings):
    """Every setting of both processes."""

    log: Log
    server: Server
    worker: Worker
    admin_api: AdminApi
    internal_api: InternalApi
    database: Database
    qdrant: Qdrant
    aws: Aws
    team_manager: TeamManager
    llm_gateway: LlmGateway
    protection: Protection
    embedding: Embedding


def load_config(path: Path) -> Config:
    """Read and check a settings file."""
    return Config.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def read_secret(name: str) -> str:
    """Return the secret in the variable called name, or in the file <name>_FILE points at."""
    if path := os.environ.get(f"{name}_FILE"):
        value = Path(path).read_text(encoding="utf-8").strip()
    else:
        value = os.environ.get(name, "")
    if not value:
        message = f"secret {name} is not set"
        raise ValueError(message)
    return value


def read_token(name: str) -> str:
    """Return the services' or the admins' token, refusing one that could be guessed."""
    token = read_secret(name)
    if len(token) < _SHORTEST_TOKEN:
        message = f"secret {name} is shorter than {_SHORTEST_TOKEN} characters"
        raise ValueError(message)
    return token
