"""Terms are never lost or doubled, checked on a real Apache AGE database.

Set ONTODRAFT_TEST_DATABASE_URL to an empty database to run these, for example
postgresql+asyncpg://ontodraft:ontodraft@localhost:5432/ontodraft. They are
skipped without it: SQLite, which the other tests use, has no graph.
"""

from __future__ import annotations

import os
import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from rdflib import Graph
from rdflib.compare import isomorphic
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.database import get_db
from app.main import app
from app.models.base import Base
from app.models.ontology import Ontology, OntologyVersion
from app.models.user import User
from app.services.export_service import export_ontology
from app.services.graph_service import GraphService
from app.services.ontology_service import create_version, rollback_version

URL = os.environ.get("ONTODRAFT_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="ONTODRAFT_TEST_DATABASE_URL is not set")

NS = "https://data.test/pumps#"
PUMPS = {
    "classes": [
        # The child comes before its parent.
        {"uri": "Pump", "label": "Pump", "description": "Moves a fluid.", "parent": "Machine"},
        {"uri": "Machine", "label": "Machine", "description": ""},
    ],
    "properties": [
        {"uri": "flowRate", "label": "flow rate", "domain": "Pump", "range": "xsd:float"},
        {"uri": "drives", "label": "drives", "domain": "Machine", "range": "Pump"},
    ],
    "relationships": [{"source_uri": "Pump", "target_uri": "Machine", "type": "feeds"}],
}


@pytest_asyncio.fixture()
async def db():
    engine = create_async_engine(URL, poolclass=NullPool)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS age"))
    async with AsyncSession(engine, expire_on_commit=False) as session:
        if not await session.scalar(select(User).where(User.email == User.DEFAULT_EMAIL)):
            session.add(User(email=User.DEFAULT_EMAIL, display_name=User.DEFAULT_DISPLAY_NAME))
            await session.commit()
        yield session
    await engine.dispose()


@pytest_asyncio.fixture()
async def ontology_id(db):
    user = User(email=f"{uuid.uuid4()}@example.org", display_name="Test")
    db.add(user)
    await db.flush()
    ontology = Ontology(user_id=user.id, name="Pumps", namespace_uri=NS)
    db.add(ontology)
    await db.flush()
    await GraphService.create_graph(db, ontology.id)
    await db.commit()
    return ontology.id


@pytest_asyncio.fixture()
async def client(db):
    async def _get_db():
        try:
            yield db
            await db.commit()
        except Exception:
            await db.rollback()
            raise

    app.dependency_overrides[get_db] = _get_db
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()


async def contents(db, ontology_id):
    graph = await GraphService.get_graph(db, ontology_id)
    nodes = {n.uri.removeprefix(NS): n for n in graph.nodes}
    assert len(nodes) == len(graph.nodes), "two nodes have one address"
    edges = [
        (e.source_uri.removeprefix(NS), e.edge_type, e.target_uri.removeprefix(NS))
        for e in graph.edges
    ]
    assert len(set(edges)) == len(edges), "a relationship is there twice"
    return nodes, set(edges)


async def test_the_same_documents_twice(db, ontology_id):
    first = await GraphService.build_from_llm_output(db, ontology_id, PUMPS, NS)
    before = await contents(db, ontology_id)
    second = await GraphService.build_from_llm_output(db, ontology_id, PUMPS, NS)

    assert (first.created, first.relationships, first.skipped) == (4, 5, [])
    assert (second.created, second.already_there, second.relationships) == (0, 4, 0)
    assert await contents(db, ontology_id) == before
    assert ("Pump", "SUBCLASS_OF", "Machine") in before[1]


async def test_text_is_completed_but_never_replaced(db, ontology_id):
    await GraphService.build_from_llm_output(db, ontology_id, PUMPS, NS)
    await GraphService.update_class(db, ontology_id, NS + "Pump", label="Water pump", description="")
    later = {"classes": [
        {"uri": NS + "Pump", "label": "PUMP", "description": "Other text"},
        {"uri": "Machine", "label": "MACHINE", "description": "Does work."},
    ]}
    await GraphService.build_from_llm_output(db, ontology_id, later, NS)

    nodes, _ = await contents(db, ontology_id)
    assert (nodes["Pump"].label, nodes["Pump"].description) == ("Water pump", "")
    assert (nodes["Machine"].label, nodes["Machine"].description) == ("Machine", "Does work.")


async def test_later_documents_can_use_earlier_terms(db, ontology_id):
    await GraphService.build_from_llm_output(db, ontology_id, PUMPS, NS)
    result = await GraphService.build_from_llm_output(
        db, ontology_id,
        {"properties": [{"uri": "serial", "label": "serial", "domain": "Pump", "range": "xsd:string"}]},
        NS,
    )
    assert result.skipped == []
    assert ("serial", "DOMAIN", "Pump") in (await contents(db, ontology_id))[1]


async def test_what_cannot_be_added_is_named(db, ontology_id):
    result = await GraphService.build_from_llm_output(
        db, ontology_id,
        {
            "classes": [{"uri": "Pump", "label": "Pump", "parent": "Nowhere"}],
            "properties": [{"uri": "Pump", "label": "Pump", "domain": "Pump", "range": "Pump"}],
        },
        NS,
    )
    assert result.created == 1
    assert len(result.skipped) == 2


@pytest.mark.parametrize(
    "value",
    ["costs $$5$$ to run", "the $uri and $label", "it's \\ a :name\n[:RANGE] \"x\" 100%", "é 水 🙂"],
)
async def test_any_text_is_stored_as_written(db, ontology_id, value):
    await GraphService.add_class(db, ontology_id, NS + "X", label="X", description=value)
    nodes, _ = await contents(db, ontology_id)
    assert nodes["X"].description == value


async def test_restoring_a_version_brings_everything_back(db, ontology_id):
    await GraphService.build_from_llm_output(db, ontology_id, PUMPS, NS)
    before = await contents(db, ontology_id)
    turtle = await export_ontology(db, ontology_id, "ttl", NS)
    version = await create_version(db, ontology_id)
    await GraphService.delete_class(db, ontology_id, NS + "Pump")

    await rollback_version(db, ontology_id, version.id)

    assert await contents(db, ontology_id) == before
    restored = await export_ontology(db, ontology_id, "ttl", NS)
    assert isomorphic(Graph().parse(data=turtle), Graph().parse(data=restored))


async def test_restoring_a_jsonld_version(db, ontology_id):
    """Earlier versions stored JSON-LD, which is a list."""
    import json

    await GraphService.build_from_llm_output(db, ontology_id, PUMPS, NS)
    snapshot = json.loads(await export_ontology(db, ontology_id, "jsonld", NS))
    assert isinstance(snapshot, list)
    version = OntologyVersion(ontology_id=ontology_id, version_number=1, snapshot_jsonld=snapshot)
    db.add(version)
    await db.commit()

    await rollback_version(db, ontology_id, version.id)
    nodes, edges = await contents(db, ontology_id)
    assert {"Pump", "Machine", "flowRate", "drives"} <= set(nodes)
    assert ("Pump", "SUBCLASS_OF", "Machine") in edges


async def test_a_version_with_no_terms_changes_nothing(db, ontology_id):
    version = OntologyVersion(
        ontology_id=ontology_id, version_number=1, snapshot_jsonld={"nodes": [], "edges": []}
    )
    db.add(version)
    await db.commit()
    await GraphService.build_from_llm_output(db, ontology_id, PUMPS, NS)
    with pytest.raises(ValueError):
        await rollback_version(db, ontology_id, version.id)
    assert len((await contents(db, ontology_id))[0]) == 4


async def test_export_then_import_gives_the_same_ontology(db, ontology_id, client):
    await GraphService.build_from_llm_output(db, ontology_id, PUMPS, NS)
    turtle = await export_ontology(db, ontology_id, "ttl", NS)
    created = await client.post("/api/ontologies", json={"name": "Copy", "namespace_uri": NS})
    copy = created.json()["id"]

    answer = await client.post(f"/api/ontologies/{copy}/import", files={"file": ("p.ttl", turtle)})
    assert answer.status_code == 200, answer.text
    assert answer.json()["left_out"] == []
    again = await export_ontology(db, uuid.UUID(copy), "ttl", NS)
    assert isomorphic(Graph().parse(data=turtle), Graph().parse(data=again))

    repeated = await client.post(f"/api/ontologies/{copy}/import", files={"file": ("p.ttl", turtle)})
    assert repeated.json()["classes_imported"] == 0
    assert repeated.json()["already_present"] > 0
    await contents(db, uuid.UUID(copy))


async def test_an_import_that_reads_nothing_is_an_error(ontology_id, client):
    skos = b"<https://d.test/a> a <http://www.w3.org/2004/02/skos/core#Concept> ."
    answer = await client.post(f"/api/ontologies/{ontology_id}/import", files={"file": ("a.ttl", skos)})
    assert answer.status_code == 400
    assert "1 skos:Concept terms" in answer.json()["message"]


async def test_the_editor_cannot_double_a_term_or_a_relationship(ontology_id, client):
    base = f"/api/ontologies/{ontology_id}"
    assert (await client.post(f"{base}/classes", json={"uri": "Pump", "label": "Pump"})).json()["uri"] == NS + "Pump"
    again = await client.post(f"{base}/classes", json={"uri": NS + "Pump", "label": "Other"})
    assert again.status_code == 409
    await client.post(f"{base}/classes", json={"uri": "Valve", "label": "Valve"})
    edge = {"source_uri": NS + "Pump", "target_uri": NS + "Valve", "relationship_type": "RELATED_TO"}
    assert (await client.post(f"{base}/relationships", json=edge)).status_code == 201
    assert (await client.post(f"{base}/relationships", json=edge)).status_code == 409
    edge["target_uri"] = NS + "Nowhere"
    assert (await client.post(f"{base}/relationships", json=edge)).status_code == 400
