"""The addresses (IRIs) of terms: how they are written, compared and made."""

from __future__ import annotations

import re
from collections.abc import Iterator

XSD_NAMESPACE = "http://www.w3.org/2001/XMLSchema#"

_ABSOLUTE_IRI = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]*://|(urn|tag|info|did|ark|doi):)", re.IGNORECASE)
_NOT_IN_AN_IRI = re.compile(r'[\x00-\x20<>"{}|\\^`]')
_SUFFIXES = {"class": "Class", "property": "Property", "concept": "Concept", "individual": "Item"}


def as_namespace(uri: str) -> str:
    """Return *uri* ending in ``#`` or ``/``."""
    return uri if uri.endswith(("#", "/")) else uri + "#"


def resolve_address(uri: str, namespace_uri: str) -> str:
    """Return the full address of a term.

    A language model answers with fragments (``Pump``), while the editor and an
    import use full addresses. Without one form, the same term could be stored
    twice and exported at one address with two labels. ``xsd:`` datatypes keep
    their short form.
    """
    uri = uri.strip()
    if uri.startswith(XSD_NAMESPACE):
        return "xsd:" + uri[len(XSD_NAMESPACE):]
    if not uri or uri.startswith("xsd:") or _ABSOLUTE_IRI.match(uri):
        return uri
    fragment = _NOT_IN_AN_IRI.sub("", re.sub(r"\s+", "_", uri.lstrip("#")))
    return as_namespace(namespace_uri) + fragment if fragment else ""


def is_valid_address(uri: str) -> bool:
    """Whether *uri* is absolute and holds no character that an IRI cannot."""
    return bool(_ABSOLUTE_IRI.match(uri)) and not _NOT_IN_AN_IRI.search(uri)


def address_from_label(label: str, namespace_uri: str) -> str:
    """Make an address from a label: "water pump (GPS)" gives ``WaterPumpGPS``."""
    words = re.findall(r"\w+", label.replace("_", " "))
    fragment = "".join(word[0].upper() + word[1:] for word in words)
    if not fragment:
        raise ValueError("Give an address: the label has no letters or digits to make one from")
    if fragment[0].isdigit():
        fragment = "_" + fragment  # Turtle and RDF/XML names cannot start with a digit.
    return as_namespace(namespace_uri) + fragment


def same_address(uri: str) -> str:
    """The form in which two addresses are compared: without regard to case.

    ``#Owner`` and ``#owner`` are two addresses to a computer and one to a
    person, and some systems that store them do not tell them apart.
    """
    return uri.casefold()


def alternatives(uri: str, node_type: str) -> Iterator[str]:
    """*uri*, then the addresses to try when another term has it."""
    yield uri
    named = uri + _SUFFIXES.get(node_type, "Term")
    yield named
    number = 2
    while True:
        yield f"{named}{number}"
        number += 1
