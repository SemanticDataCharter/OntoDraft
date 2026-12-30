"""Celery task that compares terms by meaning."""

from __future__ import annotations

import asyncio
import logging
from uuid import UUID

from app.models.ontology import Ontology
from app.services import meaning
from app.services.llm_service import LLMClient, LLMError
from app.services.term_matching import load
from app.tasks import celery_app

logger = logging.getLogger(__name__)


# Acknowledged at once: a worker that stops must not send, and pay for, all of it again.
@celery_app.task(name="app.tasks.matching.compare_meanings_task", acks_late=False)
def compare_meanings_task(ontology_id: str) -> dict:
    return asyncio.run(_run(UUID(ontology_id)))


async def _run(ontology_id: UUID) -> dict:
    from app.database import async_engine, async_session_factory

    try:
        return await compare(ontology_id, async_session_factory)
    finally:
        await async_engine.dispose()


async def compare(ontology_id: UUID, sessions, make_client=LLMClient) -> dict:
    """Ask group by group, and keep what each group gives before the next."""
    llm = None
    suggested = 0
    try:
        async with sessions() as session:
            matching = await load(session, await session.get(Ontology, ontology_id))
            work = meaning.groups(*meaning.to_send(matching))
            await meaning.note_progress(session, ontology_id, 0, len(work))
            await session.commit()
        llm = make_client()
        for done, (own, certified) in enumerate(work, 1):
            found = await meaning.ask(llm, own, certified)
            async with sessions() as session:
                ontology = await session.get(Ontology, ontology_id)
                suggested += await meaning.store(session, ontology, found)
                await meaning.note_progress(session, ontology_id, done, len(work))
                await session.commit()
        async with sessions() as session:
            await meaning.finish(session, ontology_id)
            await session.commit()
    except Exception as exc:
        known = isinstance(exc, (LLMError, ValueError))
        message = str(exc) if known else f"The comparison failed ({type(exc).__name__})."
        logger.error("Comparing by meaning for %s failed: %s", ontology_id, message)
        async with sessions() as session:
            await meaning.finish(session, ontology_id, message)
            await session.commit()
        return {"status": "error"}
    finally:
        if llm is not None:
            await llm.close()
    return {"status": "ok", "suggested": suggested}
