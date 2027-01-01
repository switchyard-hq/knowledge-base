"""Answers a team's question from the passages that team may read."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from knowledge_base.answering.model_reply import (
    INSTRUCTIONS,
    Citation,
    MalformedReplyError,
    Reply,
    Source,
    compose_message,
    read_reply,
)
from knowledge_base.documents.location import Audience
from knowledge_base.documents.passages import Section
from knowledge_base.protection.sensitive_data_filter import SensitiveDataFilter

NOT_FOUND = "I can't find this in the documents."

# How many passages search returns, and how many of those the model reads.
_PASSAGES_SEARCHED = 30
_PASSAGES_SHOWN_TO_MODEL = 6
_MODEL_ATTEMPTS = 2


@dataclass(frozen=True, slots=True)
class SearchHit:
    """A passage search found, and the version of the file it belongs to."""

    document_id: UUID
    version: UUID
    document: str
    section: Section
    text: str


class Search(Protocol):
    """Finds passages by meaning and by code."""

    def find(self, question: str, audiences: Collection[Audience], limit: int) -> list[SearchHit]:
        """Return the passages open to any of these audiences that fit the question, best first."""
        ...


class LiveVersions(Protocol):
    """Knows which version of each file may be shown."""

    def live_versions(self, document_ids: Collection[UUID]) -> set[UUID]:
        """Return the live versions of these documents."""
        ...


class Model(Protocol):
    """A language model, paid for by the team whose key has the ID."""

    def complete(self, key_id: UUID, model: str, instructions: str, message: str) -> str:
        """Return the model's reply."""
        ...


@dataclass(frozen=True, slots=True)
class Question:
    """What a team asks; the team comes from the key, never from the request."""

    team: str
    key_id: UUID
    text: str
    model: str


@dataclass(frozen=True, slots=True)
class Answer:
    """What the team is told."""

    text: str
    found: bool
    citations: tuple[Citation, ...] = ()


_NOT_FOUND_ANSWER = Answer(NOT_FOUND, found=False)


class AnswerQuestion:
    """The API's use case."""

    def __init__(
        self, search: Search, register: LiveVersions, model: Model, sensitive_data_filter: SensitiveDataFilter
    ) -> None:
        self._search = search
        self._register = register
        self._model = model
        self._filter = sensitive_data_filter

    def answer(self, question: Question) -> Answer:
        """Return a sourced answer, or say that none was found."""
        text = self._filter.clean_text(question.text).strip()
        sources = self._find_sources(question.team, text) if text else []
        if not sources:
            return _NOT_FOUND_ANSWER  # without a model call, so it costs the team nothing
        reply = self._ask_model(question, text, sources)
        if reply is None or self._reveals_sensitive_data(text, reply):
            return _NOT_FOUND_ANSWER
        return Answer(reply.answer, found=True, citations=reply.citations)

    def _find_sources(self, team: str, text: str) -> list[Source]:
        hits = self._search.find(text, Audience.readable_by(team), _PASSAGES_SEARCHED)
        live = self._register.live_versions({hit.document_id for hit in hits})
        shown = [hit for hit in hits if hit.version in live and not self._filter.is_sensitive(hit.text)][
            :_PASSAGES_SHOWN_TO_MODEL
        ]
        return [Source(hit.document, hit.section, hit.text) for hit in shown]

    def _ask_model(self, question: Question, text: str, sources: Sequence[Source]) -> Reply | None:
        message = compose_message(text, sources)
        for attempt in range(1, _MODEL_ATTEMPTS + 1):
            model_text = self._model.complete(question.key_id, question.model, INSTRUCTIONS, message)
            try:
                return read_reply(model_text, sources)
            except MalformedReplyError:
                if attempt == _MODEL_ATTEMPTS:
                    raise
        raise AssertionError  # unreachable: the last attempt returns or raises

    def _reveals_sensitive_data(self, text: str, reply: Reply) -> bool:
        # With the question: "200,000" only tells pay after "What is Ali's salary?".
        quotes = " ".join(citation.quote for citation in reply.citations)
        return self._filter.is_sensitive(f"{text} {reply.answer}") or self._filter.is_sensitive(quotes)
