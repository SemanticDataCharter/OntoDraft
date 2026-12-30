"""Read an RDF ontology into the graph, and account for what was left out.

OntoDraft keeps classes, properties, SKOS concepts and the main relationships
between them. An ontology file can say much more. Every statement in the file is either taken in
or named in the report, so nothing is dropped in silence.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from uuid import UUID

from rdflib import BNode, Literal, URIRef
from rdflib import Graph as RdfGraph
from rdflib.collection import Collection
from rdflib.namespace import DC, DCTERMS, OWL, RDF, RDFS, SKOS, XSD
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.auto_ontology import text_hash
from app.services.exported_terms import is_same_term, record_deprecated
from app.services.graph_service import GraphNode, GraphService, TermIndex
from app.utils.labels import clean_synonyms

_PREFIXES = {
    "owl": OWL, "rdf": RDF, "rdfs": RDFS, "skos": SKOS, "dcterms": DCTERMS, "dc": DC, "xsd": XSD,
}
_CLASS_TYPES = (OWL.Class, RDFS.Class)
_PROPERTY_TYPES = {
    OWL.ObjectProperty: "object",
    OWL.DatatypeProperty: "datatype",
    OWL.AnnotationProperty: "annotation",
}
_CLASS_RELATIONSHIPS = {
    RDFS.subClassOf: "SUBCLASS_OF",
    OWL.equivalentClass: "EQUIVALENT_TO",
    OWL.disjointWith: "DISJOINT_WITH",
    RDFS.seeAlso: "RELATED_TO",
}
_CONCEPT_RELATIONSHIPS = {
    SKOS.broader: "BROADER",
    SKOS.narrower: "BROADER",  # Stored the other way round.
    SKOS.related: "RELATED_TO",
}
_MAX_EXAMPLES = 3


@dataclass
class LeftOut:
    """One kind of content that was not taken in."""

    what: str
    count: int = 0
    examples: list[str] = field(default_factory=list)


@dataclass
class ParsedOntology:
    """The part of a file that OntoDraft keeps, and an account of the rest."""

    nodes: dict[str, GraphNode] = field(default_factory=dict)
    edges: list[tuple[str, str, str]] = field(default_factory=list)
    deprecated: dict[str, GraphNode] = field(default_factory=dict)
    left_out: list[LeftOut] = field(default_factory=list)
    replaced: dict[str, str] = field(default_factory=dict)  # a deprecated term, and what replaced it


@dataclass
class ImportCounts:
    """What an import added to the graph."""

    classes: int = 0
    properties: int = 0
    concepts: int = 0
    deprecated: int = 0
    relationships: int = 0
    already_there: int = 0


def _name(iri: object) -> str:
    """Shorten the address of a well-known term; give any other in full."""
    for prefix, namespace in _PREFIXES.items():
        if str(iri).startswith(str(namespace)):
            return f"{prefix}:{str(iri)[len(str(namespace)):]}"
    return str(iri)


class _Report:
    def __init__(self) -> None:
        self._items: dict[str, LeftOut] = {}

    def add(self, what: str, example: object) -> None:
        item = self._items.setdefault(what, LeftOut(what))
        item.count += 1
        if (
            len(item.examples) < _MAX_EXAMPLES
            and not isinstance(example, BNode)
            and str(example) not in item.examples
        ):
            item.examples.append(str(example))

    def items(self) -> list[LeftOut]:
        return sorted(self._items.values(), key=lambda item: (-item.count, item.what))


def read_ontology(g: RdfGraph) -> ParsedOntology:
    """Pick out what OntoDraft keeps from *g* and account for everything else."""
    parsed = ParsedOntology()
    report = _Report()
    used: set[tuple] = set()
    deprecated = {s for s, o in g.subject_objects(OWL.deprecated) if o == Literal(True)}
    used.update((s, OWL.deprecated, Literal(True)) for s in deprecated)

    def text_of(subject: URIRef, predicate: URIRef) -> str:
        """Take one text: English or without a language first, then by language."""
        texts = [o for o in g.objects(subject, predicate) if isinstance(o, Literal)]
        if not texts:
            return ""

        def rank(value: Literal) -> tuple:
            language = (value.language or "").lower()
            return (language not in ("", "en") and not language.startswith("en-"), language, value)

        chosen = min(texts, key=rank)
        used.add((subject, predicate, chosen))
        if chosen.language:
            report.add("Language tags (the text is kept)", subject)
        return str(chosen)

    def synonyms_of(subject: URIRef) -> list[str]:
        """Take every skos:altLabel, in any language."""
        texts = sorted(o for o in g.objects(subject, SKOS.altLabel) if isinstance(o, Literal))
        for text in texts:
            used.add((subject, SKOS.altLabel, text))
            if text.language:
                report.add("Language tags (the text is kept)", subject)
        return [str(text) for text in texts]

    def add_node(subject: URIRef, node_type: str, properties: dict | None = None) -> None:
        uri = str(subject)
        local_name = uri.rstrip("#/").rsplit("#", 1)[-1].rsplit("/", 1)[-1]
        # A name given both ways is one name; a second, different one is reported.
        order = (RDFS.label, SKOS.prefLabel)
        if node_type == "concept":
            order = (SKOS.prefLabel, RDFS.label)
        label = text_of(subject, order[0]) or text_of(subject, order[1]) or local_name or uri
        for predicate in order:
            for value in g.objects(subject, predicate):
                if str(value) == label:
                    used.add((subject, predicate, value))
        properties = dict(properties or {})
        if definition := text_of(subject, SKOS.definition):
            properties["definition"] = definition
        if names := clean_synonyms(synonyms_of(subject), label):
            properties["synonyms"] = names
        kept = parsed.deprecated if subject in deprecated else parsed.nodes
        kept[uri] = GraphNode(
            uri=uri,
            label=label,
            description=text_of(subject, RDFS.comment),
            node_type=node_type,
            properties=properties,
        )

    def is_known(subject: URIRef) -> bool:
        return str(subject) in parsed.nodes or str(subject) in parsed.deprecated

    def is_kind(term: object, node_type: str) -> bool:
        return (
            isinstance(term, URIRef)
            and str(term) in parsed.nodes
            and parsed.nodes[str(term)].node_type == node_type
        )

    def is_class(term: object) -> bool:
        return is_kind(term, "class")

    # -- Classes --
    for class_type in _CLASS_TYPES:
        for subject in sorted(s for s in g.subjects(RDF.type, class_type) if isinstance(s, URIRef)):
            used.add((subject, RDF.type, class_type))
            if subject != OWL.Thing and not is_known(subject):
                add_node(subject, "class")

    for predicate, edge_type in _CLASS_RELATIONSHIPS.items():
        for subject, target in sorted(
            (s, o) for s, o in g.subject_objects(predicate)
            if isinstance(s, URIRef) and isinstance(o, URIRef)
        ):
            if is_class(subject) and is_class(target):
                parsed.edges.append((str(subject), edge_type, str(target)))
                used.add((subject, predicate, target))
            elif predicate == RDFS.subClassOf and target == OWL.Thing and is_class(subject):
                used.add((subject, predicate, target))  # True of every class.

    # -- Properties --
    for property_type, kind in _PROPERTY_TYPES.items():
        for subject in sorted(
            s for s in g.subjects(RDF.type, property_type) if isinstance(s, URIRef)
        ):
            if is_known(subject):
                continue  # Also a class, or a second property type: reported below.
            used.add((subject, RDF.type, property_type))
            add_node(subject, "property", {"property_type": kind})
            if subject in deprecated:
                continue
            for predicate, edge_type in ((RDFS.domain, "DOMAIN"), (RDFS.range, "RANGE")):
                _read_ends(g, parsed, report, used, subject, predicate, edge_type, is_class)

    # -- SKOS concepts: terms that do not say whether they are classes or properties --
    for subject in sorted(
        s for s in g.subjects(RDF.type, SKOS.Concept) if isinstance(s, URIRef)
    ):
        if not is_known(subject):
            used.add((subject, RDF.type, SKOS.Concept))
            add_node(subject, "concept")
    for predicate, edge_type in _CONCEPT_RELATIONSHIPS.items():
        for subject, target in sorted(g.subject_objects(predicate), key=lambda t: tuple(map(str, t))):
            if is_kind(subject, "concept") and is_kind(target, "concept"):
                ends = (target, subject) if predicate == SKOS.narrower else (subject, target)
                parsed.edges.append((str(ends[0]), edge_type, str(ends[1])))
                used.add((subject, predicate, target))

    for subject in deprecated:
        target = g.value(subject, DCTERMS.isReplacedBy)
        if str(subject) in parsed.deprecated and isinstance(target, URIRef):
            parsed.replaced[str(subject)] = str(target)
            used.add((subject, DCTERMS.isReplacedBy, target))

    _account_for_the_rest(g, parsed, report, used)
    parsed.left_out = report.items()
    return parsed


def _read_ends(g, parsed, report, used, subject, predicate, edge_type, is_class) -> None:
    """Read the domain, or the range, of one property."""
    uri = str(subject)
    values = sorted(g.objects(subject, predicate), key=str)
    classes: list[str] = []
    for value in values:
        statement = (subject, predicate, value)
        if value == OWL.Thing:
            used.add(statement)  # The same as not stating it.
        elif is_class(value):
            classes.append(str(value))
            used.add(statement)
        elif isinstance(value, BNode):
            members = _union_members(g, value)
            if members and all(is_class(m) for m in members):
                classes.extend(str(m) for m in members)
                used.add(statement)
    datatypes = [v for v in values if isinstance(v, URIRef) and v.startswith(str(XSD))]
    if predicate == RDFS.range and datatypes and not classes:
        parsed.nodes[uri].properties["range_datatype"] = _name(datatypes[0])
        used.add((subject, predicate, datatypes[0]))
    if len(classes) > 1 and len([v for v in values if (subject, predicate, v) in used]) > 1:
        # Several statements mean all of them at once. The graph can only say
        # "one of these", which is weaker and still true.
        report.add(f"Several {_name(predicate)} statements, kept as 'one of these'", subject)
    for target in dict.fromkeys(classes):
        parsed.edges.append((uri, edge_type, target))


def _union_members(g: RdfGraph, node: BNode) -> list:
    members = g.value(node, OWL.unionOf)
    return list(Collection(g, members)) if members is not None else []


def _account_for_the_rest(g, parsed, report, used) -> None:
    """Name every statement that was not used, grouped by kind.

    A blank node belongs to the statement that points to it, so it is counted
    there. A term that was not taken in is counted once, whatever is said
    about it.
    """
    pointed_to = {o for o in g.objects() if isinstance(o, BNode)}
    others: dict[object, set] = {}

    for subject, predicate, value in sorted(g, key=lambda t: tuple(map(str, t))):
        if (subject, predicate, value) in used:
            continue
        if isinstance(subject, BNode):
            if subject not in pointed_to and predicate == RDF.type:
                report.add(f"{_name(value)} statements", subject)
            continue
        if str(subject) in parsed.deprecated:
            report.add(f"{_name(predicate)} of deprecated terms", subject)
            continue
        if str(subject) not in parsed.nodes:
            others.setdefault(subject, set())
            continue

        name = _name(predicate)
        if predicate == RDF.type:
            report.add(f"{_name(value)}, as an extra type of a term", subject)
        elif predicate in (RDFS.label, RDFS.comment, SKOS.prefLabel, SKOS.definition):
            report.add(f"Further {name} texts, such as other languages", subject)
        elif (
            predicate in _CLASS_RELATIONSHIPS
            or predicate in _CONCEPT_RELATIONSHIPS
            or predicate in (RDFS.domain, RDFS.range)
        ):
            if isinstance(value, BNode):
                report.add(f"{name} with an expression, such as a restriction", subject)
            else:
                report.add(f"{name} that names something not kept from this file", value)
        else:
            report.add(name, subject)

    for subject in others:
        types = {t for t in g.objects(subject, RDF.type) if t not in _CLASS_TYPES}
        if OWL.Ontology in types:
            for predicate in g.predicates(subject):
                if predicate != RDF.type:
                    report.add(f"{_name(predicate)}, about the ontology itself", subject)
        elif OWL.NamedIndividual in types or any(str(t) in parsed.nodes for t in types):
            report.add("Individuals", subject)
        elif types:
            report.add(f"{_name(min(types))} terms", subject)
        elif subject != OWL.Thing:
            report.add("Terms with no type in this file", subject)


async def write_ontology(
    session: AsyncSession,
    ontology_id: UUID,
    index: TermIndex,
    nodes: Iterable[GraphNode],
    edges: Iterable[tuple[str, str, str]],
    left_out: list[LeftOut],
    deprecated: Iterable[GraphNode] = (),
    replaced: dict[str, str] | None = None,
) -> ImportCounts:
    """Add parsed terms to the graph. Clashes with what is there join *left_out*.

    A term in a file has its address already, given by whoever made the file.
    It is taken as it is, so two addresses that differ only in capitals stay
    two terms, as they are in the file.
    """
    counts = ImportCounts()
    clashes = _Report()
    created: Counter[str] = Counter()
    for node in nodes:
        item = index.bound_at(node.uri)
        if item and node.uri not in index.nodes and (
            item.accepted_hash != text_hash(node.label, node.definition)
        ):
            clashes.add("Terms whose address belongs to a term from Auto Ontology", node.uri)
            continue
        if index.replaced_by(node.uri):
            clashes.add("Terms that were merged into another term here", node.uri)
            continue
        gone = next((t for t in index.gone_from(node.uri) if t.uri == node.uri), None)
        if gone is not None and not is_same_term(gone, node.node_type, node.label):
            clashes.add("Terms whose address belongs to another term you exported before", node.uri)
            continue
        outcome = await GraphService.merge_node(session, ontology_id, index, node)
        if outcome == "created":
            created[node.node_type] += 1
        elif outcome == "present":
            counts.already_there += 1
        else:
            clashes.add("Terms whose address belongs to another kind of term here", node.uri)
    for source, edge_type, target in edges:
        source, target = (
            kept.uri if (kept := index.replaced_by(uri)) else uri for uri in (source, target)
        )
        if source == target:
            continue
        outcome = await GraphService.merge_edge(
            session, ontology_id, index, source, target, edge_type
        )
        if outcome == "created":
            counts.relationships += 1
        elif outcome != "present":
            clashes.add("Relationships that clash with what is here", source)
    for node in deprecated:
        if node.uri in index.nodes:
            clashes.add("Deprecated terms that are in use here, and stay in use", node.uri)
        else:
            kept = (replaced or {}).get(node.uri)
            record_deprecated(session, ontology_id, index.exported, node, kept)
            if kept in index.nodes and not index.replaced_by(node.uri):
                await GraphService.lead_to(session, ontology_id, index, node.uri, kept)
            counts.deprecated += 1
    counts.classes = created["class"]
    counts.properties = created["property"]
    counts.concepts = created["concept"]
    left_out.extend(clashes.items())
    return counts
