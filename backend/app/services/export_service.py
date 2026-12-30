"""Export service for serialising ontology graphs to standard formats.

Converts the internal AGE graph representation to RDF (OWL/XML, Turtle,
JSON-LD) using rdflib, or to a plain JSON representation.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.services.graph_service import GraphData, GraphService, resolve_address

if TYPE_CHECKING:
    from rdflib import Namespace, URIRef

logger = logging.getLogger(__name__)

# Labels a RELATED_TO relationship has when nobody named it.
_UNNAMED_RELATION = {"", "related_to", "relatedto", "related to"}


async def export_ontology(
    session: AsyncSession,
    ontology_id: UUID,
    fmt: str,
    namespace_uri: str,
) -> str | bytes:
    """Export the ontology graph in the requested format.

    Supported formats:
        - ``"owl"``   -- RDF/XML (OWL)
        - ``"ttl"``   -- Turtle
        - ``"jsonld"`` -- JSON-LD
        - ``"json"``  -- Custom JSON (GraphData as dict)

    Args:
        session: Active async database session.
        ontology_id: UUID of the ontology.
        fmt: Target serialisation format.
        namespace_uri: Base namespace URI for the ontology.

    Returns:
        Serialised string (or bytes for XML) of the ontology.

    Raises:
        ValueError: If the format is not supported.
    """
    fmt = fmt.lower().strip()

    graph_data = await GraphService.get_graph(session, ontology_id)

    if fmt == "json":
        return _export_json(graph_data)

    return _export_rdf(graph_data, fmt, namespace_uri)


# ---------------------------------------------------------------------------
# JSON export
# ---------------------------------------------------------------------------

def _export_json(graph_data: GraphData) -> str:
    """Serialise GraphData to a plain JSON string."""
    payload = {
        "nodes": [
            {
                "uri": n.uri,
                "label": n.label,
                "description": n.description,
                "node_type": n.node_type,
                "properties": n.properties,
            }
            for n in graph_data.nodes
        ],
        "edges": [
            {
                "source_uri": e.source_uri,
                "target_uri": e.target_uri,
                "edge_type": e.edge_type,
                "label": e.label,
                "properties": e.properties,
            }
            for e in graph_data.edges
        ],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)


# ---------------------------------------------------------------------------
# RDF export via rdflib
# ---------------------------------------------------------------------------

def _export_rdf(
    graph_data: GraphData,
    fmt: str,
    namespace_uri: str,
) -> str:
    """Build an rdflib graph and serialise to the requested RDF format."""
    from rdflib import Graph, Literal, Namespace, URIRef
    from rdflib.namespace import OWL, RDF, RDFS, SKOS, XSD

    # Ensure namespace ends with # or /
    if not namespace_uri.endswith("#") and not namespace_uri.endswith("/"):
        namespace_uri += "#"

    NS = Namespace(namespace_uri)

    g = Graph()
    g.bind("owl", OWL)
    g.bind("rdfs", RDFS)
    g.bind("rdf", RDF)
    g.bind("xsd", XSD)
    g.bind("skos", SKOS)
    g.bind("onto", NS)

    # -- Add an Ontology declaration --
    onto_uri = URIRef(namespace_uri.rstrip("#").rstrip("/"))
    g.add((onto_uri, RDF.type, OWL.Ontology))

    # -- Nodes --
    # Properties are typed after the edges are read, because whether a
    # property is an object or a datatype property depends on its range.
    node_kinds: dict[URIRef, str] = {}
    property_uris: list[URIRef] = []
    property_types: dict[URIRef, str] = {}
    domains: dict[URIRef, list[URIRef]] = {}
    ranges: dict[URIRef, list[URIRef]] = {}

    def _add_property(prop: URIRef) -> None:
        if prop not in domains:
            property_uris.append(prop)
            domains[prop] = []
            ranges[prop] = []

    def _add_unique(values: list[URIRef], value: URIRef) -> None:
        if value not in values:
            values.append(value)

    for node in graph_data.nodes:
        node_uri = _resolve_uri(node.uri, NS)
        node_kinds[node_uri] = node.node_type

        if node.node_type == "property":
            _add_property(node_uri)
            property_types[node_uri] = (node.properties or {}).get("property_type", "")
            datatype = (node.properties or {}).get("range_datatype")
            if isinstance(datatype, str) and datatype.startswith("xsd:"):
                _add_unique(ranges[node_uri], XSD[datatype.split(":", 1)[1]])
        elif node.node_type == "individual":
            g.add((node_uri, RDF.type, OWL.NamedIndividual))
        else:
            g.add((node_uri, RDF.type, OWL.Class))

        if node.label:
            g.add((node_uri, RDFS.label, Literal(node.label)))
        if node.description:
            g.add((node_uri, RDFS.comment, Literal(node.description)))
        for synonym in node.synonyms:
            g.add((node_uri, SKOS.altLabel, Literal(synonym)))

    # -- Edges --
    for edge in graph_data.edges:
        source = _resolve_uri(edge.source_uri, NS)
        target = _resolve_uri(edge.target_uri, NS)
        edge_type = edge.edge_type.upper()

        if edge_type == "SUBCLASS_OF":
            g.add((source, RDFS.subClassOf, target))
        elif edge_type == "DOMAIN":
            _add_property(source)
            _add_unique(domains[source], target)
        elif edge_type == "RANGE":
            _add_property(source)
            if edge.target_uri.startswith("xsd:"):
                _add_unique(ranges[source], XSD[edge.target_uri.split(":", 1)[1]])
            else:
                _add_unique(ranges[source], target)
        elif edge_type == "HAS_PROPERTY" and node_kinds.get(target) == "property":
            # Class -> property: the class is a domain of the property.
            # (owl:hasKey means something else and takes an RDF list.)
            _add_property(target)
            _add_unique(domains[target], source)
        elif edge_type == "EQUIVALENT_TO":
            g.add((source, OWL.equivalentClass, target))
        elif edge_type == "DISJOINT_WITH":
            g.add((source, OWL.disjointWith, target))
        elif edge_type == "RELATED_TO" and edge.label.lower() in _UNNAMED_RELATION:
            # One property for all of these would say that any of the first
            # terms relates to any of the second. This keeps each pair.
            g.add((source, RDFS.seeAlso, target))
        else:
            # Named relations, HAS_PROPERTY between two classes, and custom
            # relationship types: model as an object property.
            default_name = "hasProperty" if edge_type == "HAS_PROPERTY" else edge.edge_type
            rel_uri = _resolve_uri(edge.label or default_name, NS)
            _add_property(rel_uri)
            if edge.label and edge_type != "RELATED_TO":
                g.add((rel_uri, RDFS.label, Literal(edge.label)))
            _add_unique(domains[rel_uri], source)
            _add_unique(ranges[rel_uri], target)

    # -- Properties --
    for prop in property_uris:
        prop_ranges = ranges[prop]
        stated_type = property_types.get(prop, "")
        is_datatype = all(str(r).startswith(str(XSD)) for r in prop_ranges) and (
            bool(prop_ranges) or stated_type == "datatype"
        )
        if stated_type == "annotation":
            rdf_type = OWL.AnnotationProperty
        else:
            rdf_type = OWL.DatatypeProperty if is_datatype else OWL.ObjectProperty
        g.add((prop, RDF.type, rdf_type))
        if not is_datatype:
            # A datatype among object ranges cannot be expressed; keep the classes.
            prop_ranges = [r for r in prop_ranges if not str(r).startswith(str(XSD))]
        _add_union(g, prop, RDFS.domain, domains[prop], OWL.Class)
        _add_union(g, prop, RDFS.range, prop_ranges, RDFS.Datatype if is_datatype else OWL.Class)

    # -- Serialise --
    format_map = {
        "owl": "xml",
        "ttl": "turtle",
        "jsonld": "json-ld",
    }
    rdf_format = format_map.get(fmt)
    if rdf_format is None:
        raise ValueError(
            f"Unsupported export format '{fmt}'. "
            f"Choose from: owl, ttl, jsonld, json"
        )

    serialised = g.serialize(format=rdf_format)

    logger.info(
        "Exported ontology %s as %s (%d bytes)",
        namespace_uri,
        fmt,
        len(serialised) if serialised else 0,
    )
    return serialised


def _add_union(g, subject, predicate, values, union_type) -> None:
    """Add ``subject predicate value``; for several values, use one owl:unionOf.

    Several rdfs:domain (or rdfs:range) triples mean the *intersection* of the
    classes in OWL, so a property used between several pairs of classes would
    otherwise claim that its subjects belong to all of them at once.
    """
    from rdflib import BNode
    from rdflib.collection import Collection
    from rdflib.namespace import OWL, RDF

    if not values:
        return
    if len(values) == 1:
        g.add((subject, predicate, values[0]))
        return
    union = BNode()
    members = BNode()
    Collection(g, members, list(values))
    g.add((union, RDF.type, union_type))
    g.add((union, OWL.unionOf, members))
    g.add((subject, predicate, union))


def _resolve_uri(uri_or_fragment: str, namespace: Namespace) -> "URIRef":
    """Resolve a URI string: if it looks like a full URI, use it directly;
    otherwise treat it as a fragment in the given namespace."""
    from rdflib import URIRef

    return URIRef(resolve_address(uri_or_fragment, str(namespace)))
