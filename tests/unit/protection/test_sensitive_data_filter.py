import re

import pytest

from knowledge_base.documents.passages import Block
from knowledge_base.protection.sensitive_data_filter import Finding, Kind, RefusedFileError, SensitiveDataFilter


class PhoneAndHealthDetector:
    """Finds +<digits> as a phone number and "diagnosed" as health data."""

    def find(self, text: str) -> list[Finding]:
        phones = [Finding(Kind.PHONE, match.start(), match.end()) for match in re.finditer(r"\+\d+", text)]
        health = [Finding(Kind.HEALTH, match.start(), match.end()) for match in re.finditer("diagnosed", text)]
        return phones + health


FILTER = SensitiveDataFilter(PhoneAndHealthDetector())
FILLER = [Block((), f"Rule number {word} applies.") for word in ("one", "two", "three", "four", "five", "six")]


def kept(*blocks: Block) -> list[str]:
    return [block.text for block in FILTER.clean_blocks([*blocks, *FILLER]).blocks[: -len(FILLER)]]


def test_a_paragraph_that_tells_pay_is_dropped_whole() -> None:
    assert kept(Block((), "Sara Khan leads search. Her salary is $200,000."), Block((), "Search is in Lahore.")) == [
        "Search is in Lahore."
    ]


def test_an_amount_under_a_pay_heading_is_dropped() -> None:
    assert kept(Block(("People", "Salaries"), "Ali - 200,000"), Block(("Travel",), "Book early.")) == ["Book early."]


def test_an_amount_beside_a_paragraph_about_pay_is_dropped() -> None:
    assert kept(Block((), "Sara's salary is below."), Block((), "$200,000")) == ["Sara's salary is below."]
    assert kept(Block((), "$200,000"), Block((), "is what Sara gets as her salary.")) == [
        "is what Sara gets as her salary."
    ]


def test_health_details_drop_the_whole_paragraph() -> None:
    assert kept(Block((), "Omar was diagnosed last week and is away.")) == []


def test_other_personal_data_is_masked_and_the_rest_kept() -> None:
    assert kept(Block((), "Call Sara on +12125550187 or +12125550188.")) == [
        "Call Sara on [phone number removed] or [phone number removed]."
    ]


def test_a_heading_that_gives_something_away_is_masked() -> None:
    cleaned = FILTER.clean_blocks([Block(("Contacts", "Sara +12125550187"), "Search lead."), *FILLER])
    assert cleaned.blocks[0].section == ("Contacts", "[removed]")


def test_what_was_removed_is_counted_by_kind_and_never_named() -> None:
    cleaned = FILTER.clean_blocks([Block((), "Ali gets 200k."), Block((), "+123 and +456"), *FILLER])
    assert cleaned.removed == {Kind.PAY: 1, Kind.PHONE: 2}
    assert "200" not in repr(cleaned.removed)


def test_a_pay_table_refuses_the_file() -> None:
    with pytest.raises(RefusedFileError) as refused:
        FILTER.clean_blocks([Block((), "| Name | Salary |\n|---|---|\n| Ali | 200000 |"), *FILLER])
    assert refused.value.kinds == (Kind.PAY,)


def test_a_mostly_sensitive_file_is_refused() -> None:
    with pytest.raises(RefusedFileError) as refused:
        FILTER.clean_blocks([Block((), "Ali gets 200k."), Block((), "Omar earns 90k."), Block((), "+123"), *FILLER])
    assert refused.value.kinds == (Kind.PAY, Kind.PHONE)


def test_one_contact_line_does_not_refuse_a_short_file() -> None:
    assert len(FILTER.clean_blocks([Block((), "Welcome."), Block((), "Call +123.")]).blocks) == 2


@pytest.mark.parametrize("name", ["ali-salary-200k.md", "call +12125550187.txt"])
def test_a_file_name_that_gives_something_away_refuses_the_file(name: str) -> None:
    with pytest.raises(RefusedFileError):
        FILTER.check_name(name)


def test_an_ordinary_file_name_passes() -> None:
    FILTER.check_name("salary-review-process-2026.md")


def test_a_question_loses_only_what_is_sensitive() -> None:
    assert FILTER.clean_text("Ali earns 90k. Is +123 the leave desk?") == "Is [phone number removed] the leave desk?"


def test_a_question_about_pay_without_a_figure_is_kept() -> None:
    assert FILTER.clean_text("What is Ali's salary?") == "What is Ali's salary?"


@pytest.mark.parametrize(("text", "sensitive"), [("Ali gets 200k.", True), ("+123", True), ("Take 90 days.", False)])
def test_an_answer_is_judged_whole(text: str, sensitive: bool) -> None:  # noqa: FBT001 - a table's column
    assert FILTER.is_sensitive(text) is sensitive


@pytest.mark.parametrize("text", ["Ali gets \uff12\uff10\uff10k.", "Ali's sal\u200bary is 200,000", "sal\u00adary: 90"])
def test_look_alike_and_invisible_characters_do_not_hide_pay(text: str) -> None:
    assert FILTER.is_sensitive(text)
