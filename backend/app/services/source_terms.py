"""Terms from Auto Ontology in the graph: which ones, and who may change them.

What a person certified in Auto Ontology is changed there. The graph service
asks here before it changes a text or gives out an address.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.auto_ontology import AutoOntologyItem
from app.services.auto_ontology import text_hash


class CertifiedTextError(ValueError):
    """The text is Auto Ontology's."""


async def load_bound(session: AsyncSession, ontology_id: UUID) -> dict[str, AutoOntologyItem]:
    """The items that have an address in this ontology, by address."""
    rows = await session.scalars(
        select(AutoOntologyItem).where(
            AutoOntologyItem.ontology_id == ontology_id, AutoOntologyItem.uri.is_not(None)
        )
    )
    return {row.uri: row for row in rows}


def refuse_change(item: AutoOntologyItem | None, before: tuple[str, str], after: tuple[str, str]) -> None:
    """Refuse another name or definition for a term that comes from Auto Ontology."""
    if item is not None and not item.detached and text_hash(*before) != text_hash(*after):
        raise CertifiedTextError(
            "The name and definition of this term come from Auto Ontology. Change them there, "
            "and read it again."
        )
