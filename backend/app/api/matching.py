"""Routes for matching our own terms with certified terms.

Suggestions come from OntoDraft; every answer comes from a person.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auto_ontology import _ontology
from app.database import get_db
from app.models.ontology import Ontology
from app.schemas.auto_ontology import Done
from app.schemas.matching import (
    Answer,
    ComparisonOut,
    CoverageOut,
    MatchingOut,
    MergeOut,
    Merges,
    PairOut,
    Pairs,
    PreviewOut,
    RelationshipOut,
    TermOut,
    Undone,
)
from app.services import meaning
from app.services import term_matching as matching
from app.services.graph_service import GraphEdge, GraphNode
from app.services.term_matching import MatchingRefused

router = APIRouter(prefix="/ontologies/{ontology_id}/matching", tags=["matching"])


class _Refusals:
    """Turn what cannot be done into an answer that says why. Nothing is changed then."""

    def __enter__(self) -> None:
        return None

    def __exit__(self, _kind, exc, _trace) -> None:
        if isinstance(exc, MatchingRefused):
            raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc


def _term(node: GraphNode) -> TermOut:
    return TermOut(
        uri=node.uri, label=node.label, node_type=node.node_type,
        description=node.description or "", definition=node.definition, synonyms=node.synonyms,
    )


@router.get("", response_model=MatchingOut, summary="Pairs, merges, and what is covered")
async def get_matching(
    ontology: Ontology = Depends(_ontology),
    session: AsyncSession = Depends(get_db, scope="function"),
) -> MatchingOut:
    found = await matching.load(session, ontology)
    groups = await matching.coverage(session, ontology, found)
    row = await meaning.load_comparison(session, ontology.id)
    running = meaning.is_running(row)
    error = row.error if row else ""
    if row and row.running_since and not running:
        error = "The last comparison stopped before it was done. What it found is listed."
    host, model = meaning.provider()
    own, certified = meaning.to_send(found)
    return MatchingOut(
        pairs=[
            PairOut(
                own=_term(p.own), certified=_term(p.certified), by_name=p.by_name, reason=p.reason,
                answer=p.answer, merged_before=p.merged_before, problem=p.problem,
            )
            for p in found.pairs
        ],
        merges=[
            MergeOut(
                id=m.record.id, term=_term(m.node), own_label=m.record.before["own"]["label"],
                own_uri=m.record.own_uri, exported=m.record.exported, can_undo=m.can_undo,
                not_restored_address=m.record.exported and m.record.kept_uri == m.record.own_uri,
            )
            for m in found.merges
        ],
        coverage=[
            CoverageOut(
                uri=g.node.uri, label=g.node.label, node_type=g.node.node_type,
                where=g.where, documents=g.documents,
            )
            for g in groups
        ],
        comparison=ComparisonOut(
            host=host, model=model, own=len(own), certified=len(certified),
            withheld=len(found.certified) - len(certified), running=running,
            done=row.done if row else 0, total=row.total if row else 0,
            finished_at=row.finished_at if row else None, error=error,
        ),
    )


@router.post("/preview", response_model=list[PreviewOut], summary="What merging would do")
async def preview(
    body: Pairs,
    ontology: Ontology = Depends(_ontology),
    session: AsyncSession = Depends(get_db, scope="function"),
) -> list[PreviewOut]:
    found = await matching.load(session, ontology)
    names = {n.uri: n.label for n in found.graph.nodes}

    def shown(edges: list[GraphEdge]) -> list[RelationshipOut]:
        return [
            RelationshipOut(
                source=names.get(e.source_uri, e.source_uri),
                type=e.label or e.edge_type, target=names.get(e.target_uri, e.target_uri),
            )
            for e in edges
        ]

    previews = []
    with _Refusals():
        plans = matching.plan_all(found, [(p.own, p.certified) for p in body.pairs])
        for pair, plan in zip(body.pairs, plans):
            names[plan.own.uri] = plan.own.label
            names[plan.certified.uri] = plan.certified.label
            # A dropped relationship can be between the two: their own names say which.
            dropped = shown(plan.dropped)
            names[plan.result.uri] = plan.result.label
            previews.append(PreviewOut(
                own=pair.own, certified=pair.certified, hash=plan.hash, result=_term(plan.result),
                replaced_uri=(
                    plan.own.uri if plan.result.uri == plan.certified.uri else plan.certified.uri
                ),
                deprecated=bool(plan.deprecated), new_synonyms=plan.new_synonyms,
                description_from_own=plan.description_from_own, not_kept=plan.not_kept,
                relationships_added=shown(plan.added_edges),
                relationships_dropped=dropped,
            ))
    return previews


@router.post("/merge", response_model=Done, summary="Merge pairs whose preview was seen")
async def merge(
    body: Merges,
    ontology: Ontology = Depends(_ontology),
    session: AsyncSession = Depends(get_db, scope="function"),
) -> Done:
    with _Refusals():
        if len({(p.own, p.certified) for p in body.pairs}) != len(body.pairs):
            raise MatchingRefused("A pair was sent twice.")
        return Done(count=await matching.merge(
            session, ontology, {(p.own, p.certified): p.hash for p in body.pairs}
        ))


@router.post("/answer", response_model=Done, summary="Say that terms are different, or related")
async def answer(
    body: Answer,
    ontology: Ontology = Depends(_ontology),
    session: AsyncSession = Depends(get_db, scope="function"),
) -> Done:
    with _Refusals():
        return Done(count=await matching.answer(
            session, ontology, [(p.own, p.certified) for p in body.pairs], body.answer
        ))


@router.post("/merges/{merge_id}/undo", response_model=Undone, summary="Take a merge apart")
async def undo(
    merge_id: uuid.UUID,
    ontology: Ontology = Depends(_ontology),
    session: AsyncSession = Depends(get_db, scope="function"),
) -> Undone:
    with _Refusals():
        own = await matching.undo(session, ontology, merge_id)
    return Undone(uri=own.uri, label=own.label)


@router.post(
    "/compare", response_model=Done, status_code=status.HTTP_202_ACCEPTED,
    summary="Let the language model suggest pairs",
)
async def compare(
    ontology: Ontology = Depends(_ontology),
    session: AsyncSession = Depends(get_db, scope="function"),
) -> Done:
    with _Refusals():
        await meaning.start(session, ontology)
    await session.commit()  # The worker may start at once.
    from app.tasks.matching import compare_meanings_task

    try:
        compare_meanings_task.delay(str(ontology.id))
    except Exception as exc:
        await meaning.finish(session, ontology.id, "The worker could not be reached.")
        await session.commit()
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "The worker could not be reached."
        ) from exc
    return Done(count=0)
