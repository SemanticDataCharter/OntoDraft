"""What is read from Auto Ontology 1.5.0, and what may come in.

The expected results were worked out by hand from the saved responses.
"""

from __future__ import annotations

import copy

import httpx
import pytest

from app.config import Settings
from app.services import auto_ontology
from app.services.auto_ontology import (
    AutoOntologyClient,
    AutoOntologyError,
    configuration_problem,
    quotes_a_value,
    read_everything,
)
from tests.auto_ontology_server import SETTINGS, SavedServer


@pytest.fixture()
def server():
    return SavedServer()


async def read(server):
    async with AutoOntologyClient(SETTINGS, transport=server) as client:
        reading = await read_everything(client)
    return reading, {
        (t.name, i.name if i is not t else None): i for t in reading.terms for i in (t, *t.children)
    }


async def test_what_may_come_in(server):
    reading, items = await read(server)
    assert len(reading.warnings) == 1 and reading.warnings[0].startswith("4 columns are tagged")
    assert {key for key, i in items.items() if not i.blocked and not i.holds} == {
        ("Customer Account Details", "Credit Limit"),  # though its term may not
        ("Customer Account Details", "paymentTermsDays"),
        ("Customer Information", "Signup Date"),
        ("Invoice", None),
        ("Invoice", "Due Date"),
        ("Invoice", "Invoice Number"),
        ("Invoice", "Issued Date"),
        ("Invoice", "Total Amount"),
        ("Support Ticket", None),
        ("Support Ticket", "Subject"),
        ("Support Ticket", "Ticket ID"),
    }
    assert {key: i.blocked for key, i in items.items() if i.blocked} == {
        ("Customer Account Details", None): ["no_definition"],
        ("Customer Account Details", "Account Number"): ["not_certified"],
        ("Customer Information", "City"): ["not_certified"],
        ("Invoice", "Currency"): ["not_certified"],
        ("Support Ticket", "Opened At"): ["not_certified"],
    }


async def test_no_notice_about_tags_without_tags(server):
    server.remove_pii_tags()
    async with AutoOntologyClient(SETTINGS, transport=server) as client:
        assert (await read_everything(client)).warnings == []


async def test_what_a_person_has_to_see_first(server):
    _, items = await read(server)
    assert {key: i.holds for key, i in items.items() if i.holds and not i.blocked} == {
        ("Customer Information", None): ["pii"],
        ("Customer Information", "Customer ID"): ["pii"],
        ("Customer Information", "Email Address"): ["pii"],
        ("Customer Information", "Full Name"): ["pii"],
        ("Customer Information", "Loyalty Tier"): ["quotes_a_value"],
        ("Support Ticket", "Priority Level"): ["quotes_a_value"],
    }
    assert items["Customer Information", None].pii_columns == [
        "shop.crm.customer.customer_id", "shop.crm.customer.email", "shop.crm.customer.full_name"
    ]


async def test_where_each_thing_comes_from(server):
    _, items = await read(server)
    assert [str(c) for c in items["Customer Information", "Customer ID"].columns] == [
        "shop.crm.customer.customer_id",  # the column itself, then its foreign keys
        "shop.billing.customer.crm_customer_id",
        "shop.crm.support_ticket.customer_id",
    ]
    assert [t.names for t in items["Customer Account Details", None].tables] == [
        ("shop", "billing", "customer", "")
    ]
    assert len(items["Customer Information", None].columns) == 6


async def test_after_a_reset_nothing_is_certified(server):
    server.load("after_reset")
    reading, _ = await read(server)
    assert all("not_certified" in i.blocked for i in reading.items())


async def test_a_text_is_checked_against_every_column_of_its_table(server):
    # The value belongs to another column than the definition.
    server.column("Invoice", "Total Amount")["description"] = "The total, like that of zqi-3."
    # A foreign key has no attribute of its own, so only the export has its values.
    server.term("Invoice")["description"] = "An invoice such as the one of ZQA-2."
    _, items = await read(server)
    assert items["Invoice", "Total Amount"].holds == ["quotes_a_value"]
    assert items["Invoice", None].holds == ["quotes_a_value"]


async def test_a_name_or_a_synonym_can_quote_a_value_too(server):
    server.column("Support Ticket", "Subject")["name"] = "Zqsubject 1"
    server.term("Support Ticket")["synonyms"] = ["Zqsubject 2"]
    _, items = await read(server)
    assert items["Support Ticket", "Zqsubject 1"].holds == ["quotes_a_value"]
    assert items["Support Ticket", None].holds == ["quotes_a_value"]


async def test_placeholders_do_not_come_in(server):
    for term in server.model["semantic_layer"]["terms"]:
        if term["name"] == "Invoice":
            term["generation_status"] = "fallback"
    _, items = await read(server)
    assert items["Invoice", None].blocked == ["placeholder"]


async def test_without_the_export_no_term_comes_in(server):
    server.may_export = False
    reading, items = await read(server)
    assert "may not export the model" in reading.warnings[0]
    assert items["Invoice", None].blocked == ["placeholder_unknown"]


async def test_long_lists_are_read_to_the_end(server):
    for number in range(230):
        server.copy_column("Invoice", "Due Date", id=f"extra-{number}", name=f"Extra {number}")
    template = server.term("Support Ticket")
    for number in range(120):
        new = copy.deepcopy(template) | {"id": f"term-{number}", "name": f"Term {number}"}
        server.terms.append({"id": new["id"], "name": new["name"]})
        server.details[new["id"]] = new
        server.columns[new["id"]] = server.queries[new["id"]] = []
    reading, items = await read(server)
    assert len(reading.terms) == 124
    assert len(items["Invoice", None].children) == 235


async def test_a_list_that_changes_on_the_way_is_an_error(server):
    # A term that is skipped would look as if it had been deleted.
    server.terms.append(server.terms[0])
    with pytest.raises(AutoOntologyError, match="changed during the reading"):
        await read(server)


async def test_attributes_from_queries_are_counted_and_their_tags_seen(server):
    server.queries[server.term("Invoice")["id"]] = [{"id": "q", "tags": [{"name": "PII"}]}]
    reading, items = await read(server)
    assert reading.from_queries == 1
    assert items["Invoice", None].holds == ["pii"]


@pytest.mark.parametrize(
    ("answer", "says"),
    [
        (httpx.Response(401, json={}), "refused the token"),
        (httpx.Response(500, text="Traceback: secret"), r"an error \(500\)"),
        (httpx.Response(302, headers={"location": "https://elsewhere.test"}), "redirect"),
        (httpx.Response(200, text="<html>"), "not from Auto Ontology's API"),
        (httpx.ConnectError("no"), "could not be reached at auto-ontology.test"),
        (httpx.ReadTimeout("no"), "did not answer in time"),
    ],
)
async def test_what_went_wrong_is_said_without_details_of_the_answer(answer, says):
    asked = []

    def respond(request):
        asked.append(request.url.host)
        if isinstance(answer, Exception):
            raise answer
        return answer

    client = AutoOntologyClient(SETTINGS, transport=httpx.MockTransport(respond))
    with pytest.raises(AutoOntologyError, match=says) as error:
        await read_everything(client)
    assert "secret" not in str(error.value) and "test-token" not in str(error.value)
    assert asked == ["auto-ontology.test"]


def settings_for(url, token="x"):
    return Settings(_env_file=None, AUTO_ONTOLOGY_URL=url, AUTO_ONTOLOGY_TOKEN=token)


def test_localhost_is_explained_inside_a_container(monkeypatch):
    monkeypatch.setattr(auto_ontology, "_in_a_container", lambda: True)
    assert "host.docker.internal" in configuration_problem(settings_for("http://localhost:3000"))
    assert configuration_problem(settings_for("http://host.docker.internal:3000")) is None
    monkeypatch.setattr(auto_ontology, "_in_a_container", lambda: False)
    assert configuration_problem(settings_for("http://localhost:3000")) is None


def test_settings_that_are_missing_or_wrong():
    assert "ONTODRAFT_AUTO_ONTOLOGY_TOKEN" in configuration_problem(settings_for("http://a.test", ""))
    for url in ("a.test", "ftp://a.test", "http://me:secret@a.test", "http://a.test/?x=1"):
        with pytest.raises(ValueError):
            settings_for(url)
    assert "secret-token" not in repr(settings_for("http://a.test", "secret-token"))


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("Such as USD.", True), ("such as usd", True), ("The USDA list", False),
        ("In NY", False), ("Costs 10.5 now", True), ("Costs 110.5 now", False),
    ],
)
def test_a_value_is_found_as_a_whole_word(text, found):
    assert quotes_a_value(text, ["USD", "NY", 10.5]) is found
