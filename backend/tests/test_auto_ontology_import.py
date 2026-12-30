"""From Auto Ontology into the graph and out again. On Apache AGE."""

from __future__ import annotations

import csv
import io
import json
import logging
from contextlib import asynccontextmanager
from datetime import timedelta
from urllib.parse import quote

import pytest
import pytest_asyncio
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import OWL, RDF, SKOS
from sqlalchemy import text

from app.api import auto_ontology as routes
from app.main import app
from app.services import auto_ontology_import as importer
from app.services.auto_ontology import AutoOntologyClient
from app.services.graph_service import GraphService
from app.services.ontology_service import create_version, rollback_version
from app.tasks import auto_ontology as task
from tests.auto_ontology_server import SETTINGS, TOKEN, SavedServer
from tests.test_graph_database import NS, URL, client, db, ontology_id  # noqa: F401

pytestmark = pytest.mark.skipif(not URL, reason="ONTODRAFT_TEST_DATABASE_URL is not set")


@pytest_asyncio.fixture()
async def here(db, ontology_id, client, monkeypatch):  # noqa: F811
    server = SavedServer()
    monkeypatch.setattr(routes, "get_settings", lambda: SETTINGS)
    monkeypatch.setattr(task, "get_settings", lambda: SETTINGS)

    async def _client():
        async with AutoOntologyClient(SETTINGS, transport=server) as c:
            yield c

    app.dependency_overrides[routes._client] = _client

    @asynccontextmanager
    async def sessions():
        yield db

    base = f"/api/ontologies/{ontology_id}"

    class Here:
        id = ontology_id
        ao = server

        async def read(self):
            await importer.start_reading(db, ontology_id, None)
            await db.commit()
            return await task.read(ontology_id, sessions, transport=server)

        async def status(self):
            response = await client.get(f"{base}/auto-ontology")
            assert response.status_code == 200, response.text
            return response.json()

        async def items(self):
            """Each item by the column it is made from, or by the table of a term."""
            return {(i["columns"] or i["tables"] or [i["id"]])[0].removeprefix("shop."): i
                    for i in (await self.status())["items"]}

        async def post(self, what, body):
            return await client.post(f"{base}/auto-ontology/{what}", json=body)

        async def add(self, *names):
            items = await self.items()
            return await self.post("add", {"ids": [items[n]["id"] for n in names]})

        async def add_all(self):
            """Everything that needs no further look, with its term."""
            items = (await self.status())["items"]
            terms = {i["id"] for i in items if i["kind"] == "term" and i["state"] == "new"}
            ids = [i["id"] for i in items if i["state"] == "new" and {i["id"], i["parent_id"]} & terms]
            done = await self.post("add", {"ids": ids})
            assert done.status_code == 200, done.text

        async def confirm(self, *names):
            items = await self.items()
            shown = (await self.post("texts", {"ids": [items[n]["id"] for n in names]})).json()
            return await self.post("confirm", {"items": {t["id"]: t["review_hash"] for t in shown}})

        async def match_all(self):
            matches = (await self.status())["matches"]
            pairs = {m["old_id"]: m["new_id"] for m in matches if m["new_id"]}
            keep = [m["old_id"] for m in matches if not m["new_id"]]
            return await self.post("match", {"replaced_by": pairs, "keep": keep})

        async def nodes(self):
            return {n["uri"].removeprefix(NS): n for n in (await client.get(f"{base}/graph")).json()["nodes"]}

        async def patch(self, name, **body):
            return await client.patch(f"{base}/classes/{quote(NS + name, safe='')}", json=body)

        async def delete(self, name):
            return await client.delete(f"{base}/classes/{quote(NS + name, safe='')}")

        async def create(self, **body):
            return await client.post(f"{base}/classes", json=body)

        async def load(self, turtle):
            return await client.post(f"{base}/import", files={"file": ("a.ttl", turtle)})

        async def export(self, fmt="ttl"):
            response = await client.get(f"{base}/export", params={"format": fmt})
            assert response.status_code == 200, response.text
            return response.text

        async def graph(self):
            return Graph().parse(data=await self.export())

        async def map(self):
            response = await client.get(f"{base}/auto-ontology/column-map")
            return list(csv.DictReader(io.StringIO(response.text)))

        async def registry(self, content):
            return await client.post(
                f"{base}/auto-ontology/registry", files={"file": ("registry.json", json.dumps(content))}
            )

    return Here()


# --- Reading and adding ---


async def test_reading_changes_nothing_in_the_ontology(here):
    assert await here.read() == {"status": "ok", "terms": 4}
    assert await here.nodes() == {}
    status = await here.status()
    assert (status["problem"], status["error"], status["reading"]) == (None, "", False)
    assert status["deployment"] == "http://auto-ontology.test:3000"
    states = {}
    for item in status["items"]:
        states.setdefault(item["state"], set()).add(item["name"])
    assert states["held"] >= {"Customer Information", "Loyalty Tier"}
    assert states["blocked"] == {
        "Customer Account Details", "Account Number", "City", "Currency", "Opened At"
    }


async def test_terms_and_columns_get_addresses_of_their_own(here):
    await here.read()
    await here.add_all()
    nodes = await here.nodes()
    assert set(nodes) == {
        "Invoice", "InvoiceDueDate", "InvoiceInvoiceNumber", "InvoiceIssuedDate",
        "InvoiceTotalAmount", "SupportTicket", "SupportTicketSubject", "SupportTicketTicketID",
    }
    due = nodes["InvoiceDueDate"]
    assert (due["label"], due["node_type"]) == ("Due Date", "concept")
    assert due["definition"] == "Date by which the invoice payment is due."
    assert due["from_auto_ontology"] == {
        "kind": "column", "read_only": True, "columns": ["shop.billing.invoice.due_on"]
    }
    g = await here.graph()
    assert (URIRef(NS + "InvoiceDueDate"), SKOS.related, URIRef(NS + "Invoice")) in g
    assert (URIRef(NS + "InvoiceDueDate"), RDF.type, SKOS.Concept) in g


async def test_two_columns_called_status_get_two_addresses(here):
    here.ao.column("Invoice", "Due Date")["name"] = "Status"
    here.ao.column("Support Ticket", "Subject")["name"] = "Status"
    await here.read()
    await here.add_all()
    nodes = await here.nodes()
    assert nodes["InvoiceStatus"]["label"] == nodes["SupportTicketStatus"]["label"] == "Status"
    await here.export()
    rows = [(r["table"], r["column"]) for r in await here.map() if r["term"].endswith("Status")]
    assert sorted(rows) == [("invoice", "due_on"), ("support_ticket", "subject")]


async def test_two_tables_called_customer_stay_apart(here):
    here.ao.certify_everything()
    here.ao.remove_pii_tags()
    for schema in ("crm", "billing"):
        name = {"crm": "Customer Information", "billing": "Customer Account Details"}[schema]
        here.ao.term(name)["name"] = "Customer"
    await here.read()
    await here.add_all()
    items = await here.items()
    assert items["crm.customer"]["uri"] != items["billing.customer"]["uri"]
    assert {items["crm.customer"]["uri"], items["billing.customer"]["uri"]} == {
        NS + "Customer", NS + "CustomerConcept"
    }


async def test_nothing_joins_a_term_that_is_here(here):
    await here.load(
        f"@prefix skos: <{SKOS}> . <{NS}Invoice> a skos:Concept ; skos:prefLabel 'Invoice' ."
    )
    await here.create(label="Support ticket", uri="supportticket")
    await here.read()
    items = await here.items()
    assert items["billing.invoice"]["same_name"] == [NS + "Invoice"]
    await here.add_all()
    nodes = await here.nodes()
    assert "definition" not in nodes["Invoice"] or nodes["Invoice"]["definition"] == ""
    assert nodes["InvoiceConcept"]["definition"].startswith("Information about the invoices")
    assert nodes["supportticket"]["node_type"] == "class"
    assert nodes["SupportTicketConcept"]["node_type"] == "concept"


async def test_an_exported_term_that_is_gone_is_not_brought_back(here):
    await here.load(
        f"@prefix skos: <{SKOS}> . <{NS}Invoice> a skos:Concept ; skos:prefLabel 'Invoice' ."
    )
    await here.export()
    await here.delete("Invoice")
    await here.read()
    await here.add_all()
    assert "InvoiceConcept" in await here.nodes()
    assert (URIRef(NS + "Invoice"), OWL.deprecated, Literal(True)) in await here.graph()


async def test_a_column_comes_in_only_with_its_term(here):
    await here.read()
    refused = await here.add("billing.customer.credit_limit")
    assert refused.status_code == 409 and "only with the term" in refused.json()["message"]
    assert (await here.add("billing.invoice")).status_code == 200
    assert (await here.add("billing.invoice.due_on")).status_code == 200


@pytest.mark.parametrize("name", ["billing.customer", "crm.customer", "crm.customer.city"])
async def test_what_is_blocked_or_held_cannot_be_added(here, name):
    await here.read()
    assert (await here.add(name)).status_code == 409
    assert await here.nodes() == {}


# --- What a person has to see first ---


async def test_a_confirmation_lets_a_held_term_in(here):
    await here.read()
    before = await here.items()
    assert before["crm.customer.loyalty_tier"]["text_withheld"]
    assert before["crm.customer.loyalty_tier"]["definition"] == ""
    assert before["crm.customer"]["pii_columns"][1] == "shop.crm.customer.email"
    names = ("crm.customer", "crm.customer.email", "crm.customer.loyalty_tier")
    assert (await here.confirm(*names)).json() == {"count": 3}
    assert (await here.add(*names)).status_code == 200
    assert "ZqSilver" in (await here.nodes())["CustomerInformationLoyaltyTier"]["definition"]

    await here.read()  # The same text and reasons: the confirmation still holds.
    assert (await here.items())["crm.customer.loyalty_tier"]["state"] == "in"


async def test_only_what_was_shown_can_be_confirmed(here):
    await here.read()
    item = (await here.items())["crm.customer.loyalty_tier"]
    refused = await here.post("confirm", {"items": {item["id"]: item["text_hash"]}})
    assert refused.status_code == 409
    here.ao.column("Customer Information", "Loyalty Tier")["description"] = "Another, ZqGold."
    assert (await here.post("texts", {"ids": [item["id"]]})).status_code == 409


async def test_a_new_text_or_a_new_reason_needs_a_new_confirmation(here):
    await here.read()
    await here.confirm("crm.customer.loyalty_tier")
    assert (await here.items())["crm.customer.loyalty_tier"]["state"] == "new"
    column = here.ao.column("Customer Information", "Loyalty Tier")
    column["tags"] = [{"name": "PII"}]
    await here.read()
    held = (await here.items())["crm.customer.loyalty_tier"]
    assert (held["state"], held["text_withheld"], held["definition"]) == ("held", True, "")


async def test_no_sample_value_is_kept_anywhere(here, db, ontology_id, caplog):  # noqa: F811
    caplog.set_level(logging.DEBUG)
    here.ao.column("Support Ticket", "Subject")["name"] = "Zqsubject 1"
    result = await here.read()
    status = await here.status()
    await here.add("billing.invoice", "billing.invoice.due_on", "crm.support_ticket")
    await create_version(db, ontology_id)
    places = {
        "result": json.dumps(result), "status": json.dumps(status), "log": caplog.text,
        "map": json.dumps(await here.map()),
        **{fmt: await here.export(fmt) for fmt in ("ttl", "owl", "jsonld", "json")},
    }
    tables = await db.scalars(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))
    for table in tables.all():
        rows = await db.execute(
            text(f"SELECT row_to_json(t)::text FROM public.{table} t"
                 + (" WHERE ontology_id = :id" if table not in ("users", "ontologies", "alembic_version") else "")),
            {"id": ontology_id} if table not in ("users", "ontologies", "alembic_version") else {},
        )
        places[table] = "\n".join(rows.scalars())
    places["graph"] = str(await GraphService.get_graph(db, ontology_id))
    assert "Invoice" in places["auto_ontology_items"] and "Invoice" in places["graph"]
    # "ZQI" alone, in the definition of the invoice number, is no value.
    values = {
        str(value).lower()
        for tables in (s["tables"] for d in here.ao.model["data_layer"]["databases"] for s in d["schemas"])
        for table in tables for column in table["columns"] for value in column["sample_values"]
        if str(value).lower().startswith("zq")
    }
    assert {"zqsubject 1", "zqgold", "zqport", "zqi-1"} <= values
    assert {n for n, c in places.items() if any(v in c.lower() for v in values)} == set()
    assert {name for name, content in places.items() if TOKEN in content} == set()


async def test_no_export_or_version_holds_a_table_or_column(here, db, ontology_id):  # noqa: F811
    await here.read()
    await here.add_all()
    version = await create_version(db, ontology_id)
    exports = [await here.export(fmt) for fmt in ("ttl", "owl", "jsonld", "json")]
    for content in [*exports, json.dumps(version.snapshot_jsonld)]:
        assert "InvoiceDueDate" in content
        for name in ("due_on", "invoice_no", "support_ticket", "billing"):
            assert name not in content


async def test_the_language_model_does_not_get_these_terms(here, db, ontology_id):  # noqa: F811
    await here.create(label="Pump")
    await here.read()
    await here.add_all()
    assert await GraphService.get_class_uris(db, ontology_id) == [NS + "Pump"]
    drafted = {"classes": [{"uri": "Invoice", "label": "Invoice", "description": "A bill."}]}
    await GraphService.build_from_llm_output(db, ontology_id, drafted, NS)
    await db.commit()
    nodes = await here.nodes()
    assert nodes["InvoiceClass"]["description"] == "A bill."
    assert nodes["Invoice"]["description"] == ""


# --- Certified text is read-only ---


async def test_a_certified_text_cannot_be_changed_here(here):
    await here.read()
    await here.add_all()
    before = (await here.nodes())["Invoice"]
    for change in ({"label": "Bill"}, {"definition": "Another."}, {"definition": ""}):
        refused = await here.patch("Invoice", synonyms=["Bill"], **change)
        assert refused.status_code == 409 and "Change them there" in refused.json()["message"]
    assert (await here.nodes())["Invoice"] == before
    same = {"label": before["label"], "definition": before["definition"]}
    assert (await here.patch("Invoice", synonyms=["Bill"], description="Ours.", **same)).status_code == 200
    after = (await here.nodes())["Invoice"]
    assert (after["synonyms"], after["description"]) == (["Bill"], "Ours.")


async def test_its_address_is_kept_after_a_delete(here, db, ontology_id):  # noqa: F811
    await here.read()
    await here.add_all()
    term = (await here.nodes())["Invoice"]
    await here.delete("Invoice")
    assert (await here.create(uri="invoice", label="Invoice")).status_code == 409
    assert (await here.load(
        f"@prefix skos: <{SKOS}> . <{NS}Invoice> a skos:Concept ; skos:prefLabel 'Shoe' ."
    )).json()["concepts_imported"] == 0
    drafted = {"classes": [{"uri": "Invoice", "label": "Invoice"}]}
    await GraphService.build_from_llm_output(db, ontology_id, drafted, NS)
    await db.commit()
    assert "InvoiceClass" in await here.nodes()

    # Undo brings the same term back.
    back = await here.create(
        uri=term["uri"], label=term["label"], definition=term["definition"], node_type="concept"
    )
    assert back.status_code == 201, back.text
    assert (await here.items())["billing.invoice"]["state"] == "in"

    await here.delete("Invoice")
    assert (await here.items())["billing.invoice"]["state"] == "removed"
    assert (await here.add("billing.invoice")).status_code == 200
    assert "Invoice" in await here.nodes()


# --- Reading again ---


async def test_a_changed_text_waits_for_a_person(here):
    await here.read()
    await here.add_all()
    await here.patch("Invoice", synonyms=["Bill"])
    here.ao.term("Invoice").update(name="Sales Invoice", description="A request for payment.")
    await here.read()
    item = (await here.items())["billing.invoice"]
    assert (item["state"], item["name"], item["label_here"]) == ("changed", "Sales Invoice", "Invoice")
    assert (await here.nodes())["Invoice"]["label"] == "Invoice"

    stale = await here.post("accept", {"items": {item["id"]: "0" * 64}})
    assert stale.status_code == 409
    assert (await here.post("accept", {"items": {item["id"]: item["text_hash"]}})).status_code == 200
    node = (await here.nodes())["Invoice"]
    assert (node["label"], node["definition"]) == ("Sales Invoice", "A request for payment.")
    assert node["synonyms"] == ["Bill"]
    g = await here.graph()
    assert (URIRef(NS + "InvoiceDueDate"), SKOS.related, URIRef(NS + "Invoice")) in g


async def test_a_changed_text_that_quotes_a_value_is_seen_first(here):
    await here.read()
    await here.add_all()
    here.ao.column("Support Ticket", "Subject")["description"] = "Such as Zqsubject 1."
    await here.read()
    item = (await here.items())["crm.support_ticket.subject"]
    assert (item["state"], item["definition"]) == ("held", "")
    assert (await here.confirm("crm.support_ticket.subject")).status_code == 200
    item = (await here.items())["crm.support_ticket.subject"]
    assert item["state"] == "changed"
    assert (await here.post("accept", {"items": {item["id"]: item["text_hash"]}})).status_code == 200


async def test_a_lost_certification_changes_nothing_here(here):
    await here.read()
    await here.add_all()
    before = await here.nodes()
    here.ao.term("Invoice").update(name="Draft", description="Draft.", name_certified=False)
    await here.read()
    assert (await here.items())["billing.invoice"]["state"] == "uncertified"
    assert await here.nodes() == before
    assert (await here.patch("Invoice", label="Mine")).status_code == 409


async def test_a_restored_version_is_compared_with_what_is_certified(here, db, ontology_id):  # noqa: F811
    await here.read()
    await here.create(label="Pump")
    before = await create_version(db, ontology_id)
    await here.add_all()
    with_old_text = await create_version(db, ontology_id)
    here.ao.term("Invoice")["name"] = "Sales Invoice"
    await here.read()
    item = (await here.items())["billing.invoice"]
    await here.post("accept", {"items": {item["id"]: item["text_hash"]}})

    await rollback_version(db, ontology_id, with_old_text.id)
    await db.commit()
    assert (await here.items())["billing.invoice"]["state"] == "changed"
    await rollback_version(db, ontology_id, before.id)
    await db.commit()
    item = (await here.items())["billing.invoice"]
    assert (item["state"], item["uri"]) == ("removed", NS + "Invoice")
    assert (await here.add("billing.invoice")).status_code == 200
    assert (await here.nodes())["Invoice"]["label"] == "Sales Invoice"


async def test_a_failed_reading_keeps_the_last_one(here):
    await here.read()
    before = (await here.status())["items"]
    here.ao.terms.append(here.ao.terms[0])
    assert await here.read() == {"status": "error"}
    status = await here.status()
    assert "changed during the reading" in status["error"]
    assert (status["items"], status["reading"]) == (before, False)


# --- After a reset ---


async def everything(here):
    """Every term and column in, however it is tagged."""
    here.ao.certify_everything()
    await here.read()
    held = [n for n, i in (await here.items()).items() if i["state"] == "held"]
    assert (await here.confirm(*held)).status_code == 200
    await here.add_all()
    items = await here.items()
    assert {i["state"] for i in items.values()} == {"in"} and len(items) == 22
    return {name: i["uri"] for name, i in items.items()}


@pytest.mark.parametrize(
    ("state", "without"),
    [("after_reset", set()), ("source_readded", {"crm.customer.city"})],
)
async def test_every_address_follows_its_column(here, state, without):
    addresses = await everything(here)
    nodes = await here.nodes()
    here.ao.load(state)
    await here.read()
    assert await here.nodes() == nodes
    status = await here.status()
    assert status["waiting"] == 22
    assert all(m["by_column"] for m in status["matches"] if m["new_id"])

    # Until it is answered, nothing new gets an address, and the export still works.
    here.ao.certify_everything()
    await here.read()
    refused = await here.add("billing.invoice")
    assert refused.status_code == 409
    assert "deprecated" not in await here.export()

    assert (await here.match_all()).status_code == 200
    items = await here.items()
    assert {n: i["uri"] for n, i in items.items()} == addresses
    assert {n for n, i in items.items() if i["state"] == "detached"} == without
    def ours(terms):
        return {n: {**t, "from_auto_ontology": None} for n, t in terms.items()}

    assert ours(await here.nodes()) == ours(nodes)
    assert (await here.status())["waiting"] == 0
    for item in items.values():
        if item["kind"] == "column":
            assert item["parent_id"] in {i["id"] for i in items.values()}


async def test_after_a_reset_nothing_is_certified_and_the_text_stays(here):
    await everything(here)
    nodes = await here.nodes()
    here.ao.load("after_reset")
    await here.read()
    await here.match_all()
    assert {i["state"] for i in (await here.items()).values()} == {"uncertified"}
    assert await here.nodes() == nodes


async def test_a_table_with_the_same_name_is_no_suggestion(here):
    await everything(here)
    here.ao.load("source_readded")
    gone = here.ao.term("Customer")["id"]  # crm.customer is not read in again
    here.ao.terms = [t for t in here.ao.terms if t["id"] != gone]
    await here.read()
    status = await here.status()
    tables = {i["id"]: i["tables"] for i in status["items"]}
    answers = {tables[m["old_id"]][0]: m["new_id"] for m in status["matches"] if tables[m["old_id"]]}
    assert answers["shop.crm.customer"] is None
    assert tables[answers["shop.billing.customer"]] == ["shop.billing.customer"]


async def test_a_term_that_nothing_replaces_becomes_ours(here):
    await here.read()
    await here.add_all()
    gone = here.ao.term("Invoice")["id"]
    here.ao.terms = [t for t in here.ao.terms if t["id"] != gone]
    await here.read()
    assert (await here.patch("Invoice", label="Bill")).status_code == 409
    await here.match_all()
    assert (await here.patch("Invoice", label="Bill")).status_code == 200
    assert (await here.nodes())["Invoice"]["from_auto_ontology"]["read_only"] is False
    # It comes back: Auto Ontology's text is compared with ours again.
    here.ao.load("certified")
    await here.read()
    assert (await here.items())["billing.invoice"]["state"] == "changed"


async def test_wrong_answers_are_refused(here):
    await everything(here)
    here.ao.load("after_reset")
    await here.read()
    status = await here.status()
    kinds = {i["id"]: i["kind"] for i in status["items"]}
    terms = [m for m in status["matches"] if kinds[m["old_id"]] == "term"]
    column = next(m for m in status["matches"] if kinds[m["old_id"]] == "column")
    a, b = terms[:2]
    for body in (
        {},
        {"replaced_by": {a["old_id"]: a["new_id"], b["old_id"]: a["new_id"]}},
        {"replaced_by": {a["old_id"]: a["new_id"]}, "keep": [a["old_id"]]},
        {"replaced_by": {a["old_id"]: column["new_id"]}},
        {"replaced_by": {a["old_id"]: b["old_id"]}},
    ):
        assert (await here.post("match", body)).status_code == 409, body
    assert (await here.status())["waiting"] == 22


# --- The column map ---


async def test_the_map_has_every_column_once(here):
    addresses = await everything(here)
    assert await here.map() == []
    assert (await here.status())["map_not_exported"] == 18
    await here.export()
    rows = await here.map()
    found = {f"{r['schema']}.{r['table']}.{r['column']}": r["term"] for r in rows}
    assert len(rows) == len(found) == 21
    assert {n: u for n, u in found.items() if n in addresses} == {
        n: u for n, u in addresses.items() if n.count(".") == 2
    }
    # Foreign keys mean what they point to.
    assert found["billing.customer.crm_customer_id"] == addresses["crm.customer.customer_id"]
    assert found["crm.support_ticket.customer_id"] == addresses["crm.customer.customer_id"]
    assert found["billing.invoice.account_no"] == addresses["billing.customer.account_no"]
    assert all(r["database"] == "shop" and r["column_id"] for r in rows)


# --- Addresses from SDC_Agents ---


def registry(here, **entries):
    """A registry as SDC_Agents 4.11.1 writes it."""
    found = {}
    for slug, (term, changes) in entries.items():
        detail = here.ao.term(term)
        schemas = {s["id"]: s["schema_name"] for s in here.ao.schemas["schemas"]}
        found[NS + slug.replace("_", "-")] = {
            "ao_id": detail["id"], "slug": slug.replace("_", "-"), "included": True,
            "exported_hash": "x", "exported_at": "2026-12-30T17:00:00+00:00", "exported_label": term,
            "tables": [t["name"] for t in detail["tables"]],
            "table_ids": [t["id"] for t in detail["tables"]],
            "schemas": [schemas[t["schema_id"]] for t in detail["tables"]],
        } | changes
    return {"version": 1, "namespace": NS, "origin": "http://localhost:3000", "entries": found}


async def test_addresses_from_sdc_agents_are_kept(here):
    content = registry(
        here, invoice_1=("Invoice", {}), old_ticket=("Support Ticket", {"included": False})
    )
    done = await here.registry(content)
    assert done.json() == {"addresses": 2, "deprecated": 1, "left_out": []}
    assert (await here.registry(content)).json()["addresses"] == 0  # twice changes nothing
    await here.read()
    assert (await here.add("billing.invoice", "billing.invoice.due_on")).status_code == 200
    assert set(await here.nodes()) == {"invoice-1", "InvoiceDueDate"}
    g = await here.graph()
    assert (URIRef(NS + "old-ticket"), OWL.deprecated, Literal(True)) in g
    assert (URIRef(NS + "invoice-1"), OWL.deprecated, None) not in g


async def test_addresses_from_sdc_agents_survive_a_reset(here):
    await here.registry(registry(here, invoice_1=("Invoice", {})))
    here.ao.load("after_reset")
    here.ao.certify_everything()
    here.ao.remove_pii_tags()
    await here.read()
    assert (await here.add("billing.invoice")).status_code == 409
    found = (await here.status())["matches"][0]
    assert found["new_id"] and not found["by_column"]
    await here.match_all()
    assert (await here.add("billing.invoice")).status_code == 200
    assert set(await here.nodes()) == {"invoice-1"}


async def test_addresses_from_sdc_agents_4_10_are_kept(here):
    """Its registry has the names of the tables, without their ids and schemas."""
    content = registry(here, invoice_1=("Invoice", {}), ticket_1=("Support Ticket", {}))
    for entry in content["entries"].values():
        del entry["table_ids"], entry["schemas"]
    assert (await here.registry(content)).json()["addresses"] == 2
    await here.read()
    assert (await here.add("billing.invoice")).status_code == 200
    here.ao.load("after_reset")
    await here.read()
    found = {m["old_id"]: m for m in (await here.status())["matches"]}
    assert len(found) == 2 and all(m["new_id"] for m in found.values())
    await here.match_all()
    assert set(await here.nodes()) == {"invoice-1"}
    items = await here.items()
    assert items["billing.invoice"]["uri"] == NS + "invoice-1"
    assert items["crm.support_ticket"]["uri"] == NS + "ticket-1"


async def test_a_vocabulary_that_was_imported_as_a_file_is_the_same_term(here):
    await here.load(
        f"@prefix skos: <{SKOS}> . <{NS}invoice-1> a skos:Concept ; skos:prefLabel 'Invoice' ; "
        "skos:definition 'An older definition.' ."
    )
    await here.registry(registry(here, invoice_1=("Invoice", {})))
    await here.read()
    item = (await here.items())["billing.invoice"]
    assert (item["state"], item["uri"]) == ("changed", NS + "invoice-1")


@pytest.mark.parametrize(
    ("content", "says"),
    [
        ({"a": 1}, "not the registry"), ([], "not the registry"),
        ({"namespace": NS, "entries": {}}, "no addresses"),
        ({"namespace": "https://other.test/", "entries": {"https://other.test/a": {}}}, "must be the same"),
    ],
)
async def test_a_registry_that_does_not_fit_is_refused(here, content, says):
    refused = await here.registry(content)
    assert refused.status_code == 409 and says in refused.json()["message"]


async def test_the_worker_is_asked_once(here, monkeypatch):
    asked = []
    monkeypatch.setattr(task.read_auto_ontology_task, "delay", asked.append)
    assert (await here.post("read", {"version": " 1.5.0 "})).status_code == 202
    assert (await here.post("read", {})).status_code == 409
    status = await here.status()
    assert (status["reading"], status["stated_version"], asked) == (True, "1.5.0", [str(here.id)])


async def test_a_long_reading_is_not_taken_for_a_stalled_one(here, db, ontology_id, monkeypatch):  # noqa: F811
    start = importer._now()
    at = lambda minutes: monkeypatch.setattr(  # noqa: E731
        importer, "_now", lambda: start + timedelta(minutes=minutes)
    )
    at(0)
    await importer.start_reading(db, ontology_id, None)
    for minutes in range(4, 61, 4):
        at(minutes)
        assert (await here.status())["reading"]
        await importer.note_progress(db, ontology_id, minutes, 1000)
    with pytest.raises(importer.ImportRefused):
        await importer.start_reading(db, ontology_id, None)
    at(66)
    assert not (await here.status())["reading"]
    await importer.start_reading(db, ontology_id, None)
