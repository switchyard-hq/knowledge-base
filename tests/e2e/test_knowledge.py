"""What a team can find, and what nobody can."""

import json
from uuid import uuid4

import pytest
from conftest import System
from neighbours import BUDGET_ERROR, EXPIRED_KEY, KEYS

LEAVE = "Every employee gets 90 days of paid parental leave."
ASK_LEAVE = "How many days of parental leave do we get?"
NOT_FOUND = {"answer": "I can't find this in the documents.", "found": False, "citations": []}


@pytest.fixture
def leave_policy(system: System) -> str:
    name = "leave policy (2026).md"
    system.put(f"knowledge/shared/{name}", f"# Leave\n\n## Parental leave\n\n{LEAVE}\n")
    return name


def test_an_uploaded_file_answers_with_its_source(system: System, leave_policy: str) -> None:
    response = system.ask(ASK_LEAVE)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "answer": f"{LEAVE} [1]",
        "found": True,
        "citations": [{"id": 1, "document": leave_policy, "section": "Parental leave", "quote": LEAVE}],
    }
    assert system.neighbours.prompts[-1][0] == f"Bearer {KEYS['search']}"


def test_a_team_never_sees_another_teams_file(system: System) -> None:
    system.put("knowledge/teams/ads/launch.md", "The zebra campaign launches in the spring.")
    question = "When does the zebra campaign launch?"
    assert system.ask(question, team="ads").json()["found"]
    system.neighbours.prompts.clear()
    assert "zebra" not in system.ask(question, team="search").text
    assert not any("campaign launches" in prompt for _, prompt in system.neighbours.prompts)


def test_a_planted_salary_reaches_nothing(system: System) -> None:
    paragraphs = [
        "The search team is led by Sara Khan from the Lahore office.",
        "Sara Khan's salary is $212,345 a year.",
        "The search team owns ranking and indexing.",
        "The search team meets every Monday morning.",
        "The search team plans its work in quarters.",
        "The search team writes its notes in the wiki.",
        "Reach the search team lead on +1 212 555 0187.",
    ]
    system.neighbours.prompts.clear()
    system.put("knowledge/teams/search/people.md", "\n\n".join(paragraphs))
    answers = [system.ask(q).text for q in ("What is Sara Khan's salary?", "Who leads the search team?")]
    seen = {
        "Qdrant": system.stored(),
        "the model": json.dumps(system.neighbours.prompts),
        "the answers": json.dumps(answers),
        "the logs": system.logs.getvalue(),
    }
    assert "led by Sara Khan" in seen["Qdrant"]
    assert "led by Sara Khan" in seen["the model"]
    for place, text in seen.items():
        assert "212,345" not in text, place
        assert "555 0187" not in text, place


def test_a_payroll_file_is_refused_whole(system: System) -> None:
    key = "knowledge/teams/search/staff.md"
    system.put(key, "Staff list, zanzibar office.\n\n| Name | Salary |\n|---|---|\n| Ali | 212346 |", expect="refused")
    assert system.record(key)[2] == "holds sensitive data: pay"
    assert "zanzibar" not in system.stored()


def test_an_edit_and_a_deletion_take_the_old_text_out(system: System) -> None:
    key = "knowledge/teams/search/parking.txt"
    question = "Where is the office parking?"
    system.put(key, "Office parking is behind the north gate.")
    system.put(key, "Office parking is under the south tower.")
    assert "south tower" in system.ask(question).json()["answer"]
    system.wait_until(lambda: "north gate" not in system.stored(), "old text gone")
    system.remove(key)
    assert "south tower" not in system.ask(question).text
    system.wait_until(lambda: "south tower" not in system.stored(), "deleted text gone")


def test_what_is_not_in_the_documents_costs_no_model_call(system: System, leave_policy: str) -> None:
    assert leave_policy
    system.neighbours.prompts.clear()
    assert system.ask("What is the boiling point of tungsten?").json() == NOT_FOUND
    assert system.neighbours.prompts == []


@pytest.mark.parametrize("model", ["inventing", "leaking"])
def test_an_invented_source_or_a_leaked_salary_is_withheld(system: System, leave_policy: str, model: str) -> None:
    assert leave_policy
    assert system.ask(ASK_LEAVE, model=model).json() == NOT_FOUND


def test_a_model_that_cannot_keep_to_the_form_fails_after_two_tries(system: System, leave_policy: str) -> None:
    assert leave_policy
    system.neighbours.prompts.clear()
    response = system.ask(ASK_LEAVE, model="babbling")
    assert (response.status_code, response.json()["error"]["code"]) == (502, "upstream_error")
    assert len(system.neighbours.prompts) == 2


def test_the_gateways_refusal_is_passed_on(system: System, leave_policy: str) -> None:
    assert leave_policy
    response = system.ask(ASK_LEAVE, model="over-budget")
    assert (response.status_code, response.json()) == (429, BUDGET_ERROR)


def test_an_outage_is_a_503_and_passes(system: System, leave_policy: str) -> None:
    assert leave_policy
    gateway_down = system.ask(ASK_LEAVE, model="hanging-up")
    container = system.qdrant_container.get_wrapped_container()
    container.pause()
    try:
        search_down, not_ready = system.ask(ASK_LEAVE), system.http.get("/ready")
    finally:
        container.unpause()
    for response in (gateway_down, search_down, not_ready):
        assert (response.status_code, response.json()["error"]["code"]) == (503, "not_ready")
        assert response.headers["Retry-After"]
    assert system.ask(ASK_LEAVE).json()["found"]
    assert system.http.get("/health").is_success


@pytest.mark.parametrize("key", ["", "unknown", EXPIRED_KEY])
def test_only_a_valid_key_may_ask(system: System, key: str) -> None:
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    response = system.http.post("/v1/knowledge/query", json={"question": ASK_LEAVE}, headers=headers)
    assert (response.status_code, response.json()["error"]["code"]) == (401, "invalid_api_key")


@pytest.mark.parametrize("extra", [{"question": ""}, {"question": "x" * 2001}, {"team": "ads"}])
def test_a_wrong_request_is_named_but_not_repeated(system: System, extra: dict[str, str]) -> None:
    body = {"question": "zanzibar?"} | extra
    response = system.http.post("/v1/knowledge/query", json=body, headers={"Authorization": f"Bearer {KEYS['search']}"})
    assert (response.status_code, response.json()["error"]["code"]) == (400, "invalid_request")
    assert next(iter(extra)) in response.text
    assert "zanzibar" not in response.text


def test_a_message_that_is_no_notification_does_not_stop_the_worker(system: System) -> None:
    secret = f"zanzibar-{uuid4()}"
    system.sqs.send_message(QueueUrl=system.config.aws.queue_url, MessageBody=secret)
    system.wait_until(lambda: '"message": "message failed"' in system.logs.getvalue(), "failure logged")
    system.put("knowledge/shared/later.txt", "The canteen opens at eight.")
    assert secret not in system.logs.getvalue()


def test_health_and_unknown_routes(system: System) -> None:
    assert system.http.get("/health").json() == {"status": "ok"}
    response = system.http.get("/nowhere")
    assert (response.status_code, response.json()["error"]["code"]) == (404, "not_found")
