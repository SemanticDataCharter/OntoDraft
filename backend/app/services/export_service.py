"""Export service for serialising ontology graphs to standard formats.

Converts the internal AGE graph representation to RDF (OWL/XML, Turtle,
JSON-LD) using rdflib, or to a plain JSON representation.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.matching import TermMerge
from app.models.ontology import ExportedTerm, Ontology
from app.services.exported_terms import add_deprecated, record_export
from app.services.graph_service import GraphData, GraphService
from app.utils.addresses import as_namespace, resolve_address, same_address

if TYPE_CHECKING:
    from rdflib import Graph, Namespace, URIRef

logger = logging.getLogger(__name__)

# Labels a RELATED_TO relationship has when nobody named it.
_UNNAMED_RELATION = {"", "related_to", "relatedto", "related to"}


async def export_ontology(
    session: AsyncSession,
    ontology_id: UUID,
    fmt: str,
    namespace_uri: str,
) -> str | bytes:
    """Export what the graph holds now in the requested format.

    For snapshots and checks. A file for the user comes from
    :func:`export_for_download`, which also makes the addresses in it permanent.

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


async def export_for_download(session: AsyncSession, ontology: Ontology, fmt: str) -> str:
    """Export for use outside OntoDraft.

    From here on the addresses in the file may be used anywhere, so they are
    recorded. Terms of an earlier export that are gone are listed as deprecated.

    Raises:
        ValueError: If the format is not supported.
    """
    fmt = fmt.lower().strip()
    if fmt != "json" and fmt not in _RDF_FORMATS:
        raise ValueError(_unsupported(fmt))
    await GraphService.lock(session, ontology.id)
    graph_data = await GraphService.get_graph(session, ontology.id)
    g = _build_rdf(graph_data, ontology.namespace_uri)
    replaced = {uri: node.uri for node in graph_data.nodes for uri in node.replaces}
    gone = await record_export(session, ontology.id, as_namespace(ontology.namespace_uri), g, replaced)
    await session.execute(
        update(TermMerge).where(TermMerge.ontology_id == ontology.id).values(exported=True)
    )
    if fmt == "json":
        return _export_json(graph_data, gone)
    add_deprecated(g, gone)
    return _serialise(g, fmt)


async def record_earlier_exports(session: AsyncSession) -> None:
    """Treat every term of an ontology from before 4.2.0 as exported.

    Earlier versions did not record exports. A term kept as deprecated without
    need does no harm; an address in use elsewhere that comes to mean something
    else does.
    """
    waiting = (
        await session.scalars(select(Ontology.id).where(Ontology.exports_recorded.is_(False)))
    ).all()
    for ontology_id in waiting:
        try:
            ontology = await session.get(Ontology, ontology_id)
            await export_for_download(session, ontology, "ttl")
            ontology.exports_recorded = True
            await session.commit()
            logger.info("Recorded the terms of ontology %s as exported.", ontology_id)
        except Exception:
            # One damaged graph must not keep the others closed. Tried again at the next start.
            await session.rollback()
            logger.exception("Could not record the terms of ontology %s.", ontology_id)


# ---------------------------------------------------------------------------
# JSON export
# ---------------------------------------------------------------------------

def _export_json(graph_data: GraphData, gone: dict[str, ExportedTerm] | None = None) -> str:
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
    if gone:
        payload["deprecated"] = [
            {
                "uri": term.uri,
                "label": term.label,
                "description": term.description,
                "definition": term.definition,
                "synonyms": term.synonyms or [],
                "rdf_type": term.rdf_type,
            } | ({"replaced_by": term.replaced_by} if term.replaced_by else {})
            for term in gone.values()
        ]
    return json.dumps(payload, indent=2, ensure_ascii=False)


# ---------------------------------------------------------------------------
# RDF export via rdflib
# ---------------------------------------------------------------------------

def _export_rdf(graph_data: GraphData, fmt: str, namespace_uri: str) -> str:
    return _serialise(_build_rdf(graph_data, namespace_uri), fmt)


def _build_rdf(graph_data: GraphData, namespace_uri: str) -> Graph:
    """Build an rdflib graph."""
    from rdflib import Graph, Literal, Namespace, URIRef
    from rdflib.namespace import OWL, RDF, RDFS, SKOS, XSD

    namespace_uri = as_namespace(namespace_uri)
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
        elif node.node_type == "concept":
            g.add((node_uri, RDF.type, SKOS.Concept))
        else:
            g.add((node_uri, RDF.type, OWL.Class))

        if node.label:
            is_concept = node.node_type == "concept"
            g.add((node_uri, SKOS.prefLabel if is_concept else RDFS.label, Literal(node.label)))
        if node.description:
            g.add((node_uri, RDFS.comment, Literal(node.description)))
        if node.definition:
            g.add((node_uri, SKOS.definition, Literal(node.definition)))
        for synonym in node.synonyms:
            g.add((node_uri, SKOS.altLabel, Literal(synonym)))

    # A named relationship is exported as a property at an address made from its
    # name. It must not land on a term of another kind.
    other_kinds = {same_address(str(uri)) for uri, kind in node_kinds.items() if kind != "property"}

    def _relation_uri(name: str) -> URIRef:
        uri = _resolve_uri(name, NS)
        while same_address(str(uri)) in other_kinds:
            uri = URIRef(f"{uri}Relation")
        return uri

    # -- Edges --
    for edge in graph_data.edges:
        source = _resolve_uri(edge.source_uri, NS)
        target = _resolve_uri(edge.target_uri, NS)
        edge_type = edge.edge_type.upper()

        if edge_type == "SUBCLASS_OF":
            g.add((source, RDFS.subClassOf, target))
        elif edge_type == "BROADER":
            g.add((source, SKOS.broader, target))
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
            concepts = node_kinds.get(source) == node_kinds.get(target) == "concept"
            g.add((source, SKOS.related if concepts else RDFS.seeAlso, target))
        else:
            # Named relations, HAS_PROPERTY between two classes, and custom
            # relationship types: model as an object property.
            default_name = "hasProperty" if edge_type == "HAS_PROPERTY" else edge.edge_type
            rel_uri = _relation_uri(edge.label or default_name)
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

    return g


_RDF_FORMATS = {"owl": "xml", "ttl": "turtle", "jsonld": "json-ld"}


def _unsupported(fmt: str) -> str:
    return f"Unsupported export format '{fmt}'. Choose from: owl, ttl, jsonld, json"


def _serialise(g: Graph, fmt: str) -> str:
    if fmt not in _RDF_FORMATS:
        raise ValueError(_unsupported(fmt))
    serialised = g.serialize(format=_RDF_FORMATS[fmt])
    logger.info("Exported as %s (%d bytes)", fmt, len(serialised))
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
