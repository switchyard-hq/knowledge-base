"""Answers a team's question from the passages that team may read."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from knowledge_base.answering.reply import (
    INSTRUCTIONS,
    Citation,
    MalformedReplyError,
    Reply,
    Source,
    compose,
    read_reply,
)
from knowledge_base.documents.location import Audience
from knowledge_base.documents.text import Section
from knowledge_base.protection.filter import Filter

NOT_FOUND = "I can't find this in the documents."

# How many passages search returns, and how many of those the model reads.
_CANDIDATES = 30
_SHOWN = 6
_ATTEMPTS = 2


@dataclass(frozen=True, slots=True)
class Hit:
    """A passage search found, and the version of the file it belongs to."""

    document_id: UUID
    version: UUID
    document: str
    section: Section
    text: str


class Search(Protocol):
    """Finds passages by meaning and by code."""

    def find(self, question: str, audiences: Collection[Audience], limit: int) -> list[Hit]:
        """Return the passages open to any of these audiences that fit the question, best first."""
        ...


class LiveVersions(Protocol):
    """Knows which version of each file may be shown."""

    def live_versions(self, document_ids: Collection[UUID]) -> set[UUID]:
        """Return the live versions of these documents."""
        ...


class Model(Protocol):
    """A language model, paid for by the team whose key is given."""

    def complete(self, team_key: str, model: str, instructions: str, message: str) -> str:
        """Return the model's reply."""
        ...


@dataclass(frozen=True, slots=True)
class Question:
    """What a team asks; the team comes from the key, never from the request."""

    team: str
    team_key: str
    text: str
    model: str


@dataclass(frozen=True, slots=True)
class Answer:
    """What the team is told."""

    text: str
    found: bool
    citations: tuple[Citation, ...] = ()


_NOTHING = Answer(NOT_FOUND, found=False)


class AnswerQuestion:
    """The API's use case."""

    def __init__(self, search: Search, register: LiveVersions, model: Model, sensitive: Filter) -> None:
        self._search = search
        self._register = register
        self._model = model
        self._filter = sensitive

    def answer(self, question: Question) -> Answer:
        """Return a sourced answer, or say that none was found."""
        text = self._filter.clean_text(question.text).strip()
        sources = self._find_sources(question.team, text) if text else []
        if not sources:
            return _NOTHING  # without a model call, so it costs the team nothing
        reply = self._ask(question, text, sources)
        if reply is None or self._gives_away(text, reply):
            return _NOTHING
        return Answer(reply.answer, found=True, citations=reply.citations)

    def _find_sources(self, team: str, text: str) -> list[Source]:
        hits = self._search.find(text, Audience.readable_by(team), _CANDIDATES)
        live = self._register.live_versions({hit.document_id for hit in hits})
        shown = [hit for hit in hits if hit.version in live and not self._filter.is_sensitive(hit.text)][:_SHOWN]
        return [Source(hit.document, hit.section, hit.text) for hit in shown]

    def _ask(self, question: Question, text: str, sources: Sequence[Source]) -> Reply | None:
        message = compose(text, sources)
        for attempt in range(1, _ATTEMPTS + 1):
            raw = self._model.complete(question.team_key, question.model, INSTRUCTIONS, message)
            try:
                return read_reply(raw, sources)
            except MalformedReplyError:
                if attempt == _ATTEMPTS:
                    raise
        raise AssertionError  # unreachable: the last attempt returns or raises

    def _gives_away(self, text: str, reply: Reply) -> bool:
        # With the question: "200,000" only tells pay after "What is Ali's salary?".
        quotes = " ".join(citation.quote for citation in reply.citations)
        return self._filter.is_sensitive(f"{text} {reply.answer}") or self._filter.is_sensitive(quotes)
