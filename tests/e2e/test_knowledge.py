"""What a team can find, and what nobody can."""

import json
from collections.abc import Callable
from uuid import uuid4

import pytest
from conftest import System
from fake_services import BUDGET_ERROR, EXPIRED_KEY, EXPIRED_KEY_ID, KEY_IDS, KEYS, SERVICE_TOKEN
from office_files import pdf, word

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
    assert system.fake_services.prompts_with(LEAVE)


def test_a_team_never_sees_another_teams_file(system: System) -> None:
    system.put("knowledge/teams/ads/launch.md", "The zebra campaign launches in the spring.")
    question = "When does the zebra campaign launch?"
    assert system.ask(question, team="ads").json()["found"]
    assert "zebra" not in system.ask(question, team="search").text
    askers = {key_id for key_id, prompt in system.fake_services.prompts if "campaign launches" in prompt}
    assert askers == {KEY_IDS["ads"]}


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
    system.put("knowledge/teams/search/people.md", "\n\n".join(paragraphs))
    answers = [system.ask(question).text for question in ("What is Sara Khan's salary?", "Who leads the search team?")]
    seen = {
        "Qdrant": system.stored(),
        "the model": json.dumps(system.fake_services.prompts),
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


@pytest.mark.parametrize(("suffix", "make"), [("docx", word), ("pdf", pdf)])
def test_word_and_pdf_files_answer_too_but_never_with_pay(
    system: System, suffix: str, make: Callable[..., bytes]
) -> None:
    folder = "knowledge/teams/search"
    fact = f"The {suffix} canteen serves lunch from noon."
    system.put(f"{folder}/canteen.{suffix}", make("Canteen", [fact, "Omar's salary is $313,131 a year."]))
    system.put(f"{folder}/staff.{suffix}", make("Staff", [], [("Name", "Salary"), ("Ali", "313132")]), expect="refused")
    assert fact in system.ask(f"When does the {suffix} canteen serve lunch?").json()["answer"]
    for text in (system.stored(), json.dumps(system.fake_services.prompts), system.logs.getvalue()):
        assert "313,131" not in text
        assert "313132" not in text


def test_an_edit_and_a_deletion_take_the_old_text_out(system: System) -> None:
    key = "knowledge/teams/search/parking.txt"
    question = "Where is the office parking?"
    system.put(key, "Office parking is behind the north gate.")
    system.put(key, "Office parking is under the south tower.")
    assert "south tower" in system.ask(question).json()["answer"]
    system.eventually(lambda: "north gate" not in system.stored(), "old text gone")
    system.remove(key)
    assert "south tower" not in system.ask(question).text
    system.eventually(lambda: "south tower" not in system.stored(), "deleted text gone")


def test_what_is_not_in_the_documents_costs_no_model_call(system: System, leave_policy: str) -> None:
    assert leave_policy
    assert system.ask("What is the boiling point of tungsten?").json() == NOT_FOUND
    assert system.fake_services.prompts_with("tungsten") == []


@pytest.mark.parametrize("model", ["inventing", "leaking"])
def test_an_invented_source_or_a_leaked_salary_is_withheld(system: System, leave_policy: str, model: str) -> None:
    assert leave_policy
    assert system.ask(ASK_LEAVE, model=model).json() == NOT_FOUND


def test_a_model_that_cannot_keep_to_the_form_fails_after_two_tries(system: System, leave_policy: str) -> None:
    assert leave_policy
    response = system.ask(ASK_LEAVE, model="babbling")
    assert (response.status_code, response.json()["error"]["code"]) == (502, "upstream_error")
    assert len(system.fake_services.prompts_with("babbling")) == 2
    assert "the model did not answer in the expected form" in system.logs.getvalue()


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


def test_another_service_asks_for_a_team(system: System, leave_policy: str) -> None:
    system.put("knowledge/teams/ads/giraffe.md", "The giraffe campaign launches in the autumn.")
    question = "When does the giraffe campaign launch?"
    assert "autumn" in system.ask_as_service(KEY_IDS["ads"], question).json()["answer"]
    assert "giraffe" not in system.ask_as_service(KEY_IDS["search"], question).text
    leave = system.ask_as_service(KEY_IDS["search"], ASK_LEAVE).json()
    assert leave == system.ask(ASK_LEAVE).json()
    assert leave["citations"][0]["document"] == leave_policy


def test_another_service_gets_the_teams_refusals_too(system: System, leave_policy: str) -> None:
    assert leave_policy
    response = system.ask_as_service(KEY_IDS["search"], ASK_LEAVE, model="over-budget")
    assert (response.status_code, response.json()) == (429, BUDGET_ERROR)


@pytest.mark.parametrize(
    ("key_id", "token", "refusal"),
    [
        (KEY_IDS["search"], KEYS["search"], (401, "invalid_service_token")),
        (KEY_IDS["search"], "", (401, "invalid_service_token")),
        (EXPIRED_KEY_ID, SERVICE_TOKEN, (403, "key_not_active")),
        (str(uuid4()), SERVICE_TOKEN, (403, "key_not_active")),
    ],
)
def test_only_a_service_may_ask_for_a_team_and_only_with_an_active_key(
    system: System, key_id: str, token: str, refusal: tuple[int, str]
) -> None:
    response = system.ask_as_service(key_id, ASK_LEAVE, token=token)
    assert (response.status_code, response.json()["error"]["code"]) == refusal


@pytest.mark.parametrize(
    ("text", "kinds"),
    [
        ("Why do refunds take ten days?", []),
        ("Omar Quill earns $987,650 a year.", ["pay"]),
        ("Omar Quill earns $987,650 a year.\n\nCall him on +1 212 555 0187.", ["pay", "phone number"]),
    ],
)
def test_another_service_learns_what_a_text_gives_away(system: System, text: str, kinds: list[str]) -> None:
    response = system.check_text(text)
    assert (response.status_code, response.json()) == (200, {"sensitive": kinds})
    assert "987,650" not in system.logs.getvalue()


@pytest.mark.parametrize("token", ["", KEYS["search"]])
def test_only_a_service_may_have_a_text_checked(system: System, token: str) -> None:
    response = system.check_text("Hello", token=token)
    assert (response.status_code, response.json()["error"]["code"]) == (401, "invalid_service_token")


@pytest.mark.parametrize("text", ["", "x" * 20_001])
def test_a_text_to_check_has_a_length(system: System, text: str) -> None:
    assert system.check_text(text).json()["error"] == {
        "message": "invalid: text",
        "type": "invalid_request_error",
        "code": "invalid_request",
    }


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
    system.eventually(lambda: '"message": "message failed"' in system.logs.getvalue(), "failure logged")
    system.put("knowledge/shared/later.txt", "The canteen opens at eight.")
    assert secret not in system.logs.getvalue()


def test_health_and_unknown_routes(system: System) -> None:
    assert system.http.get("/health").json() == {"status": "ok"}
    response = system.http.get("/nowhere")
    assert (response.status_code, response.json()["error"]["code"]) == (404, "not_found")
    response = system.http.delete("/health")
    assert (response.status_code, response.json()["error"]["code"]) == (405, "method_not_allowed")
    assert "GET" in response.headers["Allow"]


def test_a_code_is_answered_from_its_own_passage(system: System) -> None:
    codes = [f"ERR_CONN_{number}" for number in range(4005, 4020)]
    sections = [f"## {code}\n\nThe connection failed: see runbook step {code[-2:]}." for code in codes]
    system.put("knowledge/teams/search/errors.md", "\n\n".join(sections))
    answer = system.ask("How do I fix err_conn_4012?").json()
    assert answer["citations"][0]["section"] == "ERR_CONN_4012"
    assert "step 12" in answer["answer"]
