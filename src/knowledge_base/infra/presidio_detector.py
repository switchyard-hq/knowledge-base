"""Finds personal data with Microsoft Presidio, on this machine, and rules for what it lacks.

What crosses the boundary: Presidio's entity names become our kinds; names of
people, places and dates on their own are not sensitive here and are dropped.
"""

from collections.abc import Sequence

from presidio_analyzer import AnalyzerEngine, EntityRecognizer, Pattern, PatternRecognizer, RecognizerRegistry
from presidio_analyzer.nlp_engine import NlpEngineProvider
from presidio_analyzer.predefined_recognizers import (
    CreditCardRecognizer,
    IbanRecognizer,
    PhoneRecognizer,
    UsSsnRecognizer,
)

from knowledge_base.protection.filter import Finding, Kind

_LANGUAGE = "en"
_MODEL = "en_core_web_sm"
# Presidio scores a phone number with no word like "call" beside it 0.4.
_LOWEST_SCORE = 0.4
# Countries whose numbers are recognised without a leading +.
_PHONE_REGIONS = ("US", "GB", "PK", "IN", "AE", "DE")

_KINDS = {
    "CREDIT_CARD": Kind.CARD,
    "IBAN_CODE": Kind.BANK_ACCOUNT,
    "PHONE_NUMBER": Kind.PHONE,
    "US_SSN": Kind.NATIONAL_ID,
}

_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
_DATE = (
    rf"(?:\d{{1,2}}(?:st|nd|rd|th)?\s(?:of\s)?{_MONTH},?\s\d{{4}}|{_MONTH}\s\d{{1,2}}(?:st|nd|rd|th)?,?\s\d{{4}}"
    r"|\d{4}-\d{2}-\d{2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4})"
)
_STREET = r"(?:street|st|road|rd|avenue|ave|lane|ln|drive|close|boulevard|blvd|way|court)"
_UNWELL = r"(?:sick leave|medical leave|absent|off work|suffers?|suffering|treated|recovering)"
_ILLNESS = r"(?:depression|anxiety|cancer|surgery|asthma|diabetes|pregnancy|stress|burnout|an? operation|treatment)"

# What Presidio does not look for, or finds only for one country.
# Presidio's own email rule downloads a list of domains when first used.
_OWN_RULES = {
    Kind.EMAIL: [r"\b[\w.%+-]{1,64}@(?:[a-z0-9-]{1,63}\.){1,8}[a-z]{2,24}\b"],
    Kind.BANK_ACCOUNT: [r"\b(?:account|acct|a/c)\s?(?:number|no|#)?\.?\s?[:#]?\s?\d[\d -]{6,20}\d\b"],
    Kind.NATIONAL_ID: [
        r"\b\d{5}-\d{7}-\d\b",
        r"\b(?:cnic|national id|nic|social security)\s?(?:number|no)?\.?\s?[:#]?\s?\d[\d -]{6,18}\d\b",
    ],
    Kind.PASSPORT: [r"\bpassport\s?(?:number|no|#)?\.?\s?[:#]?\s?(?=[a-z]*\d)[a-z0-9]{6,10}\b"],
    Kind.ADDRESS: [
        rf"\b\d{{1,5}}[a-z]?,?\s(?:[A-Za-z]+\s){{1,3}}{_STREET}\b\.?",
        r"\b(?:home address|lives at|resides at|residence)\s?:?\s?[^\n.;]{5,80}",
    ],
    Kind.BIRTH_DATE: [rf"\b(?:born(?:\son)?|dob|d\.o\.b\.?|date of birth|birthday)\s?(?:is\s)?[:-]?\s?{_DATE}"],
    Kind.HEALTH: [
        r"\b(?:is|was|been|being|got) diagnosed with\b",
        rf"\b{_UNWELL}\s(?:for|from|with)\s{_ILLNESS}\b",
    ],
    Kind.CREDENTIAL: [
        r"\b(?:password|passwd|passcode|pwd|secret|api[ _-]?key|token)\s?(?:is|[:=])\s?[^\s,;]{6,}",
        r"\b(?:sk|pk|ghp|gho|xox[bap]|glpat)[-_][A-Za-z0-9_-]{16,}\b",
        r"\bAKIA[0-9A-Z]{16}\b",
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    ],
}


class PresidioDetector:
    """A protection.filter.Detector. Building it loads a language model, so build one and share it."""

    def __init__(self, company_email_domains: Sequence[str]) -> None:
        self._company_domains = tuple(domain.lower() for domain in company_email_domains)
        engine = NlpEngineProvider(
            nlp_configuration={
                "nlp_engine_name": "spacy",
                "models": [{"lang_code": _LANGUAGE, "model_name": _MODEL}],
            }
        ).create_engine()
        recognizers: list[EntityRecognizer] = [
            CreditCardRecognizer(),
            IbanRecognizer(),
            PhoneRecognizer(supported_regions=_PHONE_REGIONS),
            UsSsnRecognizer(),
            *(_rule(kind, patterns) for kind, patterns in _OWN_RULES.items()),
        ]
        self._analyzer = AnalyzerEngine(
            registry=RecognizerRegistry(recognizers=recognizers, supported_languages=[_LANGUAGE]),
            nlp_engine=engine,
            supported_languages=[_LANGUAGE],
        )

    def find(self, text: str) -> list[Finding]:
        """Return the personal data in text; company email addresses are not personal."""
        results = self._analyzer.analyze(text=text, language=_LANGUAGE, score_threshold=_LOWEST_SCORE)
        findings = [Finding(_kind_of(result.entity_type), result.start, result.end) for result in results]
        return [f for f in findings if not (f.kind is Kind.EMAIL and self._is_company(text[f.start : f.end]))]

    def _is_company(self, address: str) -> bool:
        domain = address.rpartition("@")[2].lower()
        return any(domain == own or domain.endswith(f".{own}") for own in self._company_domains)


def _kind_of(entity: str) -> Kind:
    return _KINDS[entity] if entity in _KINDS else Kind[entity]


def _rule(kind: Kind, patterns: Sequence[str]) -> PatternRecognizer:
    return PatternRecognizer(
        supported_entity=kind.name,
        patterns=[Pattern(name=f"{kind.name} {n}", regex=regex, score=1.0) for n, regex in enumerate(patterns)],
        supported_language=_LANGUAGE,
    )
