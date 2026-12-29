"""Read an RDF ontology into the graph, and account for what was left out.

OntoDraft keeps classes, properties and four relationships between classes. An
ontology file can say much more. Every statement in the file is either taken in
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
    left_out: list[LeftOut] = field(default_factory=list)


@dataclass
class ImportCounts:
    """What an import added to the graph."""

    classes: int = 0
    properties: int = 0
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
        label = text_of(subject, RDFS.label) or local_name or uri
        properties = dict(properties or {})
        if names := clean_synonyms(synonyms_of(subject), label):
            properties["synonyms"] = names
        parsed.nodes[uri] = GraphNode(
            uri=uri,
            label=label,
            description=text_of(subject, RDFS.comment),
            node_type=node_type,
            properties=properties,
        )

    def is_class(term: object) -> bool:
        return (
            isinstance(term, URIRef)
            and str(term) in parsed.nodes
            and parsed.nodes[str(term)].node_type == "class"
        )

    # -- Classes --
    for class_type in _CLASS_TYPES:
        for subject in sorted(s for s in g.subjects(RDF.type, class_type) if isinstance(s, URIRef)):
            used.add((subject, RDF.type, class_type))
            if subject != OWL.Thing and str(subject) not in parsed.nodes:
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
            uri = str(subject)
            if uri in parsed.nodes:
                continue  # Also a class, or a second property type: reported below.
            used.add((subject, RDF.type, property_type))
            add_node(subject, "property", {"property_type": kind})
            for predicate, edge_type in ((RDFS.domain, "DOMAIN"), (RDFS.range, "RANGE")):
                _read_ends(g, parsed, report, used, subject, predicate, edge_type, is_class)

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
        if str(subject) not in parsed.nodes:
            others.setdefault(subject, set())
            continue

        name = _name(predicate)
        if predicate == RDF.type:
            report.add(f"{_name(value)}, as an extra type of a term", subject)
        elif predicate in (RDFS.label, RDFS.comment):
            report.add(f"Further {name} texts, such as other languages", subject)
        elif predicate in _CLASS_RELATIONSHIPS or predicate in (RDFS.domain, RDFS.range):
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
) -> ImportCounts:
    """Add parsed terms to the graph. Clashes with what is there join *left_out*."""
    counts = ImportCounts()
    clashes = _Report()
    created: Counter[str] = Counter()
    for node in nodes:
        outcome = await GraphService.merge_node(session, ontology_id, index, node)
        if outcome == "created":
            created[node.node_type] += 1
        elif outcome == "present":
            counts.already_there += 1
        else:
            clashes.add("Terms whose address belongs to another kind of term here", node.uri)
    for source, edge_type, target in edges:
        outcome = await GraphService.merge_edge(
            session, ontology_id, index, source, target, edge_type
        )
        if outcome == "created":
            counts.relationships += 1
        elif outcome != "present":
            clashes.add("Relationships that clash with what is here", source)
    counts.classes = created["class"]
    counts.properties = created["property"]
    left_out.extend(clashes.items())
    return counts
