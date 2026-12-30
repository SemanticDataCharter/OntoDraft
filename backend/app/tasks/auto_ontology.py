"""Celery task that reads Auto Ontology.

It takes about three requests for each term, so it does not run in a web request.
"""

from __future__ import annotations

import asyncio
import logging
from uuid import UUID

from app.config import get_settings
from app.services import auto_ontology_import as importer
from app.services.auto_ontology import (
    AutoOntologyClient,
    AutoOntologyError,
    origin,
    read_everything,
)
from app.tasks import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="app.tasks.auto_ontology.read_auto_ontology_task", acks_late=True)
def read_auto_ontology_task(ontology_id: str) -> dict:
    """Read every term, and keep what a person has to decide on."""
    return asyncio.run(_run(UUID(ontology_id)))


async def _run(ontology_id: UUID) -> dict:
    from app.database import async_engine, async_session_factory

    try:
        return await read(ontology_id, async_session_factory)
    finally:
        await async_engine.dispose()


async def read(ontology_id: UUID, sessions, transport=None) -> dict:
    """Read, and store everything at once. A failure leaves the last reading as it was."""

    async def progress(done: int, total: int) -> None:
        async with sessions() as session:
            await importer.note_progress(session, ontology_id, done, total)
            await session.commit()

    settings = get_settings()
    try:
        async with AutoOntologyClient(settings, transport=transport) as client:
            reading = await read_everything(client, progress)
        async with sessions() as session:
            await importer.store_reading(session, ontology_id, reading, origin(settings))
            await session.commit()
    except Exception as exc:
        # The text of another error could hold something from the database.
        known = isinstance(exc, (AutoOntologyError, importer.ImportRefused))
        message = str(exc) if known else f"The reading failed ({type(exc).__name__})."
        logger.error("Reading Auto Ontology for %s failed: %s", ontology_id, message)
        async with sessions() as session:
            await importer.note_failure(session, ontology_id, message)
            await session.commit()
        return {"status": "error"}
    return {"status": "ok", "terms": len(reading.terms)}
