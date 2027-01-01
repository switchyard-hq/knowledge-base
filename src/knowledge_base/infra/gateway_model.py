"""Asks language models through llm-gateway, for the team whose key has the ID given."""

import logging
from uuid import UUID

import httpx

from knowledge_base.errors import UnavailableError

_LOG = logging.getLogger(__name__)


class GatewayRefusedError(Exception):
    """llm-gateway answered with an error the caller should see as it is, such as budget_exceeded."""

    def __init__(self, status: int, body: bytes, retry_after: str | None) -> None:
        self.status = status
        self.body = body
        self.retry_after = retry_after
        super().__init__(f"llm-gateway answered {status}")


class GatewayModel:
    """Implements answering.answer_question.Model; client sends the service token."""

    def __init__(self, client: httpx.Client) -> None:
        self._client = client

    def complete(self, key_id: UUID, model: str, instructions: str, message: str) -> str:
        """Return the model's reply."""
        request = {
            "model": model,
            "messages": [{"role": "system", "content": instructions}, {"role": "user", "content": message}],
        }
        try:
            response = self._client.post(f"/internal/v1/keys/{key_id}/chat/completions", json=request)
        except httpx.TransportError as err:
            raise UnavailableError from err
        if response.status_code == httpx.codes.UNAUTHORIZED:  # not the caller's fault
            _LOG.error("the gateway refused the service token")
            raise UnavailableError
        if response.status_code != httpx.codes.OK:
            raise GatewayRefusedError(response.status_code, response.content, response.headers.get("Retry-After"))
        content = response.json()["choices"][0]["message"]["content"]
        return content if isinstance(content, str) else ""
