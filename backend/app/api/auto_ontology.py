"""Routes for terms from Auto Ontology.

The address of the deployment and its token are in the settings file, and no
route changes them or gives the token.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import get_db
from app.models.ontology import Ontology, OntologyStatus
from app.schemas.auto_ontology import (
    AutoOntologyItemOut,
    AutoOntologyStatus,
    Done,
    Hashes,
    ItemIds,
    MatchOut,
    MatchRequest,
    ReadRequest,
    RegistryOut,
    TextOut,
)
from app.services import auto_ontology_import as importer
from app.services.auto_ontology import (
    AutoOntologyClient,
    AutoOntologyError,
    configuration_problem,
    origin,
)
from app.services.auto_ontology_import import ImportRefused
from app.services.graph_service import GraphService

router = APIRouter(prefix="/ontologies/{ontology_id}/auto-ontology", tags=["auto-ontology"])

MAX_REGISTRY_BYTES = 20 * 1024 * 1024


async def _ontology(
    ontology_id: uuid.UUID, session: AsyncSession = Depends(get_db, scope="function")
) -> Ontology:
    ontology = await session.get(Ontology, ontology_id)
    if ontology is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Ontology {ontology_id} not found.")
    return ontology


async def _client() -> AsyncIterator[AutoOntologyClient]:
    try:
        client = AutoOntologyClient(get_settings())
    except AutoOntologyError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    async with client:
        yield client


class _Refusals:
    """Turn what cannot be done into an answer that says why. Nothing is changed then."""

    def __enter__(self) -> None:
        return None

    def __exit__(self, _kind, exc, _trace) -> None:
        if isinstance(exc, ImportRefused):
            raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
        if isinstance(exc, AutoOntologyError):
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc


@router.get("", response_model=AutoOntologyStatus, summary="What was read, and what to decide")
async def get_status(
    ontology: Ontology = Depends(_ontology),
    session: AsyncSession = Depends(get_db, scope="function"),
) -> AutoOntologyStatus:
    settings = get_settings()
    source = await importer.load_source(session, ontology.id)
    view = await importer.overview(session, ontology.id)
    column_map = importer.column_map(view)
    reading = importer.is_reading(source)
    error = source.error if source else ""
    if source and source.reading_since and not reading:
        error = "The last reading stopped before it was done. Read it again."

    def place(columns: list | None) -> list[str]:
        return [
            ".".join(filter(None, (c["database"], c["schema"], c["table"], c["column"])))
            for c in columns or []
        ]

    return AutoOntologyStatus(
        problem=configuration_problem(settings),
        deployment=origin(settings),
        stated_version=source.stated_version if source else "",
        read_at=source.read_at if source else None,
        reading=reading,
        read_done=source.read_done if source else 0,
        read_total=source.read_total if source else 0,
        error=error,
        warnings=(source.warnings or []) if source else [],
        items=[
            AutoOntologyItemOut(
                id=v.item.id, kind=v.item.kind, parent_id=v.item.parent_id, state=v.state,
                name=v.item.name, definition=v.item.definition,
                text_withheld=v.item.text_withheld, text_hash=v.item.text_hash,
                blocked=v.item.blocked or [], holds=v.item.holds or [],
                pii_columns=v.item.pii_columns or [],
                columns=place(v.item.columns) if v.item.kind == "column" else [],
                tables=place(v.item.tables), uri=v.item.uri,
                label_here=v.label, definition_here=v.definition, same_name=v.same_name,
            )
            for v in view.views.values()
        ],
        matches=[
            MatchOut(
                old_id=m.old.id, new_id=m.new.id if m.new else None, by_column=m.by_column,
                detached=m.old.detached,
            )
            for m in view.matches
        ],
        waiting=len(view.waiting),
        map_columns=len(column_map.rows),
        map_not_exported=column_map.not_exported,
    )


@router.post("/read", response_model=Done, status_code=status.HTTP_202_ACCEPTED, summary="Read it")
async def read(
    body: ReadRequest,
    ontology: Ontology = Depends(_ontology),
    session: AsyncSession = Depends(get_db, scope="function"),
) -> Done:
    if problem := configuration_problem(get_settings()):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, problem)
    with _Refusals():
        await importer.start_reading(session, ontology.id, body.version)
    await session.commit()  # The worker may start at once.
    from app.tasks.auto_ontology import read_auto_ontology_task

    try:
        read_auto_ontology_task.delay(str(ontology.id))
    except Exception as exc:
        await importer.note_failure(session, ontology.id, "The worker could not be reached.")
        await session.commit()
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "The worker could not be reached."
        ) from exc
    return Done(count=0)


@router.post("/texts", response_model=list[TextOut], summary="Texts that a person has to see first")
async def texts(
    body: ItemIds,
    ontology: Ontology = Depends(_ontology),
    client: AutoOntologyClient = Depends(_client),
    session: AsyncSession = Depends(get_db, scope="function"),
) -> list[TextOut]:
    rows = {i.id: i for i in await importer.load_items(session, ontology.id)}
    if any(i not in rows for i in body.ids):
        raise HTTPException(status.HTTP_409_CONFLICT, "The list has changed. Load it again.")
    with _Refusals():
        found = await importer.fetch_texts(client, [rows[i] for i in body.ids], rows)
    return [TextOut(id=i, **found[i]) for i in body.ids]


@router.post("/confirm", response_model=Done, summary="Say that these texts may come in")
async def confirm(
    body: Hashes,
    ontology: Ontology = Depends(_ontology),
    client: AutoOntologyClient = Depends(_client),
    session: AsyncSession = Depends(get_db, scope="function"),
) -> Done:
    with _Refusals():
        return Done(count=await importer.confirm(session, ontology.id, client, body.items))


@router.post("/add", response_model=Done, summary="Add terms to the ontology")
async def add(
    body: ItemIds,
    ontology: Ontology = Depends(_ontology),
    session: AsyncSession = Depends(get_db, scope="function"),
) -> Done:
    await GraphService.create_graph(session, ontology.id)
    with _Refusals():
        count = await importer.add(session, ontology, body.ids)
    if ontology.status == OntologyStatus.DRAFT:
        ontology.status = OntologyStatus.READY
    return Done(count=count)


@router.post("/accept", response_model=Done, summary="Take over changed texts")
async def accept(
    body: Hashes,
    ontology: Ontology = Depends(_ontology),
    session: AsyncSession = Depends(get_db, scope="function"),
) -> Done:
    with _Refusals():
        return Done(count=await importer.accept(session, ontology.id, body.items))


@router.post("/match", response_model=Done, summary="Say what replaced terms that are gone")
async def match(
    body: MatchRequest,
    ontology: Ontology = Depends(_ontology),
    session: AsyncSession = Depends(get_db, scope="function"),
) -> Done:
    with _Refusals():
        return Done(
            count=await importer.match(session, ontology.id, body.replaced_by, body.keep)
        )


@router.post("/registry", response_model=RegistryOut, summary="Keep addresses from SDC_Agents")
async def registry(
    file: UploadFile = File(...),
    ontology: Ontology = Depends(_ontology),
    session: AsyncSession = Depends(get_db, scope="function"),
) -> RegistryOut:
    content = await file.read(MAX_REGISTRY_BYTES + 1)
    if len(content) > MAX_REGISTRY_BYTES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The file is too large.")
    with _Refusals():
        result = await importer.import_registry(session, ontology, content)
    return RegistryOut(**vars(result))


@router.get("/column-map", summary="Which term each column means, as CSV")
async def column_map(
    ontology: Ontology = Depends(_ontology),
    session: AsyncSession = Depends(get_db, scope="function"),
) -> Response:
    found = importer.column_map(await importer.overview(session, ontology.id))
    return Response(
        content=importer.as_csv(found),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="PRIVATE_column_map_{ontology.id}.csv"',
            "Cache-Control": "no-store",
        },
    )
