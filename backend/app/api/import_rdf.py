"""Import an existing RDF/OWL ontology file into the graph."""

from __future__ import annotations

import logging
import os
import uuid

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from rdflib import Graph as RdfGraph
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.ontology import Ontology, OntologyStatus
from app.schemas.common import ImportResult, LeftOutItem
from app.services.graph_service import GraphService
from app.services.import_service import read_ontology, write_ontology

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/ontologies/{ontology_id}", tags=["import"])

# Map file extensions to rdflib parse formats.
_EXT_TO_FORMAT: dict[str, str] = {
    ".ttl": "turtle",
    ".owl": "xml",
    ".rdf": "xml",
    ".jsonld": "json-ld",
    ".json": "json-ld",
}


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


# ---------------------------------------------------------------------------
# Endpoint
# ---------------------------------------------------------------------------


@router.post("/import", response_model=ImportResult)
async def import_rdf(
    ontology_id: uuid.UUID,
    file: UploadFile = File(...),
    session: AsyncSession = Depends(get_db, scope="function"),
) -> ImportResult:
    """Read an RDF file into the ontology graph and say what was left out."""

    ontology = await _get_ontology_or_404(ontology_id, session)

    # --- Detect format from extension ---
    filename = file.filename or ""
    ext = os.path.splitext(filename)[1].lower()
    rdf_format = _EXT_TO_FORMAT.get(ext)
    if rdf_format is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file extension '{ext}'. "
            f"Accepted: {', '.join(sorted(_EXT_TO_FORMAT))}",
        )

    # --- Read file ---
    content = await file.read()
    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Empty file.",
        )

    # --- Parse RDF ---
    g = RdfGraph()
    try:
        g.parse(data=content, format=rdf_format)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Could not parse RDF file: {exc}",
        ) from exc

    if len(g) == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The file contains no RDF triples.",
        )

    # --- Pick out what we keep, and account for the rest ---
    parsed = read_ontology(g)
    if not parsed.nodes and not parsed.deprecated:
        found = "; ".join(f"{item.count} {item.what}" for item in parsed.left_out[:5])
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Nothing was imported: the file has no OWL or RDFS classes, no OWL "
            f"properties and no SKOS concepts. It holds: {found or 'only statements about the ontology itself'}.",
        )

    # --- Write it. An error undoes the whole import. ---
    await GraphService.create_graph(session, ontology_id)
    index = await GraphService.load_index(session, ontology_id)
    counts = await write_ontology(
        session, ontology_id, index, parsed.nodes.values(), parsed.edges, parsed.left_out,
        parsed.deprecated.values(), parsed.replaced,
    )
    ontology.status = OntologyStatus.READY  # type: ignore[assignment]
    await session.commit()

    message = (
        f"Imported {counts.classes} classes, {counts.properties} properties, "
        + (f"{counts.concepts} concepts, " if counts.concepts else "")
        + f"{counts.relationships} relationships."
    )
    if counts.deprecated:
        message += (
            f" {counts.deprecated} deprecated terms are not in the graph. "
            "Exports list them as deprecated."
        )
    if counts.already_there:
        message += f" {counts.already_there} terms were already here and keep their text."
    if parsed.left_out:
        message += " Some of the file was left out."
    logger.info("Ontology %s: %s", ontology_id, message)

    return ImportResult(
        status="ok",
        classes_imported=counts.classes,
        properties_imported=counts.properties,
        concepts_imported=counts.concepts,
        deprecated_terms=counts.deprecated,
        relationships_imported=counts.relationships,
        already_present=counts.already_there,
        left_out=[LeftOutItem(**vars(item)) for item in parsed.left_out],
        message=message,
    )
