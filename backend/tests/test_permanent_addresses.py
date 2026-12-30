"""An exported address is never lost and never given to another term. On Apache AGE."""

from __future__ import annotations

from urllib.parse import quote

import pytest
import pytest_asyncio
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import OWL, RDF, RDFS, SKOS
from sqlalchemy import select, text, update

from app.models.ontology import ExportedTerm, Ontology, OntologyVersion
from app.services.export_service import record_earlier_exports
from app.services.graph_service import GraphService
from app.services.ontology_service import create_version, rollback_version
from app.services.validation_service import validate_ontology
from tests.test_graph_database import (  # noqa: F401
    NS,
    PUMPS,
    URL,
    client,
    db,
    ontology_id,
)

pytestmark = pytest.mark.skipif(not URL, reason="ONTODRAFT_TEST_DATABASE_URL is not set")
PUMP = URIRef(NS + "Pump")
DEPRECATED = Literal(True)


@pytest_asyncio.fixture()
async def api(db, ontology_id, client):  # noqa: F811
    await GraphService.build_from_llm_output(db, ontology_id, PUMPS, NS)
    await db.commit()
    base = f"/api/ontologies/{ontology_id}"

    class Api:
        id = ontology_id

        async def export(self, fmt="ttl"):
            response = await client.get(f"{base}/export", params={"format": fmt})
            assert response.status_code == 200, response.text
            return response.json() if fmt == "json" else Graph().parse(data=response.text)

        async def delete(self, name):
            uri = name if "://" in name else NS + name
            return await client.delete(f"{base}/classes/{quote(uri, safe='')}")

        async def patch(self, name, **body):
            return await client.patch(f"{base}/classes/{quote(NS + name, safe='')}", json=body)

        async def add(self, **body):
            return await client.post(f"{base}/classes", json=body)

        async def load(self, turtle):
            return await client.post(f"{base}/import", files={"file": ("a.ttl", turtle)})

        async def nodes(self):
            return {n["uri"].removeprefix(NS): n for n in (await client.get(f"{base}/graph")).json()["nodes"]}

    return Api()


async def test_a_term_deleted_after_an_export_is_deprecated(api):
    await api.export()
    assert (await api.patch("Pump", label="Water pump", definition="A machine.", synonyms=["WP"])).status_code == 200
    assert (await api.delete("Pump")).status_code == 200

    g = await api.export()
    assert (PUMP, OWL.deprecated, DEPRECATED) in g
    assert (PUMP, RDF.type, OWL.Class) in g
    assert (PUMP, RDFS.label, Literal("Water pump")) in g
    assert (PUMP, SKOS.definition, Literal("A machine.")) in g
    assert (PUMP, SKOS.altLabel, Literal("WP")) in g
    assert (PUMP, RDFS.subClassOf, None) not in g
    # Its named relationship went with it, and that was exported as a property.
    gone = {t["uri"] for t in (await api.export("json"))["deprecated"]}
    assert gone == {str(PUMP), NS + "feeds"}
    assert "Pump" not in await api.nodes()


async def test_a_term_deleted_before_any_export_is_gone(api):
    await api.delete("Pump")
    assert (PUMP, None, None) not in await api.export()


async def test_saving_a_version_or_checking_is_not_an_export(api, db):  # noqa: F811
    await create_version(db, api.id)
    await validate_ontology(db, api.id, namespace_uri=NS)
    await api.delete("Pump")
    assert (PUMP, None, None) not in await api.export()


async def test_a_deprecated_term_does_not_fail_the_check(api, db):  # noqa: F811
    await api.export()
    await api.delete("drives")
    assert (await validate_ontology(db, api.id, namespace_uri=NS)).conforms


async def test_an_exported_address_is_refused_to_another_term(api):
    await api.export()
    await api.delete("Pump")
    for uri in (NS + "Pump", NS + "PUMP", "pump"):
        refused = await api.add(uri=uri, label="Shoe")
        assert refused.status_code == 409
        assert "exported term 'Pump'" in refused.json()["message"]


async def test_undoing_a_delete_brings_the_same_term_back(api):
    await api.export()
    before = (await api.nodes())["flowRate"]
    assert (await api.delete("flowRate")).status_code == 200
    assert "flowRate" not in await api.nodes()
    back = await api.add(
        uri=before["uri"], label=before["label"], node_type="property", **before["properties"]
    )
    assert back.status_code == 201, back.text
    assert (await api.nodes())["flowRate"] == before
    assert (None, OWL.deprecated, None) not in await api.export()


async def test_documents_do_not_reuse_an_exported_address(api, db):  # noqa: F811
    await api.export()
    await api.delete("Pump")
    shoe = {"classes": [{"uri": "Pump", "label": "Shoe", "parent": "Machine"}]}
    for _ in range(2):  # The second time finds the first.
        await GraphService.build_from_llm_output(db, api.id, shoe, NS)
        await db.commit()
    nodes = await api.nodes()
    assert nodes["PumpClass"]["label"] == "Shoe"
    assert "PumpClass2" not in nodes and "Pump" not in nodes
    g = await api.export()
    assert (PUMP, OWL.deprecated, DEPRECATED) in g
    assert (URIRef(NS + "PumpClass"), RDFS.subClassOf, URIRef(NS + "Machine")) in g


async def test_a_property_named_like_a_class_is_kept(api, db):  # noqa: F811
    owned = {
        "classes": [{"uri": "Owner", "label": "Owner"}],
        "properties": [{"uri": "owner", "label": "owner", "domain": "pump", "range": "Owner"}],
        "relationships": [
            {"source_uri": "owner", "target_uri": "Machine", "type": "DOMAIN"},
            {"source_uri": "Machine", "target_uri": "owner", "type": "HAS_PROPERTY"},
        ],
    }
    built = await GraphService.build_from_llm_output(db, api.id, owned, NS)
    await db.commit()
    assert built.skipped == []
    nodes = await api.nodes()
    assert nodes["Owner"]["node_type"] == "class"
    assert nodes["ownerProperty"]["node_type"] == "property"
    g = await api.export()
    assert (URIRef(NS + "ownerProperty"), RDFS.range, URIRef(NS + "Owner")) in g


async def test_the_property_of_a_named_relationship_is_permanent_too(api, db):  # noqa: F811
    feeds = URIRef(NS + "feeds")
    assert (feeds, RDF.type, OWL.ObjectProperty) in await api.export()
    await GraphService.delete_relationship(db, api.id, NS + "Pump", NS + "Machine", "FEEDS")
    await db.commit()
    assert (feeds, OWL.deprecated, DEPRECATED) in await api.export()


async def test_a_named_relationship_does_not_land_on_a_class(api, db):  # noqa: F811
    await api.add(uri="Feeds", label="Feeds")
    g = await api.export()
    assert (URIRef(NS + "feedsRelation"), RDF.type, OWL.ObjectProperty) in g
    assert (URIRef(NS + "Feeds"), RDF.type, OWL.Class) in g


async def test_restoring_a_version_retires_and_brings_back(api, db):  # noqa: F811
    first = await create_version(db, api.id)
    await api.add(uri="Valve", label="Valve")
    await api.export()
    await api.delete("Pump")
    await rollback_version(db, api.id, first.id)
    await db.commit()
    g = await api.export()
    assert (PUMP, OWL.deprecated, None) not in g
    assert (URIRef(NS + "Valve"), OWL.deprecated, DEPRECATED) in g


async def test_an_export_can_move_to_another_installation(api, db, client):  # noqa: F811
    await api.export()
    await api.delete("Pump")
    turtle = (await api.export()).serialize(format="turtle")
    created = await client.post("/api/ontologies", json={"name": "Copy", "namespace_uri": NS})
    base = f"/api/ontologies/{created.json()['id']}"
    result = (await client.post(f"{base}/import", files={"file": ("a.ttl", turtle)})).json()
    assert result["deprecated_terms"] == 2  # The class, and the property of its relationship.
    assert result["left_out"] == []
    copy = Graph().parse(data=(await client.get(f"{base}/export?format=ttl")).text)
    assert (PUMP, OWL.deprecated, DEPRECATED) in copy
    refused = await client.post(f"{base}/classes", json={"uri": "Pump", "label": "Shoe"})
    assert refused.status_code == 409


async def test_an_import_does_not_take_over_an_exported_address(api):
    await api.export()
    await api.delete("Pump")
    head = f"@prefix : <{NS}> . @prefix owl: <{OWL}> . @prefix rdfs: <{RDFS}> . "
    result = (await api.load(head + ':Pump a owl:Class; rdfs:label "Shoe" . :B a owl:Class .')).json()
    assert result["classes_imported"] == 1
    assert result["left_out"][0]["examples"] == [str(PUMP)]
    # The term itself may come back.
    assert (await api.load(head + ':Pump a owl:Class; rdfs:label "Pump" .')).json()["classes_imported"] == 1


async def test_somebody_elses_term_is_never_called_deprecated(api):
    foaf = "http://xmlns.com/foaf/0.1/Person"
    await api.load(f"<{foaf}> a <{OWL.Class}> .")
    await api.export()
    assert foaf in await api.nodes()
    assert (await api.delete(foaf)).status_code == 200
    assert (URIRef(foaf), None, None) not in await api.export()


async def test_an_address_is_made_from_the_label(api):
    added = await api.add(label="Control valve")
    assert added.status_code == 201
    assert added.json()["uri"] == NS + "ControlValve"
    assert (await api.add(label="control valve")).status_code == 409


async def test_a_property_can_be_changed_and_a_missing_term_is_an_error(api):
    changed = await api.patch("flowRate", label="Flow rate", description="Litres a minute.")
    assert changed.status_code == 200
    node = (await api.nodes())["flowRate"]
    assert (node["label"], node["description"]) == ("Flow rate", "Litres a minute.")
    assert (await api.patch("Nothing", label="x")).status_code == 404
    assert (await api.delete("Nothing")).status_code == 404


SKOS_FILE = f"""
@prefix : <{NS}> . @prefix skos: <{SKOS}> .
:scheme a skos:ConceptScheme .
:Customer a skos:Concept ; skos:prefLabel "Customer"@en, "Cliente"@pt ; skos:altLabel "Client" ;
  skos:definition "Somebody who buys." ; skos:narrower :Reseller ; skos:inScheme :scheme .
:Reseller a skos:Concept ; skos:prefLabel "Reseller" ; skos:related :Customer .
"""


async def test_a_skos_vocabulary_becomes_untyped_terms(api, db):  # noqa: F811
    result = (await api.load(SKOS_FILE)).json()
    assert (result["concepts_imported"], result["relationships_imported"]) == (2, 2)
    assert {i["what"] for i in result["left_out"]} >= {"skos:inScheme", "skos:ConceptScheme terms"}
    customer = (await api.nodes())["Customer"]
    assert customer["node_type"] == "concept"
    assert (customer["label"], customer["definition"], customer["synonyms"]) == (
        "Customer", "Somebody who buys.", ["Client"],
    )
    assert (await api.patch("Customer", definition="A buyer.")).status_code == 200
    g = await api.export()
    a, b = URIRef(NS + "Customer"), URIRef(NS + "Reseller")
    assert (a, RDF.type, SKOS.Concept) in g and (a, RDF.type, OWL.Class) not in g
    assert (a, SKOS.prefLabel, Literal("Customer")) in g
    assert (a, SKOS.definition, Literal("A buyer.")) in g
    assert (b, SKOS.broader, a) in g and (b, SKOS.related, a) in g
    assert (await validate_ontology(db, api.id, namespace_uri=NS)).conforms
    # A document's class of the same name is a separate term: nothing merges by itself.
    await GraphService.build_from_llm_output(
        db, api.id, {"classes": [{"uri": "Customer", "label": "Customer"}]}, NS
    )
    await db.commit()
    assert {"Customer", "CustomerClass"} <= set(await api.nodes())
    version = await create_version(db, api.id)
    await rollback_version(db, api.id, version.id)
    await db.commit()
    assert (await api.nodes())["Customer"]["definition"] == "A buyer."


async def test_ontologies_from_before_are_treated_as_exported(api, db):  # noqa: F811
    await db.execute(update(Ontology).where(Ontology.id == api.id).values(exports_recorded=False))
    await db.commit()
    await record_earlier_exports(db)
    names = set(await db.scalars(select(ExportedTerm.uri).where(ExportedTerm.ontology_id == api.id)))
    assert {NS + n for n in ("Pump", "Machine", "flowRate", "drives", "feeds")} == names
    db.expire_all()
    assert await db.scalar(select(Ontology.exports_recorded).where(Ontology.id == api.id))


async def test_deleting_an_ontology_deletes_its_records(api, db, client):  # noqa: F811
    await api.export()
    assert (await client.delete(f"/api/ontologies/{api.id}")).status_code == 200
    rows = await db.execute(
        text("SELECT count(*) FROM public.exported_terms WHERE ontology_id = :id"), {"id": api.id}
    )
    assert rows.scalar() == 0
    assert not (await db.scalars(select(OntologyVersion).where(OntologyVersion.ontology_id == api.id))).all()
