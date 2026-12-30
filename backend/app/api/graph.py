"""Graph manipulation routes (classes, relationships) for an ontology."""

from __future__ import annotations

import logging
import uuid
from urllib.parse import unquote

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.ontology import Ontology
from app.schemas.common import StatusResponse
from app.schemas.graph import (
    AutoOntologyOrigin,
    ClassCreate,
    ClassUpdate,
    GraphData,
    GraphEdge,
    GraphNode,
    RelationshipCreate,
)
from app.services.graph_service import (
    DuplicateTermError,
    GraphService,
)
from app.services.graph_service import (
    GraphData as ServiceGraphData,
)
from app.services.graph_service import (
    GraphNode as ServiceGraphNode,
)
from app.services.source_terms import CertifiedTextError, load_bound
from app.utils.addresses import resolve_address

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/ontologies/{ontology_id}", tags=["graph"])


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _get_ontology_or_404(
    ontology_id: uuid.UUID,
    session: AsyncSession,
) -> Ontology:
    result = await session.execute(
        select(Ontology).where(Ontology.id == ontology_id)
    )
    ontology = result.scalars().first()
    if ontology is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Ontology {ontology_id} not found.",
        )
    return ontology


def _to_schema_node(n: ServiceGraphNode) -> GraphNode:
    own_fields = ("edited", "synonyms", "definition", "merged", "replaces")
    return GraphNode(
        id=n.uri,
        uri=n.uri,
        label=n.label,
        node_type=n.node_type or "class",
        properties={k: v for k, v in (n.properties or {}).items() if k not in own_fields},
        description=n.description or "",
        definition=n.definition,
        synonyms=n.synonyms,
    )


def _to_schema_graph(service_data: ServiceGraphData) -> GraphData:
    """Convert service-layer dataclass GraphData to Pydantic schema GraphData."""
    nodes = [_to_schema_node(n) for n in service_data.nodes]
    edges = [
        GraphEdge(
            id=f"{e.source_uri}-{e.edge_type}-{e.target_uri}",
            source=e.source_uri,
            target=e.target_uri,
            edge_type=e.edge_type,
            properties=e.properties or {},
        )
        for e in service_data.edges
    ]
    return GraphData(nodes=nodes, edges=edges)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@router.get(
    "/graph",
    response_model=GraphData,
    summary="Get full graph data",
)
async def get_graph(
    ontology_id: uuid.UUID,
    session: AsyncSession = Depends(get_db, scope="function"),
) -> GraphData:
    await _get_ontology_or_404(ontology_id, session)
    try:
        service_data = await GraphService.get_graph(session, ontology_id)
        bound = await load_bound(session, ontology_id)
    except Exception:
        logger.exception("Failed to retrieve graph for ontology %s.", ontology_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve graph data.",
        )
    graph = _to_schema_graph(service_data)
    for node in graph.nodes:
        if item := bound.get(node.uri):
            node.from_auto_ontology = AutoOntologyOrigin(
                kind=item.kind,
                read_only=not item.detached,
                columns=[
                    ".".join(filter(None, (c["database"], c["schema"], c["table"], c["column"])))
                    for c in (item.columns if item.kind == "column" else item.tables) or []
                ],
            )
    return graph


@router.post(
    "/classes",
    response_model=GraphNode,
    status_code=status.HTTP_201_CREATED,
    summary="Add a term to the ontology graph",
)
async def add_class(
    ontology_id: uuid.UUID,
    body: ClassCreate,
    session: AsyncSession = Depends(get_db, scope="function"),
) -> GraphNode:
    ontology = await _get_ontology_or_404(ontology_id, session)
    properties = {
        "synonyms": body.synonyms,
        "definition": body.definition,
        "property_type": body.property_type,
        "range_datatype": body.range_datatype,
    }
    try:
        node = await GraphService.add_term(
            session,
            ontology_id,
            ontology.namespace_uri,
            ServiceGraphNode(
                uri=body.uri,
                label=body.label,
                description=body.description,
                node_type=body.node_type,
                properties={name: value for name, value in properties.items() if value},
            ),
            parent_uri=resolve_address(body.parent_uri, ontology.namespace_uri)
            if body.parent_uri
            else None,
        )
    except DuplicateTermError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )
    except Exception:
        logger.exception("Failed to add class for ontology %s.", ontology_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to add class.",
        )
    return _to_schema_node(node)


@router.patch(
    "/classes/{uri:path}",
    response_model=GraphNode,
    summary="Update a term of any kind",
)
async def update_class(
    ontology_id: uuid.UUID,
    uri: str,
    body: ClassUpdate,
    session: AsyncSession = Depends(get_db, scope="function"),
) -> GraphNode:
    await _get_ontology_or_404(ontology_id, session)
    decoded_uri = unquote(uri)
    try:
        node = await GraphService.update_term(
            session,
            ontology_id,
            uri=decoded_uri,
            label=body.label,
            description=body.description,
            synonyms=body.synonyms,
            definition=body.definition,
        )
        if body.node_type:
            node = await GraphService.set_type(session, ontology_id, decoded_uri, body.node_type)
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No term has the address {decoded_uri}.",
        )
    except CertifiedTextError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )
    except Exception:
        logger.exception(
            "Failed to update class %s for ontology %s.", decoded_uri, ontology_id
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update class.",
        )
    return _to_schema_node(node)


@router.delete(
    "/classes/{uri:path}",
    response_model=StatusResponse,
    summary="Delete a term of any kind",
)
async def delete_class(
    ontology_id: uuid.UUID,
    uri: str,
    session: AsyncSession = Depends(get_db, scope="function"),
) -> StatusResponse:
    await _get_ontology_or_404(ontology_id, session)
    decoded_uri = unquote(uri)
    try:
        await GraphService.delete_term(session, ontology_id, decoded_uri)
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No term has the address {decoded_uri}.",
        )
    except Exception:
        logger.exception(
            "Failed to delete class %s for ontology %s.", decoded_uri, ontology_id
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to delete class.",
        )
    return StatusResponse(status="ok", message=f"{decoded_uri} deleted.")


@router.post(
    "/relationships",
    response_model=StatusResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add a relationship between two nodes",
)
async def add_relationship(
    ontology_id: uuid.UUID,
    body: RelationshipCreate,
    session: AsyncSession = Depends(get_db, scope="function"),
) -> StatusResponse:
    await _get_ontology_or_404(ontology_id, session)
    try:
        await GraphService.add_relationship(
            session,
            ontology_id,
            source_uri=body.source_uri,
            target_uri=body.target_uri,
            rel_type=body.relationship_type,
        )
    except DuplicateTermError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )
    except Exception:
        logger.exception(
            "Failed to add relationship for ontology %s.", ontology_id
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to add relationship.",
        )
    return StatusResponse(status="ok", message="Relationship created.")


@router.delete(
    "/relationships/{rel_id}",
    response_model=StatusResponse,
    summary="Delete a relationship",
)
async def delete_relationship(
    ontology_id: uuid.UUID,
    rel_id: str,
    source_uri: str = Query(..., description="Source node URI"),
    target_uri: str = Query(..., description="Target node URI"),
    rel_type: str = Query(..., description="Relationship type"),
    session: AsyncSession = Depends(get_db, scope="function"),
) -> StatusResponse:
    await _get_ontology_or_404(ontology_id, session)
    try:
        await GraphService.delete_relationship(
            session,
            ontology_id,
            source_uri=unquote(source_uri),
            target_uri=unquote(target_uri),
            rel_type=rel_type,
        )
    except KeyError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Relationship not found.",
        )
    except Exception:
        logger.exception(
            "Failed to delete relationship %s for ontology %s.", rel_id, ontology_id
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to delete relationship.",
        )
    return StatusResponse(status="ok", message="Relationship deleted.")
