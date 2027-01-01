from time import perf_counter

import pytest

from knowledge_base.infra.personal_data_detector import PersonalDataDetector
from knowledge_base.protection.sensitive_data_filter import Kind


@pytest.fixture(scope="module")
def detector() -> PersonalDataDetector:
    return PersonalDataDetector(company_email_domains=["switchyard.example"])


# Shaped like a team key, and built here so that secret scanners do not report it.
TEAM_KEY = "sk-sy-" + "0123456789" * 3

# Every value here is made up; card, IBAN and phone are published test values.
SENSITIVE = [
    ("Call me on +1 212 555 0187.", Kind.PHONE, "+1 212 555 0187"),
    ("Mobile: 0300 1234567", Kind.PHONE, "0300 1234567"),
    ("Write to jane.doe@gmail.com today.", Kind.EMAIL, "jane.doe@gmail.com"),
    ("Pay to GB82 WEST 1234 5698 7654 32.", Kind.BANK_ACCOUNT, "GB82 WEST 1234 5698 7654 32"),
    ("Account number: 00123456789", Kind.BANK_ACCOUNT, "00123456789"),
    ("Card 4111 1111 1111 1111 expires soon.", Kind.CARD, "4111 1111 1111 1111"),
    ("ref:DE89370400440532013000", Kind.BANK_ACCOUNT, "DE89370400440532013000"),
    ("xDE89 3704 0044 0532 0130 00 is the account", Kind.BANK_ACCOUNT, "DE89 3704 0044 0532 0130 00"),
    ("Amex 3782 822463 10005", Kind.CARD, "3782 822463 10005"),
    ("Card 180007866661769", Kind.CARD, "180007866661769"),
    ("ITIN 917-52-6010", Kind.NATIONAL_ID, "917-52-6010"),
    ("Her SSN is 536-90-4399.", Kind.NATIONAL_ID, "536-90-4399"),
    ("CNIC 35202-1234567-1", Kind.NATIONAL_ID, "35202-1234567-1"),
    ("Passport no. AB1234567", Kind.PASSPORT, "AB1234567"),
    ("She lives at 12 Rose Street, Lahore.", Kind.ADDRESS, "12 Rose Street"),
    ("Home address: House 7, Block C, Gulberg", Kind.ADDRESS, "House 7, Block C, Gulberg"),
    ("Born 4 May 1990.", Kind.BIRTH_DATE, "4 May 1990"),
    ("DOB: 1990-05-04", Kind.BIRTH_DATE, "1990-05-04"),
    ("Omar was diagnosed with asthma.", Kind.HEALTH, "diagnosed with"),
    ("Sara is on sick leave for depression.", Kind.HEALTH, "sick leave for"),
    ("password: hunter2!", Kind.CREDENTIAL, "hunter2!"),
    (f"Use key {TEAM_KEY}", Kind.CREDENTIAL, TEAM_KEY),
    ("AWS key AKIAIOSFODNN7EXAMPLE", Kind.CREDENTIAL, "AKIAIOSFODNN7EXAMPLE"),
]

ORDINARY = [
    "You get 90 days of paid parental leave.",
    "Error ERR_CONN_4012 means the peer closed the connection.",
    "Write to help@switchyard.example or it@mail.switchyard.example.",
    "Sara Khan leads the search team in Lahore.",
    "The policy starts on 4 May 2026.",
    "Staff may take sick leave for up to ten days.",
    "Reset your password every 90 days.",
    "Release 10.4.2 replaces 10.4.1.",
    "Ticket 12345678 is closed.",
    "Order 4111 1111 1111 1112 has shipped.",
    "The job ran at 1767052800007.",
    "Bank code GB82 WEST 1234 5698 7654 33 is an example.",
]


@pytest.mark.parametrize(("text", "kind", "value"), SENSITIVE)
def test_personal_data_is_found_in_full(detector: PersonalDataDetector, text: str, kind: Kind, value: str) -> None:
    found = [text[finding.start : finding.end] for finding in detector.find(text) if finding.kind is kind]
    assert any(value in part for part in found), detector.find(text)


@pytest.mark.parametrize("text", ORDINARY)
def test_ordinary_text_is_left_alone(detector: PersonalDataDetector, text: str) -> None:
    assert detector.find(text) == []


@pytest.mark.parametrize("unit", ["1-", "a.", "a@", "a@a."])
def test_hostile_text_cannot_keep_the_detector_busy(detector: PersonalDataDetector, unit: str) -> None:
    started = perf_counter()
    detector.find(unit * 2_000)
    assert perf_counter() - started < 10
