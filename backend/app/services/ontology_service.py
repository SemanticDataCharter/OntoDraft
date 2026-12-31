"""High-level ontology orchestration service.

Provides CRUD operations on the Ontology SQLAlchemy model, version
management (snapshot/rollback via JSON-LD), and coordinates with the
graph service for AGE graph lifecycle management.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.export_service import export_ontology
from app.services.graph_service import GraphEdge, GraphNode, GraphService
from app.services.term_matching import follow_graph

if TYPE_CHECKING:
    from app.models.ontology import Ontology, OntologyVersion
    from app.schemas.ontology import OntologyCreate, OntologyUpdate

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------

async def create_ontology(
    session: AsyncSession,
    data: "OntologyCreate",
    user_id: UUID,
) -> "Ontology":
    """Create a new ontology record and its backing AGE graph.

    Args:
        session: Async DB session.
        data: Pydantic creation schema (name, description, namespace_uri).
        user_id: Owning user's UUID.

    Returns:
        The persisted Ontology ORM instance.
    """
    from app.models.ontology import Ontology

    ontology = Ontology(
        user_id=user_id,
        name=data.name,
        description=getattr(data, "description", None) or "",
        namespace_uri=data.namespace_uri,
        status="draft",
    )
    session.add(ontology)
    await session.flush()  # populate ontology.id

    # Create the AGE graph for this ontology
    try:
        await GraphService.create_graph(session, ontology.id)
    except Exception as exc:
        logger.error("Failed to create AGE graph for ontology %s: %s", ontology.id, exc)
        # Non-fatal: the graph can be created lazily during processing

    await session.commit()
    await session.refresh(ontology)
    logger.info("Created ontology '%s' (id=%s)", ontology.name, ontology.id)
    return ontology


async def get_ontology(
    session: AsyncSession,
    ontology_id: UUID,
) -> "Ontology":
    """Fetch a single ontology by ID.

    Raises:
        ValueError: If the ontology does not exist.
    """
    from app.models.ontology import Ontology

    result = await session.execute(
        select(Ontology).where(Ontology.id == ontology_id)
    )
    ontology = result.scalar_one_or_none()
    if ontology is None:
        raise ValueError(f"Ontology {ontology_id} not found")
    return ontology


async def list_ontologies(
    session: AsyncSession,
    user_id: UUID,
) -> list["Ontology"]:
    """List all ontologies belonging to a user, ordered by creation date."""
    from app.models.ontology import Ontology

    result = await session.execute(
        select(Ontology)
        .where(Ontology.user_id == user_id)
        .order_by(Ontology.created_at.desc())
    )
    return list(result.scalars().all())


async def update_ontology(
    session: AsyncSession,
    ontology_id: UUID,
    data: "OntologyUpdate",
) -> "Ontology":
    """Update mutable fields on an existing ontology.

    Args:
        session: Async DB session.
        ontology_id: UUID of the ontology to update.
        data: Pydantic update schema with optional fields.

    Returns:
        The updated Ontology ORM instance.

    Raises:
        ValueError: If the ontology does not exist.
    """
    ontology = await get_ontology(session, ontology_id)

    update_fields = data.model_dump(exclude_unset=True) if hasattr(data, "model_dump") else data.dict(exclude_unset=True)

    for field_name, value in update_fields.items():
        if hasattr(ontology, field_name):
            setattr(ontology, field_name, value)

    await session.commit()
    await session.refresh(ontology)
    logger.info("Updated ontology %s", ontology_id)
    return ontology


async def delete_ontology(
    session: AsyncSession,
    ontology_id: UUID,
) -> None:
    """Delete an ontology and drop its AGE graph.

    Args:
        session: Async DB session.
        ontology_id: UUID of the ontology to delete.

    Raises:
        ValueError: If the ontology does not exist.
    """
    ontology = await get_ontology(session, ontology_id)

    # Drop the AGE graph
    try:
        await GraphService.drop_graph(session, ontology_id)
    except Exception as exc:
        logger.warning("Failed to drop AGE graph for ontology %s: %s", ontology_id, exc)

    await session.delete(ontology)
    await session.commit()
    logger.info("Deleted ontology %s", ontology_id)


# ---------------------------------------------------------------------------
# Version management
# ---------------------------------------------------------------------------

async def create_version(
    session: AsyncSession,
    ontology_id: UUID,
    description: str = "",
) -> "OntologyVersion":
    """Snapshot the current graph state as a new version.

    Exports the graph as JSON-LD, stores it in a new OntologyVersion row,
    and increments the version number.

    Args:
        session: Async DB session.
        ontology_id: UUID of the ontology.
        description: Human-readable description of this version.

    Returns:
        The created OntologyVersion ORM instance.
    """
    from app.models.ontology import OntologyVersion

    ontology = await get_ontology(session, ontology_id)

    # Determine next version number
    result = await session.execute(
        select(OntologyVersion)
        .where(OntologyVersion.ontology_id == ontology_id)
        .order_by(OntologyVersion.version_number.desc())
        .limit(1)
    )
    latest = result.scalar_one_or_none()
    next_version = (latest.version_number + 1) if latest else 1

    # The plain JSON export holds everything in the graph. JSON-LD does not.
    snapshot = json.loads(
        await export_ontology(
            session, ontology_id, fmt="json", namespace_uri=ontology.namespace_uri,
        )
    )

    version = OntologyVersion(
        ontology_id=ontology_id,
        version_number=next_version,
        snapshot_jsonld=snapshot,
        description=description or f"Version {next_version}",
    )
    session.add(version)
    await session.commit()
    await session.refresh(version)

    logger.info(
        "Created version %d for ontology %s",
        next_version,
        ontology_id,
    )
    return version


async def list_versions(
    session: AsyncSession,
    ontology_id: UUID,
) -> list["OntologyVersion"]:
    """List all versions for an ontology, newest first."""
    from app.models.ontology import OntologyVersion

    result = await session.execute(
        select(OntologyVersion)
        .where(OntologyVersion.ontology_id == ontology_id)
        .order_by(OntologyVersion.version_number.desc())
    )
    return list(result.scalars().all())


async def rollback_version(
    session: AsyncSession,
    ontology_id: UUID,
    version_id: UUID,
) -> None:
    """Restore the ontology graph from a previous version snapshot.

    1. Load the OntologyVersion snapshot.
    2. Drop the current AGE graph.
    3. Recreate the graph from the snapshot data.

    Args:
        session: Async DB session.
        ontology_id: UUID of the ontology.
        version_id: UUID of the version to roll back to.

    Raises:
        ValueError: If the ontology or version is not found.
    """
    from app.models.ontology import OntologyVersion

    # Load the target version
    result = await session.execute(
        select(OntologyVersion).where(
            OntologyVersion.id == version_id,
            OntologyVersion.ontology_id == ontology_id,
        )
    )
    version = result.scalar_one_or_none()
    if version is None:
        raise ValueError(
            f"Version {version_id} not found for ontology {ontology_id}"
        )

    snapshot = version.snapshot_jsonld
    if not snapshot:
        raise ValueError(f"Version {version_id} has no snapshot data")

    # Read the snapshot before anything is deleted.
    if isinstance(snapshot, dict) and "nodes" in snapshot:
        nodes, edges = _read_json_snapshot(snapshot)
    else:
        nodes, edges = _read_jsonld_snapshot(snapshot)
    if not nodes:
        raise ValueError(f"Version {version_id} holds no terms; nothing was changed")

    await GraphService.create_graph(session, ontology_id)
    await GraphService.lock(session, ontology_id)
    await GraphService.drop_graph(session, ontology_id)
    index = await GraphService.load_index(session, ontology_id)
    if index.nodes:
        raise RuntimeError("The graph could not be cleared")
    for node in nodes:
        await GraphService.merge_node(session, ontology_id, index, node)
    for edge in edges:
        await GraphService.merge_edge(
            session, ontology_id, index,
            edge.source_uri, edge.target_uri, edge.edge_type, edge.label or None,
        )
    await follow_graph(session, ontology_id)

    logger.info(
        "Rolled back ontology %s to version %s (v%d)",
        ontology_id,
        version_id,
        version.version_number,
    )


def _read_json_snapshot(data: dict) -> tuple[list[GraphNode], list[GraphEdge]]:
    """Read a plain JSON snapshot (nodes + edges)."""
    nodes = [
        GraphNode(
            uri=n.get("uri", ""),
            label=n.get("label", ""),
            description=n.get("description", ""),
            node_type=n.get("node_type") or "class",
            properties=n.get("properties") or {},
        )
        for n in data.get("nodes", [])
    ]
    edges = [
        GraphEdge(
            source_uri=e.get("source_uri", ""),
            target_uri=e.get("target_uri", ""),
            edge_type=e.get("edge_type", ""),
            label=e.get("label", ""),
        )
        for e in data.get("edges", [])
    ]
    return nodes, edges


def _read_jsonld_snapshot(data: dict | list) -> tuple[list[GraphNode], list[GraphEdge]]:
    """Read a JSON-LD snapshot, as versions before 4.0.0 stored them."""
    from rdflib import Graph as RdfGraph

    from app.services.import_service import read_ontology

    try:
        parsed = read_ontology(RdfGraph().parse(data=json.dumps(data), format="json-ld"))
    except Exception as exc:
        raise ValueError(f"Could not parse JSON-LD snapshot: {exc}") from exc
    return list(parsed.nodes.values()), [
        GraphEdge(source_uri=s, target_uri=t, edge_type=kind) for s, kind, t in parsed.edges
    ]
