from uuid import uuid4

import httpx
import pytest

from knowledge_base.infra.gateway_model import GatewayModel
from knowledge_base.unavailable import UnavailableError


def test_a_refused_service_token_is_logged_and_not_the_callers_fault(caplog: pytest.LogCaptureFixture) -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(401))
    with httpx.Client(base_url="http://gateway", transport=transport) as client, pytest.raises(UnavailableError):
        GatewayModel(client).complete(uuid4(), "fast", "Answer.", "Hello?")
    assert caplog.messages == ["the gateway refused the service token"]
