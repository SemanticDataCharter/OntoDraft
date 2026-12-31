"""Celery task for end-to-end ontology generation.

Orchestrates document parsing, LLM-based entity/property extraction,
graph construction in Apache AGE, provenance logging, SHACL validation,
and version snapshotting.

Celery workers are synchronous, so this module uses a dedicated sync
SQLAlchemy engine and wraps async operations with ``asyncio.run()``.
"""

from __future__ import annotations

import asyncio
import json
import logging
import traceback
from datetime import datetime, timezone
from uuid import UUID

import redis

from app.config import get_settings
from app.tasks import celery_app

logger = logging.getLogger(__name__)

settings = get_settings()


class DocumentsFailedError(RuntimeError):
    """No document could be read."""


# ---------------------------------------------------------------------------
# Redis helper for broadcasting progress to WebSocket subscribers
# ---------------------------------------------------------------------------

def _publish_progress(
    ontology_id: str,
    stage: str,
    progress: int,
    message: str = "",
) -> None:
    """Publish a progress event via Redis pub/sub.

    The WebSocket layer subscribes to ``ontology:{id}:progress`` channels.
    """
    try:
        r = redis.Redis.from_url(settings.REDIS_URL, decode_responses=True)
        payload = json.dumps(
            {
                "ontology_id": ontology_id,
                "stage": stage,
                "progress": progress,
                "message": message,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            }
        )
        r.publish(f"ontology:{ontology_id}:progress", payload)
        r.close()
    except Exception as exc:
        logger.debug("Failed to publish progress: %s", exc)


# ---------------------------------------------------------------------------
# Main Celery task
# ---------------------------------------------------------------------------

@celery_app.task(
    bind=True,
    name="app.tasks.processing.process_ontology_task",
    max_retries=1,
    acks_late=True,
)
def process_ontology_task(self, ontology_id: str) -> dict:
    """Process all pending documents for an ontology and build the graph.

    Steps:
        1. Set ontology status to ``processing``.
        2. Parse and chunk each pending document.
        3. Extract entities and properties from each chunk via LLM.
        4. Assemble the full ontology via LLM.
        5. Populate the Apache AGE graph.
        6. Log provenance for each LLM interaction.
        7. Run SHACL validation.
        8. Create an initial version snapshot.
        9. Set ontology status to ``ready``.

    On failure, the ontology status is set to ``error`` and the exception
    is logged.

    Args:
        ontology_id: String UUID of the ontology to process.

    Returns:
        Dict with processing summary.
    """
    logger.info("Starting processing for ontology %s", ontology_id)
    _publish_progress(ontology_id, "started", 0, "Processing started")

    try:
        return asyncio.run(_process_or_record_error(ontology_id))
    except Exception as exc:
        logger.error(
            "Processing failed for ontology %s: %s\n%s",
            ontology_id,
            exc,
            traceback.format_exc(),
        )
        _publish_progress(ontology_id, "error", 0, str(exc))
        raise


async def _process_or_record_error(ontology_id: str) -> dict:
    """Process the documents. A failure is recorded before it is raised.

    Both happen in one event loop, and the connections are closed with it:
    a connection cannot be used from the loop of a later task.
    """
    from app.database import async_engine

    try:
        return await _process_ontology_async(ontology_id)
    except Exception as exc:
        await _set_ontology_error(ontology_id, str(exc))
        raise
    finally:
        await async_engine.dispose()


async def _process_ontology_async(ontology_id: str) -> dict:
    """Async implementation of the processing pipeline."""
    from sqlalchemy import select

    from app.database import async_session_factory
    from app.models.ontology import ConceptProvenance, Document, Ontology
    from app.services.document_service import chunk_text, parse_document
    from app.services.graph_service import GraphService
    from app.services.llm_service import LLMClient
    from app.services.ontology_service import create_version
    from app.services.term_matching import record_documents
    from app.services.validation_service import validate_ontology

    oid = UUID(ontology_id)
    llm = LLMClient()

    try:
        async with async_session_factory() as session:
            # -------------------------------------------------------
            # 1. Set status to "processing"
            # -------------------------------------------------------
            result = await session.execute(
                select(Ontology).where(Ontology.id == oid)
            )
            ontology = result.scalar_one_or_none()
            if ontology is None:
                raise ValueError(f"Ontology {ontology_id} not found")

            # Capture read-only attributes into locals before any
            # rollback / refresh cycle can expire the ORM object.
            ont_description = ontology.description or ""
            ont_namespace_uri = ontology.namespace_uri

            ontology.status = "processing"
            await session.commit()

            _publish_progress(ontology_id, "processing", 5, "Loading documents")

            # -------------------------------------------------------
            # 2. Gather new documents, and those that failed before
            # -------------------------------------------------------
            doc_result = await session.execute(
                select(Document).where(
                    Document.ontology_id == oid,
                    Document.status.in_(["pending", "error"]),
                )
            )
            documents = list(doc_result.scalars().all())

            if not documents:
                logger.warning("No pending documents for ontology %s", ontology_id)

            # Snapshot read-only document attributes into plain dicts so
            # that a session rollback (which expires every ORM object)
            # cannot trigger a lazy-load / MissingGreenlet error.
            doc_snapshots = [
                {
                    "id": d.id,
                    "filename": d.filename,
                    "file_path": d.file_path,
                    "content_type": d.content_type,
                }
                for d in documents
            ]

            found: list[tuple[UUID, str, dict]] = []  # document, kind, what the model took from it
            all_entities: list[dict] = []
            all_properties: list[dict] = []
            read_documents: list[UUID] = []
            failures: list[str] = []
            total_docs = len(doc_snapshots) if doc_snapshots else 1

            # -------------------------------------------------------
            # 3. Parse, chunk, and extract from each document
            # -------------------------------------------------------
            for doc_idx, doc_info in enumerate(doc_snapshots):
                doc_progress_base = 10 + (doc_idx / total_docs) * 60

                _publish_progress(
                    ontology_id,
                    "parsing",
                    doc_progress_base,
                    f"Parsing document: {doc_info['filename']}",
                )

                try:
                    # 3a. Parse document text
                    text = parse_document(doc_info["file_path"], doc_info["content_type"])

                    if not text.strip():
                        raise ValueError("No text found. A scanned document needs OCR first.")

                    # 3b. Chunk text
                    chunks = chunk_text(text, chunk_size=settings.CHUNK_SIZE, overlap=200)

                    _publish_progress(
                        ontology_id,
                        "extracting",
                        doc_progress_base + 10,
                        f"Extracting from {len(chunks)} chunks ({doc_info['filename']})",
                    )

                    # 3c. Extract entities from each chunk
                    doc_entities: list[dict] = []
                    for chunk_idx, chunk in enumerate(chunks):
                        chunk_entities = await llm.extract_entities(
                            text=chunk,
                            domain_context=ont_description,
                        )
                        doc_entities.extend(chunk_entities)

                        # Log provenance
                        for entity in chunk_entities:
                            provenance = ConceptProvenance(
                                ontology_id=oid,
                                concept_uri=entity.get("uri", ""),
                                document_id=doc_info["id"],
                                prompt_text=f"extract_entities chunk {chunk_idx + 1}/{len(chunks)}",
                                response_text=entity,
                                extracted_data=entity,
                            )
                            session.add(provenance)

                    # 3d. Extract properties
                    doc_properties: list[dict] = []
                    if doc_entities:
                        for chunk_idx, chunk in enumerate(chunks):
                            chunk_properties = await llm.extract_properties(
                                text=chunk,
                                entities=doc_entities,
                            )
                            doc_properties.extend(chunk_properties)

                            # Log provenance for properties
                            for prop in chunk_properties:
                                provenance = ConceptProvenance(
                                    ontology_id=oid,
                                    concept_uri=prop.get("uri", ""),
                                    document_id=doc_info["id"],
                                    prompt_text=f"extract_properties chunk {chunk_idx + 1}/{len(chunks)}",
                                    response_text=prop,
                                    extracted_data=prop,
                                )
                                session.add(provenance)

                    all_entities.extend(doc_entities)
                    all_properties.extend(doc_properties)
                    found.extend((doc_info["id"], "class", e) for e in doc_entities)
                    found.extend((doc_info["id"], "property", p) for p in doc_properties)

                    # The document counts as processed once its terms are in
                    # the graph, so a later failure can be tried again.
                    read_documents.append(doc_info["id"])
                    await session.commit()

                except Exception as doc_exc:
                    logger.error(
                        "Error processing document %s: %s",
                        doc_info["filename"],
                        doc_exc,
                        exc_info=True,
                    )
                    failures.append(f"{doc_info['filename']}: {doc_exc}")
                    # Rollback first — the transaction may be poisoned by a
                    # SQL error, which would make a bare commit() fail with
                    # InFailedSQLTransactionError.
                    try:
                        await session.rollback()
                        doc_obj = await session.get(Document, doc_info["id"])
                        if doc_obj:
                            doc_obj.status = "error"
                            doc_obj.error_message = str(doc_exc)[:1000]
                            await session.commit()
                    except Exception:
                        logger.warning(
                            "Failed to persist error status for document %s",
                            doc_info["filename"],
                            exc_info=True,
                        )

            if failures and not read_documents:
                raise DocumentsFailedError("; ".join(failures))

            # -------------------------------------------------------
            # 4. Assemble full ontology via LLM
            # -------------------------------------------------------
            _publish_progress(
                ontology_id, "assembling", 75, "Assembling ontology"
            )

            existing_classes = await GraphService.get_class_uris(session, oid)
            assembled: dict = {}
            if all_entities:
                assembled = await llm.assemble_ontology(
                    entities=all_entities,
                    properties=all_properties,
                    existing_classes=existing_classes,
                )

            # Log assembly provenance
            assembly_provenance = ConceptProvenance(
                ontology_id=oid,
                concept_uri="_assembly",
                document_id=doc_snapshots[0]["id"] if doc_snapshots else None,
                prompt_text="assemble_ontology",
                response_text=assembled,
                extracted_data=assembled,
            )
            session.add(assembly_provenance)

            # -------------------------------------------------------
            # 5. Build graph in AGE
            # -------------------------------------------------------
            _publish_progress(
                ontology_id, "building_graph", 85, "Building knowledge graph"
            )

            # Ensure graph exists
            try:
                await GraphService.create_graph(session, oid)
            except Exception:
                pass  # Graph may already exist

            built = await GraphService.build_from_llm_output(
                session, oid, assembled, ont_namespace_uri,
            )
            await record_documents(session, oid, ont_namespace_uri, found, built.addresses)
            for document_id in read_documents:
                document = await session.get(Document, document_id)
                if document:
                    document.status = "processed"
                    document.error_message = None
            await session.commit()

            # -------------------------------------------------------
            # 6. Run SHACL validation
            # -------------------------------------------------------
            _publish_progress(
                ontology_id, "validating", 92, "Running SHACL validation"
            )

            validation_result = await validate_ontology(
                session, oid, namespace_uri=ont_namespace_uri,
            )

            if not validation_result.conforms:
                logger.warning(
                    "Ontology %s has %d SHACL violations",
                    ontology_id,
                    len(validation_result.violations),
                )

            # -------------------------------------------------------
            # 7. Create initial version snapshot
            # -------------------------------------------------------
            _publish_progress(
                ontology_id, "snapshot", 96, "Creating version snapshot"
            )

            await create_version(
                session, oid, description="Initial generated version",
            )

            # -------------------------------------------------------
            # 8. Set status to "ready"
            # -------------------------------------------------------
            ontology = await session.get(Ontology, oid)
            ontology.status = "ready"
            await session.commit()

            _publish_progress(
                ontology_id, "complete", 100,
                f"Processing complete: {built.created} new terms, "
                f"{built.already_there} already there"
                + (f", {len(built.skipped)} left out" if built.skipped else "")
                + (f". Failed documents: {'; '.join(failures)}" if failures else ""),
            )

            logger.info("Ontology %s processing complete", ontology_id)

            return {
                "ontology_id": ontology_id,
                "status": "ready",
                "entities_extracted": len(all_entities),
                "properties_extracted": len(all_properties),
                "classes_assembled": len(assembled.get("classes", [])),
                "terms_created": built.created,
                "terms_already_there": built.already_there,
                "left_out": built.skipped,
                "failed_documents": failures,
                "validation_conforms": validation_result.conforms,
                "violations": len(validation_result.violations),
            }
    finally:
        await llm.close()


async def _set_ontology_error(ontology_id: str, error_message: str) -> None:
    """Set the ontology to error, and its unprocessed documents with it."""
    from sqlalchemy import select, update

    from app.database import async_session_factory
    from app.models.ontology import Document, Ontology

    oid = UUID(ontology_id)
    async with async_session_factory() as session:
        await session.execute(
            update(Document)
            .where(Document.ontology_id == oid, Document.status == "pending")
            .values(status="error", error_message=error_message[:1000])
        )
        result = await session.execute(
            select(Ontology).where(Ontology.id == oid)
        )
        ontology = result.scalar_one_or_none()
        if ontology:
            ontology.status = "error"
        await session.commit()
