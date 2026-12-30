"""Terms are never lost or doubled, checked on a real Apache AGE database.

Set ONTODRAFT_TEST_DATABASE_URL to an empty database to run these, for example
postgresql+asyncpg://ontodraft:ontodraft@localhost:5432/ontodraft. They are
skipped without it: SQLite, which the other tests use, has no graph.
"""

from __future__ import annotations

import asyncio
import os
import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from rdflib import Graph
from rdflib.compare import isomorphic
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.database import get_db
from app.main import app
from app.models.base import Base
from app.models.ontology import Ontology, OntologyVersion
from app.models.user import User
from app.services.export_service import export_ontology
from app.services.graph_service import GraphNode, GraphService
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
    await GraphService.update_term(db, ontology_id, NS + "Pump", label="Water pump", description="")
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
            "properties": [{"uri": "Pump", "label": "Pump", "domain": "Pump", "range": "Nowhere"}],
        },
        NS,
    )
    assert result.created == 2  # The property gets an address of its own.
    assert len(result.skipped) == 2


@pytest.mark.parametrize(
    "value",
    ["costs $$5$$ to run", "the $uri and $label", "it's \\ a :name\n[:RANGE] \"x\" 100%", "é 水 🙂"],
)
async def test_any_text_is_stored_as_written(db, ontology_id, value):
    await GraphService.add_term(
        db, ontology_id, NS, GraphNode(uri=NS + "X", label="X", description=value)
    )
    nodes, _ = await contents(db, ontology_id)
    assert nodes["X"].description == value


async def test_restoring_a_version_brings_everything_back(db, ontology_id):
    await GraphService.build_from_llm_output(db, ontology_id, PUMPS, NS)
    before = await contents(db, ontology_id)
    turtle = await export_ontology(db, ontology_id, "ttl", NS)
    version = await create_version(db, ontology_id)
    await GraphService.delete_term(db, ontology_id, NS + "Pump")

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
    skos = b"<https://d.test/a> a <http://www.w3.org/2004/02/skos/core#ConceptScheme> ."
    answer = await client.post(f"/api/ontologies/{ontology_id}/import", files={"file": ("a.ttl", skos)})
    assert answer.status_code == 400
    assert "1 skos:ConceptScheme terms" in answer.json()["message"]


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


# ---------------------------------------------------------------------------
# Processing documents
# ---------------------------------------------------------------------------


class FakeModel:
    """Finds a pump in every document, and fails where it is told to."""

    fail_on = ""
    fail_assembly = False
    assembled = 0

    async def extract_entities(self, text, domain_context=""):
        if FakeModel.fail_on and FakeModel.fail_on in text:
            raise RuntimeError("quota used up")
        return [{"uri": "Pump", "label": "Pump", "description": "Moves a fluid."}]

    async def extract_properties(self, text, entities):
        return []

    async def assemble_ontology(self, entities, properties, existing_classes=None):
        FakeModel.assembled += 1
        if FakeModel.fail_assembly:
            raise RuntimeError("assembly failed")
        return {"classes": entities, "properties": [], "relationships": []}

    async def close(self):
        pass


@pytest_asyncio.fixture()
async def process(db, ontology_id, monkeypatch, tmp_path):
    from app.models.ontology import Document
    from app.tasks import processing

    # The task runs in its own thread and event loop, as in the worker.
    engine = create_async_engine(URL)
    monkeypatch.setattr("app.database.async_engine", engine)
    monkeypatch.setattr(
        "app.database.async_session_factory", async_sessionmaker(engine, expire_on_commit=False)
    )
    monkeypatch.setattr("app.services.llm_service.LLMClient", FakeModel)
    monkeypatch.setattr(processing, "_publish_progress", lambda *a: None)
    monkeypatch.setattr(FakeModel, "fail_on", "")
    monkeypatch.setattr(FakeModel, "fail_assembly", False)

    async def run(**texts):
        for name, content in texts.items():
            path = tmp_path / f"{name}.txt"
            path.write_text(content)
            db.add(Document(
                ontology_id=ontology_id, filename=path.name, content_type="text/plain",
                file_path=str(path), file_size=len(content), status="pending",
            ))
        await db.commit()
        await asyncio.to_thread(
            processing.process_ontology_task.apply, args=[str(ontology_id)]
        )
        rows = await db.execute(
            select(Document.filename, Document.status, Document.error_message)
            .where(Document.ontology_id == ontology_id).order_by(Document.filename)
        )
        status = await db.scalar(select(Ontology.status).where(Ontology.id == ontology_id))
        return status, [tuple(r) for r in rows]

    return run


async def test_a_failed_document_is_an_error_and_can_be_tried_again(process, db, ontology_id):
    FakeModel.fail_on = "pump"
    assert await process(a="a pump") == ("error", [("a.txt", "error", "quota used up")])
    assert (await contents(db, ontology_id))[0] == {}

    FakeModel.fail_on = ""
    assert await process() == ("ready", [("a.txt", "processed", None)])
    assert "Pump" in (await contents(db, ontology_id))[0]


async def test_one_failed_document_does_not_stop_the_others(process, db, ontology_id):
    FakeModel.fail_on = "bad"
    status, documents = await process(a="a pump", b="a bad pump")
    assert status == "ready"
    assert documents == [("a.txt", "processed", None), ("b.txt", "error", "quota used up")]
    assert "Pump" in (await contents(db, ontology_id))[0]


async def test_a_failed_assembly_can_be_tried_again(process, db, ontology_id):
    FakeModel.fail_assembly = True
    assert await process(a="a pump") == ("error", [("a.txt", "error", "assembly failed")])
    FakeModel.fail_assembly = False
    assert await process() == ("ready", [("a.txt", "processed", None)])
    assert "Pump" in (await contents(db, ontology_id))[0]


async def test_a_document_without_text_says_so(process):
    status, documents = await process(a="  \n ")
    assert status == "error"
    assert "OCR" in documents[0][2]


async def test_abbreviations_become_synonyms_and_are_kept_everywhere(db, ontology_id, client):
    bnp = {"uri": "Bnp", "label": "Natriuretic Peptide (NP) Test", "synonyms": ["It's $a \\ test"]}
    await GraphService.build_from_llm_output(db, ontology_id, {"classes": [bnp]}, NS)
    again = {"classes": [{"uri": "Bnp", "label": "NP Test", "synonyms": ["Peptide Test", "NP Test"]}]}
    await GraphService.build_from_llm_output(db, ontology_id, again, NS)
    await db.commit()
    names = ["NP Test", "It's $a \\ test", "Peptide Test"]

    base = f"/api/ontologies/{ontology_id}"
    node = (await client.get(f"{base}/graph")).json()["nodes"][0]
    assert (node["label"], node["synonyms"]) == ("Natriuretic Peptide Test", names)
    assert "synonyms" not in node["properties"]

    turtle = await export_ontology(db, ontology_id, "ttl", NS)
    version = await create_version(db, ontology_id, "Before")
    changed = await client.patch(f"{base}/classes/{NS.replace('#', '%23')}Bnp", json={"synonyms": ["NP"]})
    assert changed.json()["synonyms"] == ["NP"]
    # A person chose these, so documents add no more.
    await GraphService.build_from_llm_output(db, ontology_id, again, NS)
    assert (await contents(db, ontology_id))[0]["Bnp"].synonyms == ["NP"]

    await rollback_version(db, ontology_id, version.id)
    assert (await contents(db, ontology_id))[0]["Bnp"].synonyms == names
    from rdflib import Graph

    from app.services.import_service import read_ontology

    parsed = read_ontology(Graph().parse(data=turtle, format="turtle"))
    assert sorted(parsed.nodes[NS + "Bnp"].synonyms) == sorted(names)
    assert parsed.left_out == []


async def test_a_class_can_be_added_with_synonyms_and_have_them_cleared(db, ontology_id, client):
    base = f"/api/ontologies/{ontology_id}/classes"
    await client.post(base, json={"uri": "Pump", "label": "Pump", "synonyms": ["Impeller", "Pump", ""]})
    assert (await contents(db, ontology_id))[0]["Pump"].synonyms == ["Impeller"]
    await client.patch(f"{base}/{NS.replace('#', '%23')}Pump", json={"synonyms": []})
    assert (await contents(db, ontology_id))[0]["Pump"].synonyms == []
