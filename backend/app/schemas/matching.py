"""What the screen for matching terms shows, and what a person answers on it."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class TermOut(BaseModel):
    uri: str
    label: str
    node_type: str
    description: str
    definition: str
    synonyms: list[str]


class PairOut(BaseModel):
    own: TermOut
    certified: TermOut
    by_name: bool
    reason: str
    answer: str  # "" | different | related
    merged_before: bool
    problem: str


class MergeOut(BaseModel):
    id: uuid.UUID
    term: TermOut
    own_label: str
    own_uri: str
    exported: bool
    can_undo: bool
    not_restored_address: bool  # after an export our own term may get a new address


class CoverageOut(BaseModel):
    uri: str
    label: str
    node_type: str
    where: str  # both | databases | here
    documents: list[str]


class ComparisonOut(BaseModel):
    host: str
    model: str
    own: int
    certified: int
    withheld: int
    running: bool
    done: int
    total: int
    finished_at: datetime | None
    error: str


class MatchingOut(BaseModel):
    pairs: list[PairOut]
    merges: list[MergeOut]
    coverage: list[CoverageOut]
    comparison: ComparisonOut


class PairIn(BaseModel):
    own: str = Field(..., min_length=1)
    certified: str = Field(..., min_length=1)


class SeenPair(PairIn):
    hash: str = Field(..., min_length=1)


class Pairs(BaseModel):
    pairs: list[PairIn] = Field(..., min_length=1)


class Merges(BaseModel):
    pairs: list[SeenPair] = Field(..., min_length=1)


class Answer(Pairs):
    answer: Literal["", "different", "related"]


class RelationshipOut(BaseModel):
    source: str
    type: str
    target: str


class PreviewOut(PairIn):
    hash: str
    result: TermOut
    replaced_uri: str
    deprecated: bool  # later exports list the replaced address as deprecated
    new_synonyms: list[str]
    description_from_own: bool
    not_kept: dict[str, str]
    relationships_added: list[RelationshipOut]
    relationships_dropped: list[RelationshipOut]


class Undone(BaseModel):
    uri: str
    label: str
