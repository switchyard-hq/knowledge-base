"""team-manager and llm-gateway as the knowledge base meets them, over HTTP."""

import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from typing import Any
from uuid import uuid4

SERVICE_TOKEN = "service-token-for-tests-" + "0" * 16
KEYS = {"search": "key-of-search", "ads": "key-of-ads"}
KEY_IDS = {team: str(uuid4()) for team in KEYS}
EXPIRED_KEY_ID = str(uuid4())
EXPIRED_KEY = "key-that-expired"
# The people signed in to the console, by session.
PEOPLE = {
    f"session-of-{role}": {"id": str(uuid4()), "email": f"{role}@switchyard.example", "role": role}
    for role in ("member", "approver", "admin")
}
_CHAT_PATH = re.compile("/internal/v1/keys/(?P<key_id>[^/]+)/chat/completions")
BUDGET_ERROR = {"error": {"message": "budget spent", "type": "invalid_request_error", "code": "budget_exceeded"}}


class FakeServices(ThreadingHTTPServer):
    """Both services on one port; prompts holds everything a model was sent, and for which key ID."""

    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.prompts: list[tuple[str, str]] = []

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_port}"

    def prompts_with(self, text: str) -> list[str]:
        """Return the prompts holding text, so that tests need not clear what others sent."""
        return [prompt for _, prompt in list(self.prompts) if text in prompt]


class _Handler(BaseHTTPRequestHandler):
    server: FakeServices

    def do_GET(self) -> None:
        if self.path != "/internal/v1/key-snapshot" or self.headers["Authorization"] != f"Bearer {SERVICE_TOKEN}":
            return self._answer(401, {})
        credentials = [_credential(KEY_IDS[team], key, team, None) for team, key in KEYS.items()]
        credentials.append(_credential(EXPIRED_KEY_ID, EXPIRED_KEY, "search", "2020-01-01T00:00:00Z"))
        return self._answer(200, {"generated_at": "2026-12-29T00:00:00Z", "credentials": credentials})

    def do_POST(self) -> None:
        raw = self.rfile.read(int(self.headers["Content-Length"])).decode()
        if self.path == "/internal/v1/session-check":
            session = json.loads(raw)["session"]
            if self.headers["Authorization"] != f"Bearer {SERVICE_TOKEN}" or session == "session-of-an-outage":
                return self._answer(500, {})
            return self._answer(200, {"person": PEOPLE.get(session)})
        asked_for = _CHAT_PATH.fullmatch(self.path)
        if not asked_for or self.headers["Authorization"] != f"Bearer {SERVICE_TOKEN}":
            return self._answer(401, {})
        self.server.prompts.append((asked_for["key_id"], raw))
        request = json.loads(raw)
        if request["model"] == "over-budget":
            return self._answer(429, BUDGET_ERROR)
        if request["model"] == "hanging-up":
            self.connection.close()
            return None
        reply = _reply(request["model"], json.loads(request["messages"][-1]["content"])["passages"])
        return self._answer(200, {"choices": [{"message": {"role": "assistant", "content": reply}}]})

    def _answer(self, status: int, body: dict[str, Any]) -> None:
        content = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - the base class's name
        """Stay quiet."""


def _credential(key_id: str, key: str, team: str, expires_at: str | None) -> dict[str, Any]:
    limits = {"rate_limit_rps": 0, "rate_limit_burst": 0, "budget_micros": 0}
    return {
        "key_id": key_id,
        "key_hash": sha256(key.encode()).hexdigest(),
        "expires_at": expires_at,
        "team": {"id": "0194a0b2-5b0d-7c2e-8f3a-0b1c2d3e4f5a", "slug": team, **limits},
    }


def _reply(model: str, passages: list[dict[str, Any]]) -> str:
    """Answer with the first passage, or misbehave as the model's name says."""
    first = passages[0]["text"]
    match model:
        case "babbling":
            return "Sure! Here is what I found."
        case "inventing":
            answer, quote = "You get a year off [1].", "a full year of paid leave"
        case "leaking":
            answer, quote = "Sara Khan earns $200,000 a year [1].", first
        case _:
            answer, quote = f"{first} [1]", first
    return json.dumps({"found": True, "answer": answer, "citations": [{"id": 1, "quote": quote}]})


@contextmanager
def run_fake_services() -> Iterator[FakeServices]:
    """Serve until the block ends."""
    server = FakeServices()
    thread = Thread(target=server.serve_forever)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
