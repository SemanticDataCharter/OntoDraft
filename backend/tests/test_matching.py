"""Terms from documents and certified terms: found, merged, taken apart. On Apache AGE."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager

import pytest
import pytest_asyncio
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import DCTERMS, OWL, RDF, RDFS, SKOS
from sqlalchemy import select

from app.models.auto_ontology import AutoOntologyItem
from app.models.ontology import ConceptProvenance, Document, Ontology
from app.services import meaning
from app.services.graph_service import GraphService
from app.services.llm_service import LLMError
from app.services.ontology_service import create_version, rollback_version
from app.services.term_matching import comparable
from app.tasks import matching as task
from tests.test_auto_ontology_import import here, registry  # noqa: F401
from tests.test_graph_database import NS, URL, client, db, ontology_id, process  # noqa: F401

pytestmark = pytest.mark.skipif(not URL, reason="ONTODRAFT_TEST_DATABASE_URL is not set")

DOCS = {
    "classes": [
        {"uri": "Bill", "label": "Bill", "synonyms": ["Invoice", "Tax Invoice"],
         "description": "What a customer has to pay."},
        {"uri": "Party", "label": "Party", "description": "Somebody."},
        {"uri": "Paper", "label": "Paper", "description": ""},
    ],
    "properties": [
        {"uri": "dueDate", "label": "due-date", "domain": "Bill", "range": "xsd:date",
         "description": "When to pay."},
        {"uri": "sentTo", "label": "sent to", "domain": "Bill", "range": "Party"},
    ],
    "relationships": [
        {"source_uri": "Bill", "target_uri": "Paper", "type": "subclass_of"},
        {"source_uri": "Party", "target_uri": "Bill", "type": "pays"},
    ],
}


@pytest_asyncio.fixture()
async def both(here, client, db, ontology_id):  # noqa: F811
    """An ontology with terms from documents and every certified term."""
    if not await here.nodes():
        await GraphService.build_from_llm_output(db, ontology_id, DOCS, NS)
        await db.commit()
        await here.read()
        await here.add_all()
    return await _both(here, client, db, ontology_id)


async def _both(here, client, db, ontology_id):  # noqa: F811
    base = f"/api/ontologies/{ontology_id}/matching"

    class Both:
        async def view(self):
            response = await client.get(base)
            assert response.status_code == 200, response.text
            return response.json()

        async def pairs(self):
            return {
                (p["own"]["uri"].removeprefix(NS), p["certified"]["uri"].removeprefix(NS)): p
                for p in (await self.view())["pairs"]
            }

        async def post(self, what, pairs, **more):
            body = {"pairs": [{"own": NS + a, "certified": NS + b} for a, b in pairs], **more}
            return await client.post(f"{base}/{what}", json=body)

        async def preview(self, *pairs):
            response = await self.post("preview", pairs)
            assert response.status_code == 200, response.text
            return response.json()

        async def send(self, previews):
            body = {"pairs": [{k: p[k] for k in ("own", "certified", "hash")} for p in previews]}
            return await client.post(f"{base}/merge", json=body)

        async def merge(self, *pairs):
            done = await self.send(await self.preview(*pairs))
            assert done.status_code == 200, done.text

        async def undo(self, number=-1):
            merges = (await self.view())["merges"]
            return await client.post(f"{base}/merges/{merges[number]['id']}/undo")

        async def compare(self):
            return await client.post(f"{base}/compare")

        async def edges(self):
            graph = await GraphService.get_graph(db, ontology_id)
            return {(e.source_uri.removeprefix(NS), e.edge_type, e.target_uri.removeprefix(NS))
                    for e in graph.edges}

        async def again(self, drafted=DOCS):
            """The same documents once more."""
            await GraphService.build_from_llm_output(db, ontology_id, drafted, NS)
            await db.commit()

    return Both()


def everything(nodes):
    return {uri: {k: v for k, v in n.items()} for uri, n in nodes.items()}


# --- Types ---


async def test_a_person_sets_the_type_and_the_text_stays(here, both):  # noqa: F811
    before = await here.nodes()
    edges = await both.edges()
    assert (await here.patch("Invoice", node_type="class")).status_code == 200
    # The table is a class now, and the column still a concept: they stay related.
    assert (await here.patch("InvoiceDueDate", node_type="property")).status_code == 200
    after = await here.nodes()
    assert after["Invoice"] == before["Invoice"] | {"node_type": "class"}
    assert after["InvoiceDueDate"]["properties"] == {"property_type": "datatype"}
    assert after["InvoiceDueDate"]["from_auto_ontology"] == before["InvoiceDueDate"]["from_auto_ontology"]
    assert await both.edges() == edges
    g = await here.graph()
    assert (URIRef(NS + "Invoice"), RDF.type, OWL.Class) in g
    assert (URIRef(NS + "InvoiceDueDate"), RDF.type, OWL.DatatypeProperty) in g
    assert (URIRef(NS + "Invoice"), SKOS.definition, Literal(before["Invoice"]["definition"])) in g
    # It can be changed after an export too.
    assert (await here.patch("Invoice", node_type="concept")).status_code == 200


async def test_a_type_that_does_not_fit_the_relationships_is_refused(here, both):  # noqa: F811
    refused = await here.patch("Bill", node_type="property")
    assert refused.status_code == 400
    assert "Paper" in refused.json()["message"] and "due-date" in refused.json()["message"]
    assert (await here.nodes())["Bill"]["node_type"] == "class"


async def test_documents_never_land_on_a_certified_term_with_a_type(here, both, db, ontology_id):  # noqa: F811
    await here.patch("Invoice", node_type="class")
    before = (await here.nodes())["Invoice"]
    edges = await both.edges()
    assert NS + "Invoice" not in await GraphService.get_class_uris(db, ontology_id)
    drafted = {
        "classes": [{"uri": "Invoice", "label": "Invoice", "description": "Ours.", "synonyms": ["X"]}],
        "relationships": [{"source_uri": "Invoice", "target_uri": "Paper", "type": "subclass_of"}],
    }
    await both.again(drafted)
    await both.again(drafted)
    nodes = await here.nodes()
    assert nodes["Invoice"] == before
    assert nodes["InvoiceClass"]["description"] == "Ours."
    assert "InvoiceClass2" not in nodes
    assert await both.edges() == edges | {("InvoiceClass", "SUBCLASS_OF", "Paper")}
    # A relationship alone does not join one either.
    await both.again({"relationships": [{"source_uri": "Invoice", "target_uri": "Party", "type": "x"}]})
    assert ("Invoice", "RELATED_TO", "Party") not in await both.edges()


async def test_a_typed_certified_term_survives_a_file_and_an_undone_delete(here, both):  # noqa: F811
    await here.patch("Invoice", node_type="class")
    turtle = await here.export()
    before = (await here.nodes())["Invoice"]
    await here.delete("Invoice")
    back = await here.create(uri=NS + "Invoice", label=before["label"], definition=before["definition"],
                             synonyms=before["synonyms"], node_type="class")
    assert back.status_code == 201, back.text
    assert (await here.nodes())["Invoice"] == before
    await here.delete("Invoice")
    assert (await here.load(turtle)).status_code == 200
    assert (await here.nodes())["Invoice"] == before


# --- Finding pairs ---


@pytest.mark.parametrize("one, other", [
    ("E-Mail Address", "email address"), ("due-date", "Due Date"), ("Café", "cafe\u0301"), ("A_b", "AB"),
])
def test_names_are_compared_without_signs(one, other):
    assert comparable(one) == comparable(other)


async def test_pairs_with_the_same_name_are_found(here, both):  # noqa: F811
    pairs = await both.pairs()
    assert set(pairs) == {("Bill", "Invoice"), ("dueDate", "InvoiceDueDate")}
    assert pairs["Bill", "Invoice"]["by_name"] and not pairs["Bill", "Invoice"]["answer"]
    await here.create(uri="issued", label="Invoice Issued Date", node_type="property")
    # A column has the name of its table in front, too.
    assert any(b == "InvoiceIssuedDate" for _, b in await both.pairs())


async def test_different_and_related_are_remembered(here, both):  # noqa: F811
    assert (await both.post("answer", [("Bill", "Invoice")], answer="different")).status_code == 200
    assert (await both.pairs())["Bill", "Invoice"]["answer"] == "different"
    await both.again()
    await here.read()
    assert (await both.pairs())["Bill", "Invoice"]["answer"] == "different"
    assert (await both.post("answer", [("Bill", "Invoice")], answer="related")).status_code == 200
    assert ("Bill", "RELATED_TO", "Invoice") in await both.edges()
    assert (await both.post("answer", [("Bill", "Invoice")], answer="")).status_code == 200
    assert (await both.pairs())["Bill", "Invoice"]["answer"] == ""
    assert (await both.post("answer", [("Paper", "Invoice")], answer="different")).status_code == 409


# --- Merging ---


async def test_the_preview_says_what_the_merge_does(here, both):  # noqa: F811
    before = await here.nodes()
    [shown] = await both.preview(("Bill", "Invoice"))
    assert await here.nodes() == before
    assert shown["result"]["uri"] == NS + "Invoice" and shown["replaced_uri"] == NS + "Bill"
    assert shown["result"]["node_type"] == "class"
    assert shown["new_synonyms"] == ["Bill", "Tax Invoice"]
    assert (shown["description_from_own"], shown["not_kept"], shown["deprecated"]) == (True, {}, False)
    assert {(e["source"], e["type"], e["target"]) for e in shown["relationships_added"]} >= {
        ("due-date", "domain", "Invoice"), ("sent to", "domain", "Invoice"),
    }
    assert shown["relationships_dropped"] == []

    assert (await both.send([shown])).status_code == 200
    node = (await here.nodes())["Invoice"]
    assert "Bill" not in await here.nodes()
    assert (node["label"], node["definition"]) == ("Invoice", before["Invoice"]["definition"])
    assert {k: node[k] for k in shown["result"]} == shown["result"]
    assert node["from_auto_ontology"]["read_only"]
    edges = await both.edges()
    assert {("dueDate", "DOMAIN", "Invoice"), ("Invoice", "SUBCLASS_OF", "Paper"),
            ("InvoiceDueDate", "RELATED_TO", "Invoice")} <= edges
    assert not any("Bill" in edge for edge in edges)
    assert (await here.patch("Invoice", label="Bill")).status_code == 409


async def test_a_merge_needs_the_preview_of_now(here, both):  # noqa: F811
    shown = await both.preview(("Bill", "Invoice"))
    await here.patch("Bill", synonyms=["Receipt"])
    refused = await both.send(shown)
    assert refused.status_code == 409 and "preview" in refused.json()["message"]
    assert "Bill" in await here.nodes()


async def test_what_cannot_be_merged(here, both):  # noqa: F811
    await here.patch("InvoiceDueDate", node_type="class")
    assert "a property" in (await both.pairs())["dueDate", "InvoiceDueDate"]["problem"]
    assert (await both.post("preview", [("dueDate", "InvoiceDueDate")])).status_code == 409
    assert (await both.post("preview", [("Invoice", "SupportTicket")])).status_code == 409
    assert (await both.post("preview", [("Bill", "Paper")])).status_code == 409


async def test_a_preview_of_several_merges_shows_what_each_does_after_the_others(here, both, db, ontology_id):  # noqa: F811
    await here.create(label="Account Rendered", synonyms=["Invoice"], description="Another text.")
    await here.create(label="Note", synonyms=["Invoice"], description="")
    await GraphService.add_relationship(db, ontology_id, NS + "Bill", NS + "AccountRendered", "SUBCLASS_OF")
    await db.commit()
    nodes, edges = await here.nodes(), await both.edges()
    pairs = ("Bill", "Invoice"), ("AccountRendered", "Invoice"), ("Note", "Invoice")
    shown = await both.preview(*pairs)
    assert [p["description_from_own"] for p in shown] == [True, False, False]
    assert shown[1]["not_kept"] == {"description": "Another text."}
    assert [(e["source"], e["target"]) for e in shown[1]["relationships_dropped"]] == [
        ("Invoice", "Account Rendered")
    ]
    # In another order the outcome differs, so it needs a preview of its own.
    assert (await both.send([shown[1], shown[0], shown[2]])).status_code == 409
    assert (await both.send(shown[1:])).status_code == 409
    assert await here.nodes() == nodes
    assert (await both.send(shown)).status_code == 200
    merged = (await here.nodes())["Invoice"]
    assert {k: merged[k] for k in shown[2]["result"]} == shown[2]["result"]
    for _ in pairs:
        merges = (await both.view())["merges"]
        assert (await both.undo(max(i for i, m in enumerate(merges) if m["can_undo"]))).status_code == 200
    assert everything(await here.nodes()) == everything(nodes)
    assert await both.edges() == edges


async def test_a_text_that_is_not_kept_is_named(here, both):  # noqa: F811
    await here.patch("Invoice", description="Theirs.")
    [shown] = await both.preview(("Bill", "Invoice"))
    assert shown["not_kept"] == {"description": "What a customer has to pay."}
    assert shown["result"]["description"] == "Theirs."


async def test_loops_and_circles_are_left_out_and_come_back(here, both, db, ontology_id):  # noqa: F811
    await here.patch("Invoice", node_type="class")
    for source, target, kind in (
        ("Paper", "Invoice", "SUBCLASS_OF"), ("Bill", "Invoice", "RELATED_TO"),
    ):
        await GraphService.add_relationship(db, ontology_id, NS + source, NS + target, kind)
    await db.commit()
    before = await both.edges()
    nodes = await here.nodes()
    [shown] = await both.preview(("Bill", "Invoice"))
    assert {(e["source"], e["target"]) for e in shown["relationships_dropped"]} == {
        ("Bill", "Paper"), ("Bill", "Invoice")
    }
    assert (await both.send([shown])).status_code == 200
    after = await both.edges()
    await both.again()
    assert await both.edges() == after  # A document does not bring them back.
    assert ("Paper", "SUBCLASS_OF", "Invoice") in after and ("Invoice", "SUBCLASS_OF", "Paper") not in after
    assert (await both.undo()).status_code == 200
    assert await both.edges() == before
    assert everything(await here.nodes()) == everything(nodes)


async def test_documents_find_the_merged_term_again(here, both, db, ontology_id):  # noqa: F811
    await both.merge(("Bill", "Invoice"), ("dueDate", "InvoiceDueDate"))
    nodes, edges = await here.nodes(), await both.edges()
    await both.again()
    assert (await here.nodes(), await both.edges()) == (nodes, edges)
    uris = await GraphService.get_class_uris(db, ontology_id)
    assert NS + "Bill" in uris and NS + "Invoice" not in uris
    taken = await here.create(uri=NS + "Bill", label="Another")
    assert taken.status_code == 409 and "merged into" in taken.json()["message"]


async def test_two_terms_merge_into_one_and_come_apart_in_turn(here, both):  # noqa: F811
    await here.create(label="Account Rendered", synonyms=["Invoice"])
    nodes, edges = await here.nodes(), await both.edges()
    await both.merge(("Bill", "Invoice"), ("AccountRendered", "Invoice"))
    merged = (await here.nodes())["Invoice"]
    assert merged["synonyms"][-3:] == ["Bill", "Tax Invoice", "Account Rendered"]
    assert (await both.undo(0)).status_code == 409
    assert (await both.undo(1)).status_code == 200
    assert (await both.undo(0)).status_code == 200
    assert everything(await here.nodes()) == everything(nodes)
    assert await both.edges() == edges


# --- Addresses and exports ---


async def test_an_exported_address_stays_and_the_certified_one_leads_to_it(here, both):  # noqa: F811
    await here.delete("Invoice")
    await here.export()
    before = (await here.nodes())["Bill"]
    await here.create(uri=NS + "Invoice", label="Invoice",
                      definition="A request for payment sent to a customer.")
    items = await here.items()
    if "Invoice" not in await here.nodes():
        ids = [i["id"] for i in items.values() if i["name"] == "Invoice" and i["kind"] == "term"]
        added = await here.post("add", {"ids": ids})
        assert added.status_code == 200, added.text
    [shown] = await both.preview(("Bill", "Invoice"))
    assert shown["result"]["uri"] == NS + "Bill" and shown["replaced_uri"] == NS + "Invoice"
    assert (await both.send([shown])).status_code == 200
    nodes = await here.nodes()
    assert "Invoice" not in nodes and nodes["Bill"]["label"] == "Invoice" != before["label"]
    assert nodes["Bill"]["from_auto_ontology"]["read_only"]
    g = await here.graph()
    assert (URIRef(NS + "Bill"), RDFS.label, Literal("Invoice")) in g
    assert (URIRef(NS + "Invoice"), None, None) not in g
    # Reading again finds the term where it is now.
    await here.read()
    assert not [i for i in (await here.status())["items"] if i["name"] == "Invoice" and i["state"] == "new"]


async def test_the_replaced_address_is_deprecated_with_its_replacement(here, both):  # noqa: F811
    await here.export()
    await both.merge(("Bill", "Invoice"))
    bill, invoice = URIRef(NS + "Bill"), URIRef(NS + "Invoice")
    turtle = await here.export()
    g = Graph().parse(data=turtle)
    assert (bill, OWL.deprecated, Literal(True)) in g
    assert (bill, DCTERMS.isReplacedBy, invoice) in g
    assert (bill, RDFS.label, Literal("Bill")) in g
    [gone] = json.loads(await here.export("json"))["deprecated"]
    assert (gone["uri"], gone["replaced_by"]) == (NS + "Bill", NS + "Invoice")
    assert "merged" not in turtle and "replaces" not in turtle


async def test_a_merge_can_be_taken_apart_after_an_export(here, both):  # noqa: F811
    await here.export()
    nodes, edges = await here.nodes(), await both.edges()
    await both.merge(("Bill", "Invoice"))
    await here.export()
    assert (await both.view())["merges"][0]["exported"]
    assert (await both.undo()).json() == {"uri": NS + "Bill", "label": "Bill"}
    assert everything(await here.nodes()) == everything(nodes)
    assert await both.edges() == edges
    g = await here.graph()
    assert (URIRef(NS + "Bill"), OWL.deprecated, None) not in g
    assert (None, DCTERMS.isReplacedBy, None) not in g
    assert (await both.pairs())["Bill", "Invoice"]["merged_before"]


@pytest_asyncio.fixture()
async def own_address(here, client, db, ontology_id):  # noqa: F811
    """Our own term was exported before the certified one was here."""
    await GraphService.build_from_llm_output(db, ontology_id, DOCS, NS)
    await db.commit()
    await here.export()
    await here.read()
    await here.add_all()


async def test_after_an_export_our_term_gets_a_new_address(own_address, both, here):  # noqa: F811
    [shown] = await both.preview(("Bill", "Invoice"))
    assert shown["result"]["uri"] == NS + "Bill" and not shown["deprecated"]
    await both.send([shown])
    await both.again()
    assert "Invoice" not in await here.nodes() and "BillClass" not in await here.nodes()
    await here.export()
    assert (await both.view())["merges"][0]["not_restored_address"]
    assert (await both.undo()).json()["uri"] == NS + "BillClass"
    nodes = await here.nodes()
    assert nodes["Bill"]["label"] == "Invoice" and nodes["Bill"]["from_auto_ontology"]
    assert nodes["BillClass"]["label"] == "Bill" and not nodes["BillClass"]["from_auto_ontology"]
    edges = await both.edges()
    assert ("dueDate", "DOMAIN", "BillClass") in edges and ("InvoiceDueDate", "RELATED_TO", "Bill") in edges
    assert not [e for e in edges if "Invoice" in e]


async def test_without_an_export_both_get_their_own_address_back(own_address, both, here):  # noqa: F811
    nodes, edges = await here.nodes(), await both.edges()
    await both.merge(("Bill", "Invoice"))
    assert (await both.undo()).json()["uri"] == NS + "Bill"
    assert everything(await here.nodes()) == everything(nodes)
    assert await both.edges() == edges


async def test_the_column_map_follows_the_address(own_address, both, here):  # noqa: F811
    await both.merge(("dueDate", "InvoiceDueDate"))
    await here.export()
    rows = [r for r in await here.map() if r["column"] == "due_on"]
    assert [r["term_iri"] if "term_iri" in r else NS + "dueDate" for r in rows] == [NS + "dueDate"]
    assert any(NS + "dueDate" in r.values() for r in rows)


async def test_an_address_from_a_registry_counts_as_exported(here, client, db, ontology_id):  # noqa: F811
    await GraphService.build_from_llm_output(db, ontology_id, DOCS, NS)
    await db.commit()
    await here.export()
    content = registry(here, invoice_1=("Invoice", {}))
    assert (await here.registry(content)).json()["addresses"] == 1
    await here.read()
    await here.add_all()
    both = await _both(here, client, db, ontology_id)
    [shown] = await both.preview(("Bill", "invoice-1"))
    assert (shown["result"]["uri"], shown["deprecated"]) == (NS + "invoice-1", True)
    # With a type, and named in the registry again, it stays the same term.
    assert (await here.patch("invoice-1", node_type="class")).status_code == 200
    nodes = await here.nodes()
    assert (await here.registry(content)).json() == {"addresses": 0, "deprecated": 0, "left_out": []}
    assert await here.nodes() == nodes


async def test_a_registry_does_not_take_a_term_with_a_type(here):  # noqa: F811
    await here.create(uri=NS + "invoice-1", label="Invoice")
    [line] = (await here.registry(registry(here, invoice_1=("Invoice", {})))).json()["left_out"]
    assert "no type yet" in line


# --- Merged terms and Auto Ontology ---


async def test_setting_a_type_leaves_a_term_open_to_documents(here, both, db, ontology_id):  # noqa: F811
    await here.create(uri=NS + "Tool", label="Tool", node_type="concept")
    await here.patch("Tool", node_type="class")
    node = await GraphService.find_node(db, ontology_id, NS + "Tool")
    assert "edited" not in node.properties


async def test_a_text_that_changed_there_is_accepted_and_survives_the_undo(here, both):  # noqa: F811
    await both.merge(("Bill", "Invoice"))
    here.ao.term("Invoice")["description"] = "A newer definition."
    await here.read()
    item = (await here.items())["billing.invoice"]
    assert item["state"] == "changed"
    done = await here.post("accept", {"items": {item["id"]: item["text_hash"]}})
    assert done.status_code == 200, done.text
    assert (await here.nodes())["Invoice"]["definition"] == "A newer definition."
    assert (await both.undo()).status_code == 200
    nodes = await here.nodes()
    assert nodes["Invoice"]["definition"] == "A newer definition."
    assert nodes["Invoice"]["node_type"] == "concept" and nodes["Bill"]["label"] == "Bill"
    assert (await here.items())["billing.invoice"]["state"] == "in"


@pytest.mark.parametrize("keep", [False, True])
async def test_a_merged_term_after_a_reset(here, both, keep):  # noqa: F811
    await both.merge(("Bill", "Invoice"))
    here.ao.load("after_reset")
    here.ao.certify_everything()
    here.ao.remove_pii_tags()
    await here.read()
    if keep:
        old = [m["old_id"] for m in (await here.status())["matches"]]
        assert (await here.post("match", {"replaced_by": {}, "keep": old})).status_code == 200
    else:
        assert (await here.match_all()).status_code == 200
    nodes = await here.nodes()
    assert nodes["Invoice"]["from_auto_ontology"]["read_only"] is not keep
    await both.again()
    assert await here.nodes() == nodes
    assert (await both.undo()).status_code == 200
    nodes = await here.nodes()
    assert nodes["Bill"]["node_type"] == "class" and nodes["Invoice"]["node_type"] == "concept"


async def test_a_deleted_merged_term_can_be_added_again(here, both):  # noqa: F811
    await both.merge(("Bill", "Invoice"), ("dueDate", "InvoiceDueDate"))
    await here.delete("InvoiceDueDate")
    await here.delete("Invoice")
    added = await here.add("billing.invoice", "billing.invoice.due_on")
    assert added.status_code == 200, added.text
    nodes = await here.nodes()
    assert (nodes["Invoice"]["node_type"], nodes["InvoiceDueDate"]["node_type"]) == ("class", "property")
    await both.again()
    assert set(await here.nodes()) == set(nodes)
    assert len((await both.view())["merges"]) == 2


async def test_an_own_term_that_is_back_is_not_merged(here, both):  # noqa: F811
    await both.merge(("Bill", "Invoice"))
    await here.delete("Invoice")
    await both.again()
    assert "Bill" in await here.nodes()
    assert (await here.add("billing.invoice")).status_code == 200
    assert (await both.view())["merges"] == []
    assert (await both.pairs())["Bill", "Invoice"]["merged_before"]


async def test_what_changed_since_the_merge_stays(here, both, db, ontology_id):  # noqa: F811
    await both.merge(("Bill", "Invoice"))
    await here.patch("Invoice", synonyms=["Bill", "Debit Note"], description="Newer.")
    await GraphService.add_relationship(db, ontology_id, NS + "Invoice", NS + "Party", "RELATED_TO")
    await db.commit()
    await both.undo()
    nodes = await here.nodes()
    assert nodes["Invoice"]["synonyms"] == ["Debit Note"]
    assert nodes["Invoice"]["description"] == "Newer."
    assert nodes["Bill"]["synonyms"] == ["Invoice", "Tax Invoice"]
    assert ("Invoice", "RELATED_TO", "Party") in await both.edges()


async def test_merges_whose_ends_were_merged_too(here, both):  # noqa: F811
    nodes, edges = await here.nodes(), await both.edges()
    await both.merge(("Bill", "Invoice"), ("dueDate", "InvoiceDueDate"))
    # The first one first, while the property is still merged.
    assert (await both.undo(0)).status_code == 200
    assert ("InvoiceDueDate", "DOMAIN", "Bill") in await both.edges()
    assert (await both.undo(0)).status_code == 200
    assert everything(await here.nodes()) == everything(nodes)
    assert await both.edges() == edges


@pytest.mark.parametrize("exported_first", [False, True])
async def test_a_restored_version_brings_its_own_answer(here, both, db, ontology_id, exported_first):  # noqa: F811
    if exported_first:
        # Ours alone, so that its address is the one that stays.
        invoice = await here.nodes()
        await here.delete("Invoice")
        await here.export()
        await here.create(uri=NS + "Invoice", label="Invoice", definition=invoice["Invoice"]["definition"])
    apart = await create_version(db, ontology_id, "apart")
    nodes = await here.nodes()
    await both.merge(("Bill", "Invoice"))
    merged = await here.nodes()
    together = await create_version(db, ontology_id, "together")

    await rollback_version(db, ontology_id, apart.id)
    await db.commit()
    assert await here.nodes() == nodes
    assert (await both.view())["merges"] == []
    assert (await both.pairs())["Bill", "Invoice"]["merged_before"]
    await both.again()
    assert await here.nodes() == nodes

    await rollback_version(db, ontology_id, together.id)
    await db.commit()
    assert await here.nodes() == merged
    assert (await both.undo()).status_code == 200
    assert await here.nodes() == nodes


async def test_a_merged_term_comes_back_after_a_delete(here, both):  # noqa: F811
    await both.merge(("Bill", "Invoice"))
    node = (await here.nodes())["Invoice"]
    await here.delete("Invoice")
    assert (await both.view())["merges"] == []
    await here.create(uri=NS + "Invoice", label="Invoice", definition=node["definition"],
                      synonyms=node["synonyms"], node_type="class", description=node["description"])
    await both.again()
    assert "Bill" not in await here.nodes()
    assert len((await both.view())["merges"]) == 1


async def test_a_file_with_a_merge_leads_to_the_merged_term(here, both, db, ontology_id):  # noqa: F811
    old = await here.export()
    await here.load(old)  # The file also says what kind of properties they are.
    await both.merge(("Bill", "Invoice"))
    new = await here.export()
    nodes, edges = await here.nodes(), await both.edges()
    # An older file does not bring the term back.
    answer = (await here.load(old)).json()
    assert any("merged" in part["what"] for part in answer["left_out"])
    assert await here.nodes() == nodes
    assert {e for e in await both.edges() if "Bill" in e} == set()
    assert edges <= await both.edges()

    from app.models.user import User
    user = await db.scalar(select(User).limit(1))
    other = Ontology(user_id=user.id, name="Other", namespace_uri=NS)
    db.add(other)
    await db.flush()
    await GraphService.create_graph(db, other.id)
    await db.commit()
    from app.services.graph_service import GraphNode
    from app.services.import_service import read_ontology, write_ontology
    parsed = read_ontology(Graph().parse(data=new))
    assert parsed.replaced == {NS + "Bill": NS + "Invoice"}
    index = await GraphService.load_index(db, other.id)
    await write_ontology(db, other.id, index, parsed.nodes.values(), parsed.edges, parsed.left_out,
                         parsed.deprecated.values(), parsed.replaced)
    await db.commit()
    built = await GraphService.build_from_llm_output(db, other.id, DOCS, NS)
    assert built.addresses["class", (NS + "Bill").casefold()] == NS + "Invoice"
    assert isinstance(index.nodes[NS + "Invoice"], GraphNode)


async def test_no_export_or_version_holds_who_answered(here, both, db, ontology_id):  # noqa: F811
    await both.merge(("Bill", "Invoice"))
    for fmt in ("ttl", "owl", "jsonld"):
        content = await here.export(fmt)
        assert "merged" not in content and "invoice_no" not in content


# --- By meaning ---


class Model:
    """Answers with *pairs* of names, and keeps what it was sent."""

    pairs: list = []
    raw = None
    sent: list[str] = []

    async def complete(self, system, user, json_schema=None):
        Model.sent.append(user)
        if isinstance(Model.raw, Exception):
            raise Model.raw
        if Model.raw is not None:
            return Model.raw
        lists = [
            {entry["name"]: entry["n"] for entry in map(json.loads, part.splitlines()[1:])}
            for part in user.split("\n\n")
        ]
        return {"pairs": [
            {"a": lists[0][a], "b": lists[1][b], "reason": why}
            for a, b, why in Model.pairs if a in lists[0] and b in lists[1]
        ]}

    async def close(self):
        pass


@pytest.fixture()
def model(monkeypatch, db, ontology_id):  # noqa: F811
    Model.pairs, Model.raw, Model.sent = [], None, []
    monkeypatch.setattr(task.compare_meanings_task, "delay", lambda _id: None)

    @asynccontextmanager
    async def sessions():
        yield db

    async def run():
        return await task.compare(ontology_id, sessions, Model)

    return run


async def test_nothing_is_sent_until_a_person_asks(here, both, model):  # noqa: F811
    await both.view()
    assert Model.sent == []


async def test_the_model_suggests_and_a_person_decides(here, both, model):  # noqa: F811
    Model.pairs = [("Party", "Support Ticket", "Both  are\nthings."), ("Bill", "Invoice", "Same.")]
    assert (await both.compare()).status_code == 202
    assert (await both.compare()).status_code == 409
    assert await model() == {"status": "ok", "suggested": 1}  # Bill was found by its name.
    pair = (await both.pairs())["Party", "SupportTicket"]
    assert (pair["by_name"], pair["reason"]) == (False, "Both are things.")
    comparison = (await both.view())["comparison"]
    assert not comparison["running"] and comparison["finished_at"] and comparison["error"] == ""
    assert "Party" in await here.nodes()

    # A changed text needs a new suggestion, and an answer is not asked again.
    await here.patch("Party", description="Somebody else.")
    assert ("Party", "SupportTicket") not in await both.pairs()
    await both.compare()
    await model()
    await both.post("answer", [("Party", "SupportTicket")], answer="different")
    await both.compare()
    assert (await model())["suggested"] == 0
    assert (await both.pairs())["Party", "SupportTicket"]["answer"] == "different"


async def test_a_held_text_and_the_names_of_columns_are_never_sent(here, both, model, db, ontology_id):  # noqa: F811
    item = await db.scalar(select(AutoOntologyItem).where(
        AutoOntologyItem.ontology_id == ontology_id, AutoOntologyItem.uri == NS + "SupportTicket"
    ))
    item.holds = ["pii"]
    await db.commit()
    counted = (await both.view())["comparison"]
    assert counted["withheld"] == 1
    await both.compare()
    await model()
    sent = "\n".join(Model.sent)
    assert '"Invoice"' in sent and '"Bill"' in sent
    assert '"Support Ticket"' not in sent
    for name in ("due_on", "invoice_no", "billing", "shop", NS):
        assert name not in sent
    assert sent.count('"n":') == counted["own"] + counted["certified"]


@pytest.mark.parametrize("pairs", [
    [{"a": 99, "b": 1}], [{"a": 0, "b": 1}], [{"a": True, "b": 1}], [{"a": "1", "b": 1}], ["x"], [None],
])
async def test_numbers_that_are_not_in_the_lists_are_dropped(here, both, model, pairs):  # noqa: F811
    Model.raw = {"pairs": pairs}
    await both.compare()
    assert await model() == {"status": "ok", "suggested": 0}


@pytest.mark.parametrize("raw, says", [
    ("no", "no list of pairs"), ({}, "no list of pairs"), (LLMError("quota used up"), "quota used up"),
    (KeyError("secret text"), "(KeyError)"),
])
async def test_a_failure_says_so_and_can_be_tried_again(here, both, model, raw, says):  # noqa: F811
    Model.raw = raw
    await both.compare()
    assert await model() == {"status": "error"}
    comparison = (await both.view())["comparison"]
    assert says in comparison["error"] and "secret" not in comparison["error"]
    assert (await both.compare()).status_code == 202


async def test_long_lists_are_sent_in_groups(monkeypatch):
    groups = meaning.groups(list(range(90)), list(range(130)))
    assert len(groups) == 6
    assert sum(len(a) * len(b) for a, b in groups) == 90 * 130


# --- Documents ---


async def test_the_documents_of_a_term_and_what_is_covered(here, both, process, db, ontology_id):  # noqa: F811
    status, _ = await process(a="a pump")
    assert status == "ready"
    where = {g["label"]: (g["where"], g["documents"]) for g in (await both.view())["coverage"]}
    assert where["Pump"] == ("here", ["a.txt"])
    assert where["Bill"] == ("here", [])
    assert where["Invoice"] == ("databases", [])
    await both.merge(("Bill", "Invoice"))
    where = {g["label"]: g["where"] for g in (await both.view())["coverage"]}
    assert where["Invoice"] == "both" and "Bill" not in where


async def test_documents_read_before_4_4_0_are_found_by_name(here, both, db, ontology_id):  # noqa: F811
    old = Document(ontology_id=ontology_id, filename="old.pdf", content_type="application/pdf",
                   file_path="/x", file_size=1, status="processed")
    db.add(old)
    await db.flush()
    db.add(ConceptProvenance(
        ontology_id=ontology_id, document_id=old.id, concept_uri="TheBill", prompt_text="",
        extracted_data={"uri": "TheBill", "label": "tax invoice"},
    ))
    await db.commit()
    where = {g["label"]: g["documents"] for g in (await both.view())["coverage"]}
    assert where["Bill"] == ["old.pdf"] and where["Party"] == []
    assert where["Invoice"] == []
