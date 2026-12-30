"""What was read from Auto Ontology, beside the graph.

Never in the graph itself: a node's properties go into the JSON export and into
saved versions, and restoring a version rebuilds the graph. Database, schema,
table and column names stay here.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSON
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class AutoOntologySource(Base):
    """The link of an ontology to Auto Ontology, and its last reading."""

    __tablename__ = "auto_ontology_sources"

    ontology_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("ontologies.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    origin: Mapped[str] = mapped_column(Text, default="", server_default="", nullable=False)
    # Its API does not say, so a person does.
    stated_version: Mapped[str] = mapped_column(
        String(64), default="", server_default="", nullable=False
    )
    read_at: Mapped[datetime | None] = mapped_column(nullable=True)
    # While reading: when it last got further, and how far.
    reading_since: Mapped[datetime | None] = mapped_column(nullable=True)
    read_done: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    read_total: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    error: Mapped[str] = mapped_column(Text, default="", server_default="", nullable=False)
    warnings: Mapped[list | None] = mapped_column(JSON, nullable=True)


class AutoOntologyItem(Base):
    """One term or column attribute of Auto Ontology.

    With ``uri``, it has an address in this ontology, for good. A text that may
    quote a value of the database is not kept until a person confirmed it:
    ``text_withheld`` is then true, and only the hash is here.
    """

    __tablename__ = "auto_ontology_items"

    ontology_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("ontologies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # term | column
    source_id: Mapped[str] = mapped_column(String(64), nullable=False)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("auto_ontology_items.id", ondelete="SET NULL"), nullable=True
    )
    name: Mapped[str] = mapped_column(Text, default="", server_default="", nullable=False)
    definition: Mapped[str] = mapped_column(Text, default="", server_default="", nullable=False)
    synonyms: Mapped[list | None] = mapped_column(JSON, nullable=True)
    text_hash: Mapped[str] = mapped_column(String(64), default="", server_default="", nullable=False)
    text_withheld: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    columns: Mapped[list | None] = mapped_column(JSON, nullable=True)
    tables: Mapped[list | None] = mapped_column(JSON, nullable=True)
    blocked: Mapped[list | None] = mapped_column(JSON, nullable=True)
    holds: Mapped[list | None] = mapped_column(JSON, nullable=True)
    pii_columns: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # A person's confirmation, tied to the text and to the reasons it was held for.
    confirmed_hash: Mapped[str] = mapped_column(
        String(64), default="", server_default="", nullable=False
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(nullable=True)
    # False when the last reading no longer found it.
    present: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true"), nullable=False
    )
    # A person said that nothing in Auto Ontology replaces it.
    detached: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    uri: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The text the ontology took over, to know the term when it comes back.
    accepted_hash: Mapped[str] = mapped_column(
        String(64), default="", server_default="", nullable=False
    )
    # Empty for an address from an SDC_Agents registry that is not in the graph yet.
    added_at: Mapped[datetime | None] = mapped_column(nullable=True)
    # SDC_Agents exported this address before OntoDraft had it.
    exported_before: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )

    def __repr__(self) -> str:
        return f"<AutoOntologyItem {self.kind} {self.source_id} uri={self.uri!r}>"
