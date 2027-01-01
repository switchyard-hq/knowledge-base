"""Finds the codes in a text: names such as ERR_CONN_4012 or TX-200-W.

Search by meaning mixes up codes that look alike, so they are also searched
for exactly. Ordinary words are not: they stand in too many passages, and
measurably push the right one down.
"""

import re

# Word and PDF files write hyphens that only look like the one people type.
_LOOKALIKE_HYPHENS = str.maketrans(dict.fromkeys("\N{HYPHEN}\N{NON-BREAKING HYPHEN}\N{EN DASH}", "-"))
_WORD_PATTERN = re.compile(r"\w+(?:[-.]\w+)*")
_SHORTEST_NUMERIC_CODE = 5  # shorter ones are mostly years, amounts and list numbers


def find_codes(text: str) -> set[str]:
    """Return the codes in text, in lower case."""
    words = (word.strip("_") for word in _WORD_PATTERN.findall(text.translate(_LOOKALIKE_HYPHENS).lower()))
    return {word for word in words if _is_code(word)}


def _is_code(word: str) -> bool:
    if "_" in word:
        return True
    if not any(character.isdigit() for character in word):
        return False
    return any(character.isalpha() for character in word) or len(word) >= _SHORTEST_NUMERIC_CODE
