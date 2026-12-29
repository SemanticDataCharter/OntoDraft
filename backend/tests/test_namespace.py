"""The namespace rules, and the shapes that must accept what the exporter writes."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError
from pyshacl import validate
from rdflib import Graph

from app.schemas.ontology import OntologyCreate, OntologyUpdate
from app.services.export_service import _export_rdf
from app.services.graph_service import GraphData, GraphEdge, GraphNode


@pytest.mark.parametrize(
    ("given", "stored"),
    [
        ("https://data.acme.test/pumps", "https://data.acme.test/pumps#"),
        ("https://data.acme.test/pumps#", "https://data.acme.test/pumps#"),
        (" https://data.acme.test/pumps/ ", "https://data.acme.test/pumps/"),
    ],
)
def test_namespace_ends_in_a_separator(given, stored):
    assert OntologyCreate(name="Pumps", namespace_uri=given).namespace_uri == stored
    assert OntologyUpdate(namespace_uri=given).namespace_uri == stored


@pytest.mark.parametrize("bad", ["", "   ", "pumps", "acme.test/pumps#", "urn:x:y", "https://a b/c#"])
def test_namespace_must_be_an_absolute_http_address(bad):
    with pytest.raises(ValidationError):
        OntologyCreate(name="Pumps", namespace_uri=bad)


def test_namespace_is_required():
    with pytest.raises(ValidationError):
        OntologyCreate(name="Pumps")


def test_update_may_leave_the_namespace_out():
    assert OntologyUpdate(name="Pumps").namespace_uri is None


@pytest.mark.parametrize("label", ["", "feeds"])
def test_related_classes_are_not_orphans_and_unions_need_no_label(label):
    ns = "https://data.acme.test/pumps#"
    data = GraphData(
        nodes=[GraphNode(uri=ns + n, label=n) for n in ("Pump", "Motor", "Valve", "Loner")],
        edges=[
            GraphEdge(source_uri=ns + "Valve", target_uri=ns + "Pump", edge_type="RELATED_TO", label=label),
            GraphEdge(source_uri=ns + "Motor", target_uri=ns + "Pump", edge_type="RELATED_TO", label=label),
        ],
    )
    graph = Graph().parse(data=_export_rdf(data, fmt="ttl", namespace_uri=ns), format="turtle")
    shapes = Graph().parse(Path(__file__).parent.parent / "shapes.ttl", format="turtle")
    _, _, report = validate(graph, shacl_graph=shapes, advanced=True)
    orphaned = report.split("orphaned")
    assert len(orphaned) == 2, "only the class with no relationships is an orphan"
    assert "Loner" in report
    assert "rdfs:label" not in report.replace("Loner", "")
