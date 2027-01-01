import pytest

from knowledge_base.documents.reference_codes import find_codes


@pytest.mark.parametrize(
    ("text", "codes"),
    [
        ("What does ERR_CONN_4012 mean?", {"err_conn_4012"}),
        ("err_conn_4012", {"err_conn_4012"}),
        ("Is PAY-1191 fixed in 8.4.3.", {"pay-1191", "8.4.3"}),
        ("part TX-200-W, not TX-200-B", {"tx-200-w", "tx-200-b"}),
        ("part TX\u2011200\u2011W", {"tx-200-w"}),
        ("Check the X-Signature-256 header", {"x-signature-256"}),
        ("set MAX_RETRIES", {"max_retries"}),
        ("order 1000234", {"1000234"}),
    ],
)
def test_codes_are_found_whole_however_they_are_written(text: str, codes: set[str]) -> None:
    assert find_codes(text) == codes


@pytest.mark.parametrize("text", ["", "a well-known problem", "in 2026", "25 days", "1,500 euros", "__bold__", "e.g."])
def test_ordinary_words_and_short_numbers_are_no_codes(text: str) -> None:
    assert find_codes(text) == set()
