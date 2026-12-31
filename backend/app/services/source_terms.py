"""Terms from Auto Ontology in the graph: which ones, and who may change them.

What a person certified in Auto Ontology is changed there. The graph service
asks here before it changes a text or gives out an address.
"""

from __future__ import annotations

from collections.abc import Container
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.auto_ontology import AutoOntologyItem
from app.models.matching import TermMerge
from app.services.auto_ontology import text_hash

if TYPE_CHECKING:
    from app.services.graph_service import GraphNode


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


async def restore_merged(
    session: AsyncSession, ontology_id: UUID, node: GraphNode, present: Container[str]
) -> None:
    """Give a term that was merged, deleted and now comes back what the merges gave it.

    *present* holds the addresses in the graph: an own term that is there again
    is not merged anymore.
    """
    rows = await session.scalars(
        select(TermMerge).where(
            TermMerge.ontology_id == ontology_id, TermMerge.kept_uri == node.uri,
            TermMerge.undone.is_(False),
        ).order_by(TermMerge.created_at)
    )
    rows = [row for row in rows if row.gone_uri not in present]
    if not rows:
        return
    node.properties["merged"] = [row.own_uri for row in rows]
    node.properties["replaces"] = [row.gone_uri for row in rows]
    if node.node_type == "concept":
        node.node_type = rows[-1].added["node_type"]
        for name in ("property_type", "range_datatype"):
            if value := rows[-1].before["own"]["properties"].get(name):
                node.properties[name] = value


def refuse_change(item: AutoOntologyItem | None, before: tuple[str, str], after: tuple[str, str]) -> None:
    """Refuse another name or definition for a term that comes from Auto Ontology."""
    if item is not None and not item.detached and text_hash(*before) != text_hash(*after):
        raise CertifiedTextError(
            "The name and definition of this term come from Auto Ontology. Change them there, "
            "and read it again."
        )
