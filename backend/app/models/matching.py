"""What people answered about terms from documents and terms from Auto Ontology.

Beside the graph, like what was read from Auto Ontology. Which terms *are*
merged is in the graph itself, so that a restored version brings its own answer.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSON
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def _ontology() -> Mapped[uuid.UUID]:
    return mapped_column(ForeignKey("ontologies.id", ondelete="CASCADE"), nullable=False, index=True)


def _text() -> Mapped[str]:
    return mapped_column(Text, default="", server_default="", nullable=False)


class TermPair(Base):
    """A pair that the language model suggested, or that a person answered.

    Pairs with the same name are found each time and need no row.
    """

    __tablename__ = "term_pairs"
    __table_args__ = (UniqueConstraint("ontology_id", "own_uri", "certified_uri"),)

    ontology_id: Mapped[uuid.UUID] = _ontology()
    own_uri: Mapped[str] = mapped_column(Text, nullable=False)
    certified_uri: Mapped[str] = mapped_column(Text, nullable=False)
    # From the language model, for these two texts and no others. Empty without one.
    reason: Mapped[str] = _text()
    texts_hash: Mapped[str] = mapped_column(String(64), default="", server_default="", nullable=False)
    answer: Mapped[str] = mapped_column(  # "" | different | related
        String(16), default="", server_default="", nullable=False
    )
    answered_at: Mapped[datetime | None] = mapped_column(nullable=True)


class TermMerge(Base):
    """What is needed to take a merge apart again."""

    __tablename__ = "term_merges"

    ontology_id: Mapped[uuid.UUID] = _ontology()
    item_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("auto_ontology_items.id", ondelete="SET NULL"), nullable=True
    )
    kept_uri: Mapped[str] = mapped_column(Text, nullable=False)
    own_uri: Mapped[str] = mapped_column(Text, nullable=False)
    certified_uri: Mapped[str] = mapped_column(Text, nullable=False)  # before the merge
    before: Mapped[dict] = mapped_column(JSON, nullable=False)  # both terms and their relationships
    added: Mapped[dict] = mapped_column(JSON, nullable=False)  # what the merge gave the kept term
    exported: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    undone: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )

    @property
    def gone_uri(self) -> str:
        return self.own_uri if self.kept_uri == self.certified_uri else self.certified_uri


class TermDocument(Base):
    """In which document a term was found. *uri* is the address it had then."""

    __tablename__ = "term_documents"
    __table_args__ = (UniqueConstraint("ontology_id", "uri", "document_id"),)

    ontology_id: Mapped[uuid.UUID] = _ontology()
    uri: Mapped[str] = mapped_column(Text, nullable=False)
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )


class MeaningComparison(Base):
    """The last comparison by the language model, and how far it got."""

    __tablename__ = "meaning_comparisons"

    ontology_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("ontologies.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    running_since: Mapped[datetime | None] = mapped_column(nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(nullable=True)
    done: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    total: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    error: Mapped[str] = _text()
