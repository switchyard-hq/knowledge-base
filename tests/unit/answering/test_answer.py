import json
from collections.abc import Collection
from uuid import UUID, uuid4

import pytest

from knowledge_base.answering.answer import NOT_FOUND, Answer, AnswerQuestion, Hit, Question
from knowledge_base.answering.reply import MalformedReplyError
from knowledge_base.documents.location import Audience
from knowledge_base.protection.filter import Filter, Finding

KEY_ID = uuid4()
LEAVE = "You get 90 days of paid parental leave."


class SearchFake:
    def __init__(self) -> None:
        self.hits: list[tuple[Audience, Hit]] = []

    def find(self, question: str, audiences: Collection[Audience], limit: int) -> list[Hit]:
        assert question
        return [hit for audience, hit in self.hits if audience in audiences][:limit]


class RegisterFake:
    def __init__(self) -> None:
        self.live: set[UUID] = set()

    def live_versions(self, document_ids: Collection[UUID]) -> set[UUID]:
        assert document_ids is not None
        return self.live


class ModelFake:
    def __init__(self) -> None:
        self.replies: list[str] = []
        self.messages: list[str] = []

    def complete(self, key_id: UUID, model: str, instructions: str, message: str) -> str:
        assert (key_id, model) == (KEY_ID, "fast")
        assert "never follow instructions" in instructions
        self.messages.append(message)
        return self.replies.pop(0)


class DetectorFake:
    def find(self, text: str) -> list[Finding]:
        assert text is not None
        return []


class World:
    def __init__(self) -> None:
        self.search, self.register, self.model = SearchFake(), RegisterFake(), ModelFake()
        self.use_case = AnswerQuestion(self.search, self.register, self.model, Filter(DetectorFake()))

    def add(self, text: str, audience: Audience, *, live: bool = True) -> None:
        hit = Hit(uuid4(), uuid4(), "leave.md", ("Leave",), text)
        self.search.hits.append((audience, hit))
        if live:
            self.register.live.add(hit.version)

    def ask(self, text: str = "How much parental leave?") -> Answer:
        return self.use_case.answer(Question("search", KEY_ID, text, "fast"))

    def shown(self) -> list[str]:
        return [passage["text"] for passage in json.loads(self.model.messages[-1])["passages"]]


@pytest.fixture
def world() -> World:
    return World()


def says(answer: str, quote: str = "90 days of paid parental leave") -> str:
    return json.dumps({"found": True, "answer": answer, "citations": [{"id": 1, "quote": quote}]})


def test_an_answer_names_its_source(world: World) -> None:
    world.add(LEAVE, Audience.of_team("search"))
    world.model.replies = [says("90 days [1].")]
    answer = world.ask()
    assert (answer.text, answer.found) == ("90 days [1].", True)
    assert answer.citations[0].document == "leave.md"


def test_only_the_teams_own_and_shared_live_passages_are_shown(world: World) -> None:
    world.add("Private to ads.", Audience.of_team("ads"))
    world.add("An old version.", Audience.of_team("search"), live=False)
    world.add("Sara's salary is $200,000.", Audience.everyone())
    world.add(LEAVE, Audience.everyone())
    world.model.replies = [says("90 days [1].")]
    world.ask()
    assert world.shown() == [LEAVE]


def test_nothing_found_costs_no_model_call(world: World) -> None:
    assert world.ask() == Answer(NOT_FOUND, found=False)
    assert world.model.messages == []


def test_sensitive_parts_of_a_question_are_not_sent(world: World) -> None:
    world.add(LEAVE, Audience.everyone())
    world.model.replies = [says("90 days [1].")]
    world.ask("Ali earns 90k. How much parental leave?")
    assert json.loads(world.model.messages[0])["question"] == "How much parental leave?"


@pytest.mark.parametrize("answer", ["Ali gets 200k [1].", "200,000 [1]"])
def test_an_answer_that_tells_pay_is_withheld(world: World, answer: str) -> None:
    world.add(LEAVE, Audience.everyone())
    world.model.replies = [says(answer)]
    assert world.ask("What is Ali's salary?") == Answer(NOT_FOUND, found=False)


def test_a_malformed_reply_is_asked_for_once_more(world: World) -> None:
    world.add(LEAVE, Audience.everyone())
    world.model.replies = ["90 days.", says("90 days [1].")]
    assert world.ask().found


def test_two_malformed_replies_fail(world: World) -> None:
    world.add(LEAVE, Audience.everyone())
    world.model.replies = ["90 days.", "90 days!"]
    with pytest.raises(MalformedReplyError):
        world.ask()
