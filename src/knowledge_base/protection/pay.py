"""Tells whether text gives away pay.

Written for this service: ready-made detectors find card numbers and emails,
not "Ali takes home two hundred a year". The rules prefer removing too much
to letting pay through; tests/unit/protection/test_pay.py lists both sides.
"""

import re

_WORDS = re.compile(
    r"\b(?:salar(?:y|ies)|wages?|payroll|payslips?|remuneration|stipends?|compensation|bonus(?:es)?|ctc"
    r"|(?:base|gross|net|annual|monthly|hourly|take-?home|equal)[ _-]pay"
    r"|pay[ _-](?:band|grade|rate|scale|rise|raise|range)s?|(?:day|hourly)[ _-]rate)\b",
    re.IGNORECASE,
)

# Repeats are bounded: an uploaded file must not be able to keep a pattern busy.
_NUMBER = r"\d[\d,. ]{0,20}\d|\d"
_LARGE = r"(?:hundred|thousand|million|lakhs?|lacs?|crores?)"
_SPELLED = (
    r"(?:(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|forty|fifty|sixty"
    rf"|seventy|eighty|ninety|a|half a)[ -]){{1,6}}{_LARGE}(?:[ -]{_LARGE}){{0,3}}"
)
_CURRENCY = r"(?:[$€£¥₹₨]|\b(?:usd|eur|gbp|pkr|inr|aed|sar|rs|dollars?|euros?|pounds?|rupees?)\b\.?)"
_SHORT = r"(?:k|m|mn|lpa)\b"
# An amount of money: it says so by a currency or by its size.
_MONEY = (
    rf"(?:{_CURRENCY}\s?(?:{_NUMBER})(?:\s?{_SHORT}|\s{_LARGE})?|(?:{_NUMBER})\s?(?:{_SHORT}|{_LARGE}\b|{_CURRENCY}))"
)
_ANY_AMOUNT = rf"(?:{_MONEY}|{_SPELLED}|{_NUMBER})"
_PERIOD = (
    r"(?:(?:/|\b(?:a|an|per|each|every)\s)\s?(?:year|yr|annum|month|week|day|hour|hr)\b"
    r"|annually|yearly|monthly|hourly|p\.?a\b)"
)

_AMOUNT = re.compile(rf"{_MONEY}|{_SPELLED}|\b\d{{1,3}}(?:[,. ]\d{{3}})+\b|\b\d{{4,}}\b", re.IGNORECASE)
# Beside a pay word any figure counts, but for dates, durations and years.
_FIGURE = re.compile(
    rf"{_MONEY}|{_SPELLED}|\b(?:five|six|seven)[ -]figures?\b"
    r"|(?<![\d,.])(?!(?:19|20)\d\d\b(?![,.]\d))\d[\d,.]*+(?!(?:st|nd|rd|th)\b)"
    r"(?!\s?-?(?:days?|weeks?|months?|years?|hours?)\b)",
    re.IGNORECASE,
)
_EARNS = r"\b(?:earn(?:s|ed|ing)?|makes?|made|making|(?:takes?|took|taking) home)\b"
_RECEIVES = r"\b(?:gets?|got|(?:is|was|are|were|being) (?:paid|offered|on)|offered|draws)\b"
_EARNINGS = re.compile(
    rf"{_EARNS}\s(?:\w+\s){{0,2}}?{_ANY_AMOUNT}\s?{_PERIOD}"
    rf"|(?:{_EARNS}|{_RECEIVES})\s(?:\w+\s){{0,2}}?(?:{_MONEY}|{_SPELLED})(?=\s*(?:$|[.,;:!?)]|{_PERIOD}|and\b|but\b))"
    # A name and a yearly or monthly sum: "Sara - $16,500/month".
    rf"|^[^\d\n]{{2,40}}[:\u2013\u2014-]\s?{_MONEY}\s?{_PERIOD}",
    re.IGNORECASE | re.MULTILINE,
)
_CELL_SEPARATOR = re.compile(r"[|\t;,]")
_LONGEST_COLUMN_NAME = 30


def tells_pay(text: str) -> bool:
    """Report whether text on its own gives away someone's or some role's pay."""
    return bool(_EARNINGS.search(text)) or (mentions_pay(text) and bool(_FIGURE.search(text)))


def mentions_pay(text: str) -> bool:
    """Report whether text speaks of pay, with or without a figure."""
    return bool(_WORDS.search(_spaced(text)))


def mentions_amount(text: str) -> bool:
    """Report whether text holds a figure that could be pay if the text beside it speaks of pay."""
    return bool(_AMOUNT.search(text))


def has_pay_column(text: str) -> bool:
    """Report whether text is a table with a column of pay, also when a title or other rows stand above its header."""
    lines = text.strip().splitlines()
    if not lines:
        return False
    if _names_pay_column(lines[0]):
        return True
    # A row of names counts as a header only if a figure stands somewhere below it.
    last_amount = next((n for n in range(len(lines) - 1, 0, -1) if mentions_amount(lines[n])), 0)
    return any("|" in line and _names_pay_column(line) for line in lines[1:last_amount])


def _names_pay_column(header: str) -> bool:
    cells = [cell.strip() for cell in _CELL_SEPARATOR.split(header) if cell.strip()]
    is_table = len(cells) > 1 and all(len(cell) <= _LONGEST_COLUMN_NAME for cell in cells) and header[-1] not in ".!?"
    return is_table and any(mentions_pay(cell) for cell in cells)


def _spaced(text: str) -> str:
    """Return text with the underscores of names like gross_salary as spaces."""
    return text.replace("_", " ")
