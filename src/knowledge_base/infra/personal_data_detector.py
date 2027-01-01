"""Finds personal data with rules of our own, on this machine.

A number counts only if its check digits hold, where its kind has them, so
that order and ticket numbers are left alone. Names of people and places on
their own are not sensitive here.
"""

import re
from collections.abc import Iterator, Sequence

from phonenumbers import PhoneNumberMatcher

from knowledge_base.protection.sensitive_data_filter import Finding, Kind

# Countries whose numbers are recognised without a leading +.
_PHONE_REGIONS = ("US", "GB", "PK", "IN", "AE", "DE")

_CARD = re.compile(r"(?<![\w-])[1-6]\d{3}(?:[ -]?\d){8,15}(?![\w-])")
_CARD_LENGTHS = range(13, 20)
# Cards that start with 1 have 15 digits; timestamps and order numbers do too, at other lengths.
_LENGTH_STARTING_WITH_1 = 15
_IBAN = re.compile(r"[a-z]{2}\d{2}(?: ?[a-z0-9]){11,30}\b", re.IGNORECASE)
_IBAN_LENGTHS = range(15, 35)

_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
_DATE_PATTERN = (
    rf"(?:\d{{1,2}}(?:st|nd|rd|th)?\s(?:of\s)?{_MONTH},?\s\d{{4}}|{_MONTH}\s\d{{1,2}}(?:st|nd|rd|th)?,?\s\d{{4}}"
    r"|\d{4}-\d{2}-\d{2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4})"
)
_STREET = r"(?:street|st|road|rd|avenue|ave|lane|ln|drive|close|boulevard|blvd|way|court)"
_UNWELL_WORDS = r"(?:sick leave|medical leave|absent|off work|suffers?|suffering|treated|recovering)"
_ILLNESS_WORDS = (
    r"(?:depression|anxiety|cancer|surgery|asthma|diabetes|pregnancy|stress|burnout|an? operation|treatment)"
)

_RULES_BY_KIND = {
    Kind.EMAIL: [r"\b[\w.%+-]{1,64}@(?:[a-z0-9-]{1,63}\.){1,8}[a-z]{2,24}\b"],
    Kind.BANK_ACCOUNT: [r"\b(?:account|acct|a/c)\s?(?:number|no|#)?\.?\s?[:#]?\s?\d[\d -]{6,20}\d\b"],
    Kind.NATIONAL_ID: [
        r"\b(?!000|666)\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b",  # US social security and tax numbers
        r"\b\d{5}-\d{7}-\d\b",
        r"\b(?:cnic|national id|nic|social security)\s?(?:number|no)?\.?\s?[:#]?\s?\d[\d -]{6,18}\d\b",
    ],
    Kind.PASSPORT: [r"\bpassport\s?(?:number|no|#)?\.?\s?[:#]?\s?(?=[a-z]*\d)[a-z0-9]{6,10}\b"],
    Kind.ADDRESS: [
        rf"\b\d{{1,5}}[a-z]?,?\s(?:[A-Za-z]+\s){{1,3}}{_STREET}\b\.?",
        r"\b(?:home address|lives at|resides at|residence)\s?:?\s?[^\n.;]{5,80}",
    ],
    Kind.BIRTH_DATE: [rf"\b(?:born(?:\son)?|dob|d\.o\.b\.?|date of birth|birthday)\s?(?:is\s)?[:-]?\s?{_DATE_PATTERN}"],
    Kind.HEALTH: [
        r"\b(?:is|was|been|being|got) diagnosed with\b",
        rf"\b{_UNWELL_WORDS}\s(?:for|from|with)\s{_ILLNESS_WORDS}\b",
    ],
    Kind.CREDENTIAL: [
        r"\b(?:password|passwd|passcode|pwd|secret|api[ _-]?key|token)\s?(?:is|[:=])\s?[^\s,;]{6,}",
        r"\b(?:sk|pk|ghp|gho|xox[bap]|glpat)[-_][A-Za-z0-9_-]{16,}\b",
        r"\bAKIA[0-9A-Z]{16}\b",
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    ],
}

_KIND_PATTERNS = [(kind, re.compile(rule, re.IGNORECASE)) for kind, rules in _RULES_BY_KIND.items() for rule in rules]


class PersonalDataDetector:
    """A protection.sensitive_data_filter.Detector."""

    def __init__(self, company_email_domains: Sequence[str]) -> None:
        self._company_domains = tuple(domain.lower() for domain in company_email_domains)

    def find(self, text: str) -> list[Finding]:
        """Return the personal data in text; company email addresses are not personal."""
        found = [
            Finding(kind, match.start(), match.end())
            for kind, pattern in _KIND_PATTERNS
            for match in pattern.finditer(text)
        ]
        personal = [
            finding
            for finding in found
            if not (finding.kind is Kind.EMAIL and self._is_company(text[finding.start : finding.end]))
        ]
        return [*personal, *_find_cards(text), *_find_ibans(text), *_find_phones(text)]

    def _is_company(self, address: str) -> bool:
        domain = address.rpartition("@")[2].lower()
        return any(domain == own or domain.endswith(f".{own}") for own in self._company_domains)


def _find_cards(text: str) -> Iterator[Finding]:
    for match in _CARD.finditer(text):
        digits = [int(char) for char in match[0] if char.isdigit()]
        if digits[0] == 1 and len(digits) != _LENGTH_STARTING_WITH_1:
            continue
        if len(digits) in _CARD_LENGTHS and _passes_luhn(digits):
            yield Finding(Kind.CARD, match.start(), match.end())


def _passes_luhn(digits: Sequence[int]) -> bool:
    """Check a card number's last digit: every second digit from the right counts double."""
    doubled = [sum(divmod(2 * digit, 10)) for digit in digits[-2::-2]]
    return (sum(digits[-1::-2]) + sum(doubled)) % 10 == 0


def _find_ibans(text: str) -> Iterator[Finding]:
    for match in _IBAN.finditer(text):
        # Words after the number can match too: drop them until the check digits hold.
        end = match.end()
        while end > match.start():
            if _passes_iban_check(text[match.start() : end].replace(" ", "")):
                yield Finding(Kind.BANK_ACCOUNT, match.start(), end)
                break
            end = text.rfind(" ", match.start(), end)


def _passes_iban_check(iban: str) -> bool:
    """Check an IBAN's two check digits: with letters as numbers, it leaves 1 when divided by 97."""
    if len(iban) not in _IBAN_LENGTHS:
        return False
    return int("".join(str(int(char, 36)) for char in iban[4:] + iban[:4])) % 97 == 1


def _find_phones(text: str) -> Iterator[Finding]:
    for region in _PHONE_REGIONS:
        for match in PhoneNumberMatcher(text, region):
            yield Finding(Kind.PHONE, match.start, match.end)
