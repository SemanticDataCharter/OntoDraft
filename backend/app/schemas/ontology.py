"""Pydantic v2 schemas for ontology-related API payloads."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated
from urllib.parse import urlparse
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field


# ---------------------------------------------------------------------------
# Ontology
# ---------------------------------------------------------------------------


def _check_namespace(value: str) -> str:
    """Require an absolute http(s) namespace, ending in ``#`` or ``/``.

    Term IRIs are the namespace plus a name, so a namespace without a
    separator would run the two together. ``#`` is added when neither is there.
    """
    value = value.strip()
    parsed = urlparse(value)
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.netloc
        or re.search(r'[\s<>"{}|\\^`]', value)
    ):
        raise ValueError("The namespace must be a full http:// or https:// address.")
    return value if value.endswith(("#", "/")) else value + "#"


NamespaceUri = Annotated[
    str, Field(min_length=1, max_length=2048), AfterValidator(_check_namespace)
]


class OntologyCreate(BaseModel):
    """Payload to create a new ontology."""

    name: str = Field(..., min_length=1, max_length=255)
    description: str = ""
    namespace_uri: NamespaceUri


class OntologyUpdate(BaseModel):
    """Payload for partial ontology updates."""

    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    namespace_uri: NamespaceUri | None = None


class OntologyRead(BaseModel):
    """Read representation of an ontology."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    description: str
    namespace_uri: str
    status: str
    created_at: datetime
    updated_at: datetime | None = None
    document_count: int = 0


# ---------------------------------------------------------------------------
# Document
# ---------------------------------------------------------------------------


class DocumentRead(BaseModel):
    """Read representation of a document."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    ontology_id: UUID
    filename: str
    content_type: str
    file_size: int
    status: str
    error_message: str | None = None
    uploaded_at: datetime


# ---------------------------------------------------------------------------
# Ontology Version
# ---------------------------------------------------------------------------


class OntologyVersionCreate(BaseModel):
    """Payload to create a new ontology version snapshot."""

    description: str = ""


class OntologyVersionRead(BaseModel):
    """Read representation of an ontology version."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    ontology_id: UUID
    version_number: int
    description: str
    created_at: datetime
