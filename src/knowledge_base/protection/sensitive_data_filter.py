"""Removes sensitive data from files, questions and answers, or refuses the file."""

import re
import unicodedata
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Protocol

from knowledge_base.documents.passages import Block, Section
from knowledge_base.protection.pay_detection import has_pay_column, mentions_amount, mentions_pay, tells_pay

# A file is refused when more than this share of its paragraphs is sensitive...
_MOST_SENSITIVE_SHARE = 0.2
# ...and at least this many are, so one contact line cannot refuse a short file.
_FEWEST_SENSITIVE_BLOCKS = 3

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
_NAME_SEPARATORS = re.compile(r"[-_.]+")


class Kind(StrEnum):
    """A kind of sensitive data, as admins read it."""

    PAY = "pay"
    BANK_ACCOUNT = "bank account"
    CARD = "card number"
    NATIONAL_ID = "national ID"
    PASSPORT = "passport number"
    PHONE = "phone number"
    EMAIL = "personal email"
    ADDRESS = "home address"
    BIRTH_DATE = "date of birth"
    HEALTH = "health details"
    CREDENTIAL = "password or key"


# Masking the words found would still leave these readable from what is around them.
_KINDS_THAT_DROP_THE_PARAGRAPH = frozenset({Kind.PAY, Kind.HEALTH})


@dataclass(frozen=True, slots=True)
class Finding:
    """Sensitive data at text[start:end]. It never holds the value itself."""

    kind: Kind
    start: int
    end: int


class Detector(Protocol):
    """Finds personal data other than pay."""

    def find(self, text: str) -> list[Finding]:
        """Return everything sensitive in text."""
        ...


class RefusedFileError(Exception):
    """The file is too sensitive to keep any of; kinds says why, without values."""

    def __init__(self, kinds: Sequence[Kind]) -> None:
        self.kinds = tuple(kinds)
        super().__init__(f"file holds {', '.join(self.kinds)}")


@dataclass(frozen=True, slots=True)
class CleanedBlocks:
    """What may be kept of a file, and how much of each kind was removed."""

    blocks: list[Block]
    removed: Counter[Kind]


def normalise(text: str) -> str:
    """Return text with look-alike characters replaced and invisible ones dropped, so neither hides anything."""
    return "".join(
        char for char in unicodedata.normalize("NFKC", text) if char in "\n\t" or unicodedata.category(char) != "Cf"
    )


class SensitiveDataFilter:
    """The one place that decides what is sensitive. If its detector fails, so does the check."""

    def __init__(self, detector: Detector) -> None:
        self._detector = detector

    def check_name(self, name: str) -> None:
        """Raise RefusedFileError if a file's name, which answers cite, gives something away."""
        if kinds := self.kinds_in(name) or self.kinds_in(_NAME_SEPARATORS.sub(" ", name)):
            raise RefusedFileError(kinds)

    def clean_blocks(self, blocks: Sequence[Block]) -> CleanedBlocks:
        """Drop or mask a file's sensitive paragraphs, or raise RefusedFileError when there are too many."""
        plain = [Block(tuple(normalise(title) for title in block.section), normalise(block.text)) for block in blocks]
        if any(has_pay_column(block.text) for block in plain):
            raise RefusedFileError([Kind.PAY])
        kept: list[Block] = []
        removed: Counter[Kind] = Counter()
        sensitive = 0
        for index, block in enumerate(plain):
            around = [*block.section, *(neighbour.text for neighbour in plain[max(0, index - 1) : index + 2])]
            findings = self._detector.find(block.text)
            kinds = [finding.kind for finding in findings]
            if tells_pay(block.text) or (mentions_amount(block.text) and any(map(mentions_pay, around))):
                kinds.append(Kind.PAY)
            section = self._clean_section(block.section)
            if _KINDS_THAT_DROP_THE_PARAGRAPH.isdisjoint(kinds):
                kept.append(replace(block, section=section, text=_mask(block.text, findings)))
            removed.update(kinds)
            sensitive += bool(kinds)
        if sensitive >= _FEWEST_SENSITIVE_BLOCKS and sensitive > _MOST_SENSITIVE_SHARE * len(plain):
            raise RefusedFileError(sorted(removed, key=list(Kind).index))
        return CleanedBlocks(kept, removed)

    def clean_text(self, text: str) -> str:
        """Return a question without its sensitive sentences and values; empty if nothing is left."""
        sentences = [
            sentence
            for sentence in _SENTENCE_END.split(normalise(text))
            if _KINDS_THAT_DROP_THE_PARAGRAPH.isdisjoint(self.kinds_in(sentence))
        ]
        joined = " ".join(sentences)
        return _mask(joined, self._detector.find(joined))

    def is_sensitive(self, text: str) -> bool:
        """Report whether text holds anything that may not be sent or shown."""
        return bool(self.kinds_in(text))

    def kinds_in(self, text: str) -> list[Kind]:
        """Return the kinds of sensitive data text holds, judged as a whole."""
        plain = normalise(text)
        kinds = {finding.kind for finding in self._detector.find(plain)}
        if tells_pay(plain):
            kinds.add(Kind.PAY)
        return sorted(kinds, key=list(Kind).index)

    def _clean_section(self, section: Section) -> Section:
        return tuple("[removed]" if self.kinds_in(title) else title for title in section)


def _mask(text: str, findings: Sequence[Finding]) -> str:
    """Replace each finding with what kind of data stood there."""
    parts: list[str] = []
    end = 0
    for finding in sorted(findings, key=lambda finding: (finding.start, -finding.end)):
        if finding.start >= end:
            parts += [text[end : finding.start], f"[{finding.kind} removed]"]
        end = max(end, finding.end)
    return "".join([*parts, text[end:]])
