"""Asks language models through llm-gateway, as the team whose key is given."""

import httpx

from knowledge_base.unavailable import UnavailableError


class GatewayRefusedError(Exception):
    """llm-gateway answered with an error the caller should see as it is, such as budget_exceeded."""

    def __init__(self, status: int, body: bytes, retry_after: str | None) -> None:
        self.status = status
        self.body = body
        self.retry_after = retry_after
        super().__init__(f"llm-gateway answered {status}")


class GatewayModel:
    """Implements answering.answer.Model."""

    def __init__(self, client: httpx.Client) -> None:
        self._client = client

    def complete(self, team_key: str, model: str, instructions: str, message: str) -> str:
        """Return the model's reply."""
        request = {
            "model": model,
            "messages": [{"role": "system", "content": instructions}, {"role": "user", "content": message}],
        }
        try:
            response = self._client.post(
                "/v1/chat/completions", json=request, headers={"Authorization": f"Bearer {team_key}"}
            )
        except httpx.TransportError as err:
            raise UnavailableError from err
        if response.status_code != httpx.codes.OK:
            raise GatewayRefusedError(response.status_code, response.content, response.headers.get("Retry-After"))
        content = response.json()["choices"][0]["message"]["content"]
        return content if isinstance(content, str) else ""
