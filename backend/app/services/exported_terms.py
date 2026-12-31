"""Terms that left OntoDraft in an export. Their addresses are permanent.

A model published elsewhere may point to an exported term for good. So a term
that is gone from the graph is exported again as deprecated, and nothing else
is ever given its address.

Only terms in the ontology's own namespace count: OntoDraft cannot say that
somebody else's term is deprecated. The exception is a term that an imported
file itself calls deprecated.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ontology import ExportedTerm
from app.utils.labels import clean_synonyms

if TYPE_CHECKING:
    from rdflib import Graph

    from app.services.graph_service import GraphNode

_PROPERTY_TYPES = {
    "object": "owl:ObjectProperty",
    "datatype": "owl:DatatypeProperty",
    "annotation": "owl:AnnotationProperty",
}
_NODE_TYPES = {
    "owl:Class": "class",
    **{name: "property" for name in _PROPERTY_TYPES.values()},
    "owl:NamedIndividual": "individual",
    "skos:Concept": "concept",
}


async def load_exported(session: AsyncSession, ontology_id: UUID) -> dict[str, ExportedTerm]:
    rows = await session.scalars(
        select(ExportedTerm)
        .where(ExportedTerm.ontology_id == ontology_id)
        .order_by(ExportedTerm.uri)
    )
    return {row.uri: row for row in rows}


def is_same_term(exported: ExportedTerm, node_type: str, label: str) -> bool:
    """Whether a term that asks for this address is the one that had it."""
    names = {name.casefold() for name in (exported.label, *clean_synonyms(exported.synonyms))}
    return _NODE_TYPES.get(exported.rdf_type) == node_type and label.strip().casefold() in names


def keep_text(exported: ExportedTerm, node: GraphNode) -> None:
    """Take over the last text of a term."""
    exported.label = node.label
    exported.description = node.description
    exported.definition = node.definition
    exported.synonyms = node.synonyms


def record_deprecated(
    session: AsyncSession, ontology_id: UUID, exported: dict[str, ExportedTerm], node: GraphNode,
    replaced_by: str | None = None,
) -> None:
    """Remember a term that an imported file calls deprecated."""
    row = exported.get(node.uri)
    if row is None:
        rdf_type = {"class": "owl:Class", "concept": "skos:Concept"}.get(node.node_type)
        rdf_type = rdf_type or _PROPERTY_TYPES[node.properties.get("property_type", "object")]
        row = exported[node.uri] = ExportedTerm(
            ontology_id=ontology_id, uri=node.uri, rdf_type=rdf_type
        )
        session.add(row)
    keep_text(row, node)
    row.replaced_by = replaced_by or row.replaced_by


async def record_export(
    session: AsyncSession, ontology_id: UUID, namespace: str, g: Graph,
    replaced: dict[str, str] | None = None,
) -> dict[str, ExportedTerm]:
    """Record the terms in *g*, an export, and return those that are gone from it.

    *replaced* says which term an address leads to since a merge.

    Reading the export itself also covers terms that are not in the graph, such
    as the property made from a named relationship.
    """
    from rdflib import URIRef
    from rdflib.namespace import OWL, RDF, RDFS, SKOS

    exported = await load_exported(session, ontology_id)
    prefixes = {"owl": OWL, "skos": SKOS}
    present: set[str] = set()
    for rdf_type in _NODE_TYPES:
        prefix, name = rdf_type.split(":")
        for subject in g.subjects(RDF.type, prefixes[prefix][name]):
            uri = str(subject)
            if not isinstance(subject, URIRef):
                continue
            present.add(uri)
            if not uri.startswith(namespace):
                continue
            row = exported.get(uri)
            if row is None:
                row = exported[uri] = ExportedTerm(ontology_id=ontology_id, uri=uri)
                session.add(row)
            row.rdf_type = rdf_type
            row.label = str(g.value(subject, RDFS.label) or g.value(subject, SKOS.prefLabel) or "")
            row.description = str(g.value(subject, RDFS.comment) or "")
            row.definition = str(g.value(subject, SKOS.definition) or "")
            row.synonyms = sorted(str(name) for name in g.objects(subject, SKOS.altLabel))
    for uri, kept in (replaced or {}).items():
        if uri in exported:
            exported[uri].replaced_by = kept
    await session.flush()
    return {uri: row for uri, row in exported.items() if uri not in present}


def add_deprecated(g: Graph, gone: dict[str, ExportedTerm]) -> None:
    """Add the terms that are gone, marked as deprecated."""
    from rdflib import Literal, URIRef
    from rdflib.namespace import DCTERMS, OWL, RDF, RDFS, SKOS

    for uri, row in gone.items():
        subject = URIRef(uri)
        prefix, name = row.rdf_type.split(":")
        g.add((subject, RDF.type, {"owl": OWL, "skos": SKOS}[prefix][name]))
        g.add((subject, OWL.deprecated, Literal(True)))
        if row.replaced_by:
            g.bind("dcterms", DCTERMS)
            g.add((subject, DCTERMS.isReplacedBy, URIRef(row.replaced_by)))
        label = SKOS.prefLabel if row.rdf_type == "skos:Concept" else RDFS.label
        texts = [(label, row.label), (RDFS.comment, row.description), (SKOS.definition, row.definition)]
        texts += [(SKOS.altLabel, name) for name in clean_synonyms(row.synonyms)]
        for predicate, value in texts:
            if value:
                g.add((subject, predicate, Literal(value)))
