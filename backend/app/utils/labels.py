"""Labels hold the name of a term in full; its other names are synonyms.

A search compares labels as whole names, so "Systolic Blood Pressure (SBP)"
does not match a component called "Systolic Blood Pressure".
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

# One token in parentheses, such as "(SBP)", "(eGFR)" or "(CO2)", but not a
# word such as "(physics)" or a phrase.
_IN_PARENTHESES = re.compile(r"\s*\(\s*([A-Za-z0-9][\w./-]*)\s*\)")
_SMALL_WORDS = {"a", "an", "and", "at", "by", "for", "in", "of", "on", "or", "the", "to", "with"}


def clean_synonyms(values: Any, label: str = "") -> list[str]:
    """Return the texts in *values* once each, without empty ones and *label*."""
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, Iterable):
        return []
    kept: dict[str, None] = {}
    for value in values:
        if isinstance(value, str) and (text := " ".join(value.split())) and text != label:
            kept.setdefault(text, None)
    return list(kept)


def split_abbreviations(label: str) -> tuple[str, list[str]]:
    """Move abbreviations out of *label*: return the full name, and the short ones.

    >>> split_abbreviations("Systolic Blood Pressure (SBP)")
    ('Systolic Blood Pressure', ['SBP'])
    >>> split_abbreviations("B-Type Natriuretic Peptide (BNP) Test")
    ('B-Type Natriuretic Peptide Test', ['BNP Test'])

    A qualifier, such as "Force (physics)" or "Holidays (US)", tells two terms
    apart, so it stays.
    """
    synonyms: list[str] = []
    position = 0
    while match := _IN_PARENTHESES.search(label, position):
        before, after = label[: match.start()], label[match.end():]
        start = _start_of_expansion(before, match[1])
        if start is None:
            position = match.end()
            continue
        synonyms.append(" ".join((before[:start] + match[1] + after).split()))
        label = before + after
        position = match.start()
    label = " ".join(label.split())
    # With two abbreviations, the first short name still holds the second.
    return label, clean_synonyms(
        (split_abbreviations(s)[0] if "(" in s else s for s in synonyms), label
    )


def _start_of_expansion(text: str, short: str) -> int | None:
    """Where in *text* the words start that end it and that *short* stands for."""
    letters = "".join(c for c in short if c.isalpha()).lower()
    capitals = sum(c.isupper() for c in short)
    if not letters or not capitals or len(short) < 2:
        return None

    # The first letters of the last words: "Coronary Artery Calcium (CAC)".
    words = list(re.finditer(r"[A-Za-z0-9]+", text))
    main = [w for w in words if w[0].lower() not in _SMALL_WORDS]
    last = main[-len(letters):]
    if len(letters) > 1 and "".join(w[0][0] for w in last).lower() == letters:
        return last[0].start()

    # Letters from inside words: "Electrocardiography (ECG)".
    if capitals > 1 or (capitals and any(c.isdigit() for c in short)):
        for word in main:
            rest = iter(text[word.start():].lower())
            if word[0][0].lower() == letters[0] and all(c in rest for c in letters):
                return word.start()

    # Capitals after small letters are no word: "Troponin (hs-cTn)".
    if words and re.search(r"[a-z]", short) and re.search(r".[A-Z]", short):
        return words[0].start()
    return None
