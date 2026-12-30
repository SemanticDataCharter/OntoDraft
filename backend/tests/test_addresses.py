"""One place gives out addresses."""

import pytest

from app.models.ontology import ExportedTerm
from app.services.graph_service import GraphNode, TermIndex
from app.utils.addresses import address_from_label, is_valid_address, resolve_address

NS = "https://d.test/p#"


@pytest.mark.parametrize(("label", "name"), [
    ("water pump", "WaterPump"),
    ("Global Positioning System (GPS)", "GlobalPositioningSystemGPS"),
    ("Pressão arterial", "PressãoArterial"),
    ("24-hour reading", "_24HourReading"),
])
def test_an_address_from_a_label(label, name):
    assert address_from_label(label, NS) == NS + name
    assert is_valid_address(NS + name)


def test_a_label_without_letters_gives_no_address():
    with pytest.raises(ValueError):
        address_from_label("???", NS)


def test_signs_that_an_address_cannot_hold_are_left_out():
    assert resolve_address("Pump<1>|a", NS) == NS + "Pump1a"
    assert resolve_address("<>", NS) == ""
    assert not is_valid_address("https://d.test/a b")
    assert not is_valid_address("Pump")


def index(*nodes: tuple[str, str], gone: tuple[str, str, str] | None = None) -> TermIndex:
    exported = {}
    if gone:
        name, rdf_type, label = gone
        exported[NS + name] = ExportedTerm(uri=NS + name, rdf_type=rdf_type, label=label, synonyms=["P"])
    return TermIndex(
        nodes={NS + n: GraphNode(uri=NS + n, label=n, node_type=kind) for n, kind in nodes},
        exported=exported,
    )


def test_a_free_address_is_given_as_asked():
    assert index().address_for(NS + "Pump", "class", "Pump") == NS + "Pump"


def test_the_same_kind_in_other_capitals_is_the_same_term():
    assert index(("Pump", "class")).address_for(NS + "PUMP", "class", "Pump") == NS + "Pump"


def test_another_kind_gets_an_address_of_its_own_and_keeps_it():
    terms = index(("Owner", "class"))
    given = terms.address_for(NS + "owner", "property", "owner")
    assert given == NS + "ownerProperty"
    terms.add(GraphNode(uri=given, label="owner", node_type="property"))
    assert terms.address_for(NS + "owner", "property", "owner") == given


def test_an_exported_address_goes_back_to_its_own_term_only():
    terms = index(gone=("Pump", "owl:Class", "Water pump"))
    assert terms.address_for(NS + "Pump", "class", "water pump") == NS + "Pump"
    assert terms.address_for(NS + "Pump", "class", "P") == NS + "Pump"
    assert terms.address_for(NS + "pump", "class", "Shoe") == NS + "pumpClass"
    assert terms.address_for(NS + "Pump", "property", "Water pump") == NS + "PumpProperty"
