"""What the screen for Auto Ontology shows, and what a person decides on it."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class AutoOntologyItemOut(BaseModel):
    id: uuid.UUID
    kind: str  # term | column
    parent_id: uuid.UUID | None
    state: str
    name: str
    definition: str
    # True when a person has to ask for the text, because it may quote a value.
    text_withheld: bool
    text_hash: str
    blocked: list[str]
    holds: list[str]
    pii_columns: list[str]
    columns: list[str]
    tables: list[str]
    uri: str | None
    label_here: str
    definition_here: str
    same_name: list[str]


class MatchOut(BaseModel):
    old_id: uuid.UUID
    new_id: uuid.UUID | None
    by_column: bool
    detached: bool


class AutoOntologyStatus(BaseModel):
    problem: str | None
    deployment: str
    stated_version: str
    read_at: datetime | None
    reading: bool
    read_done: int
    read_total: int
    error: str
    warnings: list[str]
    items: list[AutoOntologyItemOut]
    matches: list[MatchOut]
    waiting: int
    map_columns: int
    map_not_exported: int


class ReadRequest(BaseModel):
    version: str | None = Field(default=None, max_length=64)


class ItemIds(BaseModel):
    ids: list[uuid.UUID]


class TextOut(BaseModel):
    id: uuid.UUID
    name: str
    definition: str
    synonyms: list[str]
    review_hash: str


class Hashes(BaseModel):
    """What was shown for each item, so that nobody confirms something else."""

    items: dict[uuid.UUID, str]


class MatchRequest(BaseModel):
    replaced_by: dict[uuid.UUID, uuid.UUID] = Field(default_factory=dict)  # old: new
    keep: list[uuid.UUID] = Field(default_factory=list)


class Done(BaseModel):
    count: int


class RegistryOut(BaseModel):
    addresses: int
    deprecated: int
    left_out: list[str]
