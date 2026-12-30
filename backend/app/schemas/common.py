"""Shared / generic Pydantic v2 schemas used across the API."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class StatusResponse(BaseModel):
    """Simple status response for health checks and generic acknowledgements."""

    status: str
    message: str = ""


class TaskStatus(BaseModel):
    """Progress report for a long-running background task (Celery)."""

    task_id: str
    status: str
    progress: int = Field(default=0, ge=0, le=100)
    message: str = ""
    result: dict[str, Any] | None = None


class PaginatedResponse(BaseModel):
    """Generic paginated response wrapper."""

    items: list[Any]
    total: int
    page: int
    page_size: int


class LeftOutItem(BaseModel):
    """One kind of content in an imported file that was not taken in."""

    what: str
    count: int
    examples: list[str] = Field(default_factory=list)


class ImportResult(BaseModel):
    """Result of a synchronous RDF import operation."""

    status: str
    classes_imported: int
    properties_imported: int
    concepts_imported: int = 0
    deprecated_terms: int = 0
    relationships_imported: int
    already_present: int = 0
    left_out: list[LeftOutItem] = Field(default_factory=list)
    message: str = ""
