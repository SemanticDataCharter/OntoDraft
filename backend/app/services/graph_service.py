"""Graph service for managing Apache AGE ontology graphs.

All methods interact with a per-ontology Apache AGE graph via Cypher queries
executed through the ``execute_age_query`` database helper.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import create_age_graph, execute_age_query
from app.models.auto_ontology import AutoOntologyItem
from app.models.ontology import ExportedTerm
from app.services.exported_terms import is_same_term, keep_text, load_exported
from app.services.auto_ontology import text_hash
from app.services.source_terms import load_bound, refuse_change, restore_merged
from app.utils.addresses import (
    address_from_label,
    alternatives,
    is_valid_address,
    resolve_address,
    same_address,
)
from app.utils.labels import clean_synonyms, split_abbreviations

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# AGE agtype parsing helpers
# ---------------------------------------------------------------------------

def _parse_agtype(value: Any) -> Any:
    """Parse an AGE agtype value into a Python object.

    AGE returns vertices as ``{...}::vertex``, edges as ``{...}::edge``,
    and scalars as bare JSON values.
    """
    if value is None:
        return None
    s = str(value)
    # Strip the ::vertex / ::edge type suffix
    s = re.sub(r"::(vertex|edge)$", "", s)
    try:
        return json.loads(s)
    except (json.JSONDecodeError, ValueError):
        return s


def _vertex_props(value: Any) -> dict[str, Any]:
    """Extract the properties dict from an AGE vertex agtype."""
    parsed = _parse_agtype(value)
    if isinstance(parsed, dict):
        props = dict(parsed.get("properties", {}))
        props["_label"] = parsed.get("label", "")
        return props
    return {}


def _edge_info(value: Any) -> dict[str, Any]:
    """Extract label and properties from an AGE edge agtype."""
    parsed = _parse_agtype(value)
    if isinstance(parsed, dict):
        props = dict(parsed.get("properties", {}))
        props["_type"] = parsed.get("label", "")
        return props
    return {}


def _sanitize_rel_type(rel_type: str) -> str:
    """Sanitize a relationship type for use as a Cypher edge label.

    Uppercases, replaces non-alphanumeric characters with underscores,
    and ensures the result starts with a letter.
    """
    sanitized = re.sub(r"[^A-Za-z0-9_]", "_", rel_type).upper()
    if not sanitized or not sanitized[0].isalpha():
        sanitized = "REL_" + sanitized
    return sanitized


def _to_node(value: Any) -> GraphNode:
    """Read an AGE vertex as a term."""
    props = _vertex_props(value)
    return GraphNode(
        uri=props.get("uri", ""),
        label=props.get("label", ""),
        description=props.get("description", ""),
        node_type=props.get("node_type") or props.get("_label", "").lower() or "class",
        properties={
            k: v
            for k, v in props.items()
            if not k.startswith("_") and k not in ("uri", "label", "description", "node_type")
        },
    )


class DuplicateTermError(ValueError):
    """The address, or the relationship, is already in the ontology."""


class ReservedAddressError(DuplicateTermError):
    """The address belonged to a term that was exported and then deleted."""


class MissingTermError(ValueError):
    """A relationship names a term that is not in the ontology."""


# ---------------------------------------------------------------------------
# Data transfer objects
# ---------------------------------------------------------------------------

@dataclass
class GraphNode:
    uri: str
    label: str
    description: str = ""
    node_type: str = "class"  # class | property | individual | concept (a term with no type yet)
    properties: dict[str, Any] = field(default_factory=dict)

    @property
    def synonyms(self) -> list[str]:
        """Other names of the term, kept in ``properties["synonyms"]``."""
        return clean_synonyms(self.properties.get("synonyms"))

    @property
    def definition(self) -> str:
        """A formal definition (``skos:definition``), beside the description."""
        return str(self.properties.get("definition") or "")

    @property
    def merged(self) -> list[str]:
        """The addresses of our own terms that a person merged into this one.

        One of them can be its address now. A document that names one of them
        means this term.
        """
        return clean_synonyms(self.properties.get("merged"))

    @property
    def replaces(self) -> list[str]:
        """The addresses that led to a term before a merge, and lead here now."""
        return clean_synonyms(self.properties.get("replaces"))


def named_node(uri: str, label: str, synonyms: Any = None, **fields: Any) -> GraphNode:
    """A term from a language model: abbreviations go from its label to its synonyms."""
    label, short_names = split_abbreviations(label)
    properties = dict(fields.pop("properties", None) or {})
    if names := clean_synonyms([*short_names, *clean_synonyms(synonyms)], label):
        properties["synonyms"] = names
    return GraphNode(uri=uri, label=label, properties=properties, **fields)


@dataclass
class GraphEdge:
    source_uri: str
    target_uri: str
    edge_type: str
    label: str = ""
    properties: dict[str, Any] = field(default_factory=dict)


@dataclass
class GraphData:
    nodes: list[GraphNode] = field(default_factory=list)
    edges: list[GraphEdge] = field(default_factory=list)


@dataclass
class TermIndex:
    """What a graph already holds, so that adding to it never doubles a term."""

    nodes: dict[str, GraphNode] = field(default_factory=dict)
    edges: set[tuple[str, str, str]] = field(default_factory=set)
    exported: dict[str, ExportedTerm] = field(default_factory=dict)
    bound: dict[str, AutoOntologyItem] = field(default_factory=dict)  # from Auto Ontology

    def __post_init__(self) -> None:
        self._at: dict[str, list[GraphNode]] = {}
        self._gone: dict[str, list[ExportedTerm]] = {}
        self._bound = {same_address(uri): item for uri, item in self.bound.items()}
        self._merged: dict[str, GraphNode] = {}
        self._replaces: dict[str, GraphNode] = {}
        for node in self.nodes.values():
            self._remember(node)
        for uri, term in self.exported.items():
            if uri not in self.nodes:
                self._gone.setdefault(same_address(uri), []).append(term)

    def _remember(self, node: GraphNode) -> None:
        self._at.setdefault(same_address(node.uri), []).append(node)
        self._merged.update((same_address(uri), node) for uri in node.merged)
        self._replaces.update((same_address(uri), node) for uri in node.replaces)

    def add(self, node: GraphNode) -> None:
        self.nodes[node.uri] = node
        self._remember(node)

    def at(self, uri: str) -> list[GraphNode]:
        """The terms at an address in any capitals, the exact one first."""
        return sorted(self._at.get(same_address(uri), []), key=lambda n: n.uri != uri)

    def gone_from(self, uri: str) -> list[ExportedTerm]:
        """Exported terms at an address in any capitals that are not in the graph."""
        terms = self._gone.get(same_address(uri), [])
        return sorted((t for t in terms if t.uri not in self.nodes), key=lambda t: t.uri != uri)

    def bind(self, item: AutoOntologyItem) -> None:
        self.bound[item.uri] = item
        self._bound[same_address(item.uri)] = item

    def bound_at(self, uri: str) -> AutoOntologyItem | None:
        """The Auto Ontology term that has this address, in the graph or not."""
        return self._bound.get(same_address(uri))

    def lead(self, uri: str, node: GraphNode) -> None:
        self._merged[same_address(uri)] = self._replaces[same_address(uri)] = node

    def is_certified(self, uri: str) -> bool:
        """Whether the text at this address is Auto Ontology's."""
        item = self.bound_at(uri)
        return item is not None and not item.detached

    def replaced_by(self, uri: str) -> GraphNode | None:
        """The term that this address leads to since a merge. None if a term is there."""
        return None if self.at(uri) else self._replaces.get(same_address(uri))

    def closes_circle(self, edge: tuple[str, str, str]) -> bool:
        """Whether a relationship would make a merged term its own neighbor or ancestor.

        A document or file from before the merge can hold one that the merge left out.
        """
        source, kind, target = edge
        if not any(self.nodes[uri].merged for uri in (source, target)):
            return False
        return source == target or kind == "SUBCLASS_OF" and leads_up(self.edges, target, source)

    def landing(self, uri: str, node_type: str) -> str | None:
        """The term of ours that a document means with this address, if there is one.

        A certified term is never it, whatever its type, unless a person merged
        a term of ours into it: nothing joins a certified term by itself.
        """
        merged = self._merged.get(same_address(uri))
        if merged and merged.node_type == node_type and (not self.at(uri) or merged in self.at(uri)):
            return merged.uri
        for node in self.at(uri):
            if node.node_type == node_type and not self.is_certified(node.uri):
                return node.uri
        return None

    def free_address(self, uri: str, node_type: str) -> str:
        """The first address that no term has or had. It never joins one that is there."""
        for candidate in alternatives(uri, node_type):
            if not (
                self.at(candidate) or self.gone_from(candidate)
                or self.bound_at(candidate) or self.replaced_by(candidate)
            ):
                return candidate
        raise AssertionError("unreachable")

    def address_for(self, uri: str, node_type: str, label: str) -> str:
        """Give a term its address. Every new term gets it here.

        The address asked for, unless another term has it or had it when it was
        exported. Then the first free one: a property "owner" beside a class
        "Owner" becomes ``ownerProperty``. A term of the same kind at the same
        address is the same term, so asking again gives the same answer.
        """
        for candidate in alternatives(uri, node_type):
            if there := self.landing(candidate, node_type):
                return there
            present = self.at(candidate)
            if not present and (self.bound_at(candidate) or self.replaced_by(candidate)):
                continue
            gone = self.gone_from(candidate)
            for term in gone:
                if not present and is_same_term(term, node_type, label):
                    return term.uri
            if not present and not gone:
                return candidate
        raise AssertionError("unreachable")


@dataclass
class BuildResult:
    """What adding a set of terms did to the graph."""

    created: int = 0
    already_there: int = 0
    relationships: int = 0
    skipped: list[str] = field(default_factory=list)
    # The address each term got, by its kind and the address the model gave it.
    addresses: dict[tuple[str, str], str] = field(default_factory=dict)


_TYPE_NAMES = {"class": "class", "property": "property", "concept": "term without a type"}
_NEEDED_TYPES = {
    "SUBCLASS_OF": ("class", "class"),
    "EQUIVALENT_TO": ("class", "class"),
    "DISJOINT_WITH": ("class", "class"),
    "BROADER": ("concept", "concept"),
    "DOMAIN": ("property", "class"),
    "RANGE": ("property", "class"),
    "HAS_PROPERTY": ("class", "property"),
}


def leads_up(edges: Iterable[tuple[str, str, str]], start: str, end: str) -> bool:
    """Whether *end* is *start* or a class above it."""
    above: dict[str, list[str]] = {}
    for source, kind, target in edges:
        if kind == "SUBCLASS_OF":
            above.setdefault(source, []).append(target)
    seen, todo = set(), [start]
    while todo:
        uri = todo.pop()
        if uri == end:
            return True
        if uri not in seen:
            seen.add(uri)
            todo += above.get(uri, [])
    return False


def edge_fits(edge: GraphEdge, types: dict[str, str]) -> bool:
    """Whether a relationship means something between terms of these types."""
    needed = _NEEDED_TYPES.get(edge.edge_type)
    return needed is None or needed == (types.get(edge.source_uri), types.get(edge.target_uri))


# ---------------------------------------------------------------------------
# GraphService
# ---------------------------------------------------------------------------

class GraphService:
    """Operations on a per-ontology Apache AGE property graph."""

    @staticmethod
    def graph_name(ontology_id: UUID) -> str:
        """Derive the AGE graph name from the ontology UUID."""
        return f"ontology_{str(ontology_id).replace('-', '_')}"

    @classmethod
    async def lock(cls, session: AsyncSession, ontology_id: UUID) -> None:
        """Hold other writers to this graph back until the transaction ends.

        AGE has no unique constraint on a node's address, so "is it there?" and
        "create it" must not interleave with another request or the worker.
        """
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:name))"),
            {"name": cls.graph_name(ontology_id)},
        )

    @classmethod
    async def load_index(cls, session: AsyncSession, ontology_id: UUID) -> TermIndex:
        """Lock the graph and read what it holds."""
        await cls.lock(session, ontology_id)
        graph = await cls.get_graph(session, ontology_id)
        return TermIndex(
            nodes={n.uri: n for n in graph.nodes},
            edges={(e.source_uri, e.edge_type, e.target_uri) for e in graph.edges},
            exported=await load_exported(session, ontology_id),
            bound=await load_bound(session, ontology_id),
        )

    # ------------------------------------------------------------------
    # Graph lifecycle
    # ------------------------------------------------------------------

    @classmethod
    async def create_graph(
        cls,
        session: AsyncSession,
        ontology_id: UUID,
    ) -> None:
        """Create a new AGE graph for the given ontology."""
        name = cls.graph_name(ontology_id)
        await create_age_graph(session, name)
        logger.info("Created AGE graph '%s'", name)

    @classmethod
    async def drop_graph(
        cls,
        session: AsyncSession,
        ontology_id: UUID,
    ) -> None:
        """Drop the AGE graph for an ontology (if it exists)."""
        name = cls.graph_name(ontology_id)
        try:
            await execute_age_query(
                session,
                name,
                "MATCH (n) DETACH DELETE n",
            )
        except Exception:
            # Graph may not exist; that is fine
            logger.debug("Graph '%s' may not exist; ignoring drop error", name)

    # ------------------------------------------------------------------
    # Read operations
    # ------------------------------------------------------------------

    @classmethod
    async def get_graph(
        cls,
        session: AsyncSession,
        ontology_id: UUID,
    ) -> GraphData:
        """Retrieve all nodes and edges from the ontology graph."""
        name = cls.graph_name(ontology_id)
        graph = GraphData()

        # Fetch all nodes — return the whole vertex and parse in Python.
        node_rows = await execute_age_query(
            session,
            name,
            "MATCH (n) RETURN n",
            columns="n agtype",
        )
        graph.nodes.extend(_to_node(row[0]) for row in node_rows)

        # Fetch all edges — return start node, edge, and end node.
        edge_rows = await execute_age_query(
            session,
            name,
            "MATCH (a)-[r]->(b) RETURN a, r, b",
            columns="a agtype, r agtype, b agtype",
        )
        for row in edge_rows:
            a_props = _vertex_props(row[0])
            r_info = _edge_info(row[1])
            b_props = _vertex_props(row[2])
            graph.edges.append(
                GraphEdge(
                    source_uri=a_props.get("uri", ""),
                    target_uri=b_props.get("uri", ""),
                    edge_type=r_info.get("_type", ""),
                    label=r_info.get("label", ""),
                )
            )

        logger.info(
            "Loaded graph '%s': %d nodes, %d edges",
            name,
            len(graph.nodes),
            len(graph.edges),
        )
        return graph

    @classmethod
    async def get_class_uris(
        cls,
        session: AsyncSession,
        ontology_id: UUID,
    ) -> list[str]:
        """Return the addresses of the classes, for a language model to use again.

        An address made from a certified name is never among them. For a class
        that a person merged with a certified term, its own address is, and it
        leads to the merged term.
        """
        name = cls.graph_name(ontology_id)
        bound = await load_bound(session, ontology_id)
        rows = await execute_age_query(
            session,
            name,
            "MATCH (n:Class) RETURN n",
            columns="n agtype",
        )
        uris = []
        for row in rows:
            node = _to_node(row[0])
            item = bound.get(node.uri)
            if item is not None and not item.detached:
                uris.extend(node.merged)
            elif node.uri:
                uris.append(node.uri)
        return uris

    # ------------------------------------------------------------------
    # Write operations -- Classes
    # ------------------------------------------------------------------

    @classmethod
    async def add_term(
        cls,
        session: AsyncSession,
        ontology_id: UUID,
        namespace_uri: str,
        node: GraphNode,
        parent_uri: str | None = None,
    ) -> GraphNode:
        """Create one term, optionally under a parent class, and return it.

        ``node.uri`` may be empty: the address is then made from the label.

        Raises:
            DuplicateTermError: If a term has this address, in any capitals.
            ReservedAddressError: If another term had it when it was exported.
            MissingTermError: If the parent is not in the ontology.
        """
        node.uri = resolve_address(node.uri, namespace_uri) if node.uri.strip() else (
            address_from_label(node.label, namespace_uri)
        )
        if not is_valid_address(node.uri):
            raise ValueError(f"{node.uri} is not a usable address: it holds a space or a sign such as < or |")
        index = await cls.load_index(session, ontology_id)
        if present := index.at(node.uri):
            raise DuplicateTermError(
                f"The term '{present[0].label}' already has the address {present[0].uri}"
            )
        if item := index.bound_at(node.uri):
            # Only the term itself may come back, with the text it had: after an undo.
            if item.accepted_hash != text_hash(node.label, node.definition):
                raise ReservedAddressError(
                    f"{item.uri} belongs to a term from Auto Ontology. Choose another address"
                )
            node.uri = item.uri
            await restore_merged(session, ontology_id, node, index.nodes)
        elif kept := index.replaced_by(node.uri):
            raise ReservedAddressError(
                f"{node.uri} was merged into the term '{kept.label}'. Choose another address"
            )
        elif gone := index.gone_from(node.uri):
            same = next((t for t in gone if is_same_term(t, node.node_type, node.label)), None)
            if same is None:
                raise ReservedAddressError(
                    f"{gone[0].uri} belongs to the exported term '{gone[0].label}'. "
                    "Choose another address"
                )
            node.uri = same.uri
        if parent_uri and parent_uri not in index.nodes:
            raise MissingTermError(f"The parent {parent_uri} is not in the ontology")
        if names := clean_synonyms(node.synonyms, node.label):
            node.properties["synonyms"] = names
        else:
            node.properties.pop("synonyms", None)

        await cls._create_node(session, ontology_id, node)
        if parent_uri:
            await cls._create_edge(session, ontology_id, node.uri, parent_uri, "SUBCLASS_OF")
        return node

    @classmethod
    async def find_node(
        cls, session: AsyncSession, ontology_id: UUID, uri: str
    ) -> GraphNode | None:
        """Return the term at exactly *uri*, or None."""
        rows = await execute_age_query(
            session,
            cls.graph_name(ontology_id),
            "MATCH (n {uri: $uri}) RETURN n",
            params={"uri": uri},
            columns="n agtype",
        )
        return _to_node(rows[0][0]) if rows else None

    @classmethod
    async def _create_node(
        cls, session: AsyncSession, ontology_id: UUID, node: GraphNode
    ) -> None:
        values = {
            "uri": node.uri,
            "label": node.label,
            "description": node.description,
            "node_type": node.node_type,
            **node.properties,
        }
        body = ", ".join(f"{key}: ${key}" for key in values)
        await execute_age_query(
            session,
            cls.graph_name(ontology_id),
            f"CREATE (n:{node.node_type.capitalize()} {{{body}}})",
            params=values,
        )

    @classmethod
    async def _create_edge(
        cls,
        session: AsyncSession,
        ontology_id: UUID,
        source_uri: str,
        target_uri: str,
        edge_type: str,
        label: str | None = None,
    ) -> None:
        default_label = {"SUBCLASS_OF": "subClassOf"}.get(edge_type, edge_type.lower())
        await execute_age_query(
            session,
            cls.graph_name(ontology_id),
            f"MATCH (a {{uri: $source_uri}}), (b {{uri: $target_uri}}) "
            f"CREATE (a)-[r:{edge_type} {{label: $label}}]->(b)",
            params={
                "source_uri": source_uri,
                "target_uri": target_uri,
                "label": label or default_label,
            },
        )

    # ------------------------------------------------------------------
    # Adding many terms
    # ------------------------------------------------------------------

    @classmethod
    async def merge_node(
        cls,
        session: AsyncSession,
        ontology_id: UUID,
        index: TermIndex,
        node: GraphNode,
    ) -> str:
        """Add a term, or complete the one that already has its address.

        Text that is there is never replaced, and a term a person edited is
        left as it is, even where they cleared the text.

        Returns:
            ``"created"``, ``"present"``, or ``"conflict"`` when the address
            belongs to another kind of term.
        """
        present = index.nodes.get(node.uri)
        if present is None:
            await cls._create_node(session, ontology_id, node)
            index.add(node)
            return "created"
        if present.node_type != node.node_type:
            return "conflict"

        fill = {} if present.properties.get("edited") else {
            name: value
            for name, value in (("label", node.label), ("description", node.description))
            if value and not getattr(present, name)
        }
        fill_properties = {
            name: value for name, value in node.properties.items()
            if name not in present.properties
            and not (name == "definition" and present.properties.get("edited"))
        }
        # Another document may use another name for the same term.
        if node.synonyms and not present.properties.get("edited"):
            names = clean_synonyms([*present.synonyms, *node.synonyms], present.label or node.label)
            if names != present.synonyms:
                fill_properties["synonyms"] = names
            else:
                fill_properties.pop("synonyms", None)
        else:
            fill_properties.pop("synonyms", None)
        if any(s == node.uri and t == "RANGE" for s, t, _ in index.edges):
            fill_properties.pop("range_datatype", None)  # Its range is a class.
        if fill or fill_properties:
            values = {**fill, **fill_properties}
            await execute_age_query(
                session,
                cls.graph_name(ontology_id),
                "MATCH (n {uri: $uri}) SET "
                + ", ".join(f"n.{name} = ${name}" for name in values),
                params={"uri": node.uri, **values},
            )
            for name, value in fill.items():
                setattr(present, name, value)
            present.properties.update(fill_properties)
        return "present"

    @classmethod
    async def merge_edge(
        cls,
        session: AsyncSession,
        ontology_id: UUID,
        index: TermIndex,
        source_uri: str,
        target_uri: str,
        rel_type: str,
        label: str | None = None,
    ) -> str:
        """Add a relationship once.

        Returns:
            ``"created"``, ``"present"``, ``"missing"`` when one of the two
            terms is not in the ontology, ``"conflict"`` when a property
            that holds a datatype is given a class as its range, or ``"circle"``
            when a merged term would lead to itself.
        """
        edge = (source_uri, _sanitize_rel_type(rel_type), target_uri)
        if edge in index.edges:
            return "present"
        if source_uri not in index.nodes or target_uri not in index.nodes:
            return "missing"
        if edge[1] == "RANGE" and "range_datatype" in index.nodes[source_uri].properties:
            return "conflict"
        if index.closes_circle(edge):
            return "circle"
        await cls._create_edge(
            session, ontology_id, source_uri, target_uri, edge[1], label
        )
        index.edges.add(edge)
        return "created"

    @classmethod
    async def update_term(
        cls,
        session: AsyncSession,
        ontology_id: UUID,
        uri: str,
        label: str | None = None,
        description: str | None = None,
        synonyms: list[str] | None = None,
        definition: str | None = None,
    ) -> GraphNode:
        """Change the text of a term of any kind, and return it. Its address stays.

        Raises:
            KeyError: If no term has this address.
            CertifiedTextError: If the name and definition come from Auto Ontology.
        """
        await cls.lock(session, ontology_id)
        present = await cls.find_node(session, ontology_id, uri)
        if present is None:
            raise KeyError(uri)
        refuse_change(
            (await load_bound(session, ontology_id)).get(uri),
            (present.label, present.definition),
            (
                present.label if label is None else label,
                present.definition if definition is None else definition,
            ),
        )
        values: dict[str, Any] = {
            name: value
            for name, value in (
                ("label", label), ("description", description), ("definition", definition)
            )
            if value is not None
        }
        if synonyms is not None:
            values["synonyms"] = clean_synonyms(synonyms, label or present.label)
        if values:
            # Text a person wrote is not completed or replaced from documents.
            values["edited"] = True
            await execute_age_query(
                session,
                cls.graph_name(ontology_id),
                "MATCH (n {uri: $uri}) SET " + ", ".join(f"n.{name} = ${name}" for name in values),
                params={"uri": uri, **values},
            )
        for name in ("label", "description"):
            setattr(present, name, values.pop(name, getattr(present, name)))
        present.properties.update(values)
        return present

    @classmethod
    async def set_certified_text(
        cls,
        session: AsyncSession,
        ontology_id: UUID,
        index: TermIndex,
        uri: str,
        label: str,
        definition: str,
        synonyms: list[str],
    ) -> None:
        """Take over a text from Auto Ontology that a person accepted.

        The former name does not become a synonym, and synonyms that are there stay.
        """
        present = index.nodes[uri]
        values = {
            "label": label,
            "definition": definition,
            "synonyms": clean_synonyms([*present.synonyms, *synonyms], label),
        }
        await execute_age_query(
            session,
            cls.graph_name(ontology_id),
            "MATCH (n {uri: $uri}) SET " + ", ".join(f"n.{name} = ${name}" for name in values),
            params={"uri": uri, **values},
        )
        present.label = values.pop("label")
        present.properties.update(values)

    @classmethod
    async def lead_to(
        cls, session: AsyncSession, ontology_id: UUID, index: TermIndex, uri: str, kept_uri: str
    ) -> None:
        """Remember that *uri*, where no term is, was merged into the term at *kept_uri*."""
        kept = index.nodes[kept_uri]
        kept.properties["merged"] = [*kept.merged, uri]
        kept.properties["replaces"] = [*kept.replaces, uri]
        await execute_age_query(
            session, cls.graph_name(ontology_id),
            "MATCH (n {uri: $uri}) SET n.merged = $merged, n.replaces = $replaces",
            params={
                "uri": kept_uri,
                "merged": kept.properties["merged"], "replaces": kept.properties["replaces"],
            },
        )
        index.lead(uri, kept)

    @classmethod
    async def replace_nodes(
        cls,
        session: AsyncSession,
        ontology_id: UUID,
        before: Iterable[str],
        nodes: Iterable[GraphNode],
        edges: Iterable[GraphEdge],
    ) -> None:
        """Put *nodes* with *edges* in the place of the terms at *before*.

        The type of a term is the label of its vertex, which AGE cannot change,
        so the term is made again. *edges* are all the relationships it has.
        """
        for uri in before:
            await execute_age_query(
                session, cls.graph_name(ontology_id),
                "MATCH (n {uri: $uri}) DETACH DELETE n", params={"uri": uri},
            )
        for node in nodes:
            await cls._create_node(session, ontology_id, node)
        for edge in edges:
            await cls._create_edge(
                session, ontology_id, edge.source_uri, edge.target_uri, edge.edge_type, edge.label
            )

    @classmethod
    async def set_type(
        cls, session: AsyncSession, ontology_id: UUID, uri: str, node_type: str
    ) -> GraphNode:
        """Say what kind of term this is. Its address and text stay.

        Raises:
            KeyError: If no term has this address.
            ValueError: If the term has relationships that the new type cannot have.
        """
        await cls.lock(session, ontology_id)
        graph = await cls.get_graph(session, ontology_id)
        nodes = {n.uri: n for n in graph.nodes}
        node = nodes[uri]
        if node.node_type == node_type:
            return node
        if "individual" in (node.node_type, node_type):
            raise ValueError("An individual has no other type")
        types = {n.uri: n.node_type for n in graph.nodes}
        edges = [e for e in graph.edges if uri in (e.source_uri, e.target_uri)]
        wrong = [
            e for e in edges
            if edge_fits(e, types) and not edge_fits(e, types | {uri: node_type})
        ]
        if wrong:
            others = {nodes[e.target_uri if e.source_uri == uri else e.source_uri].label for e in wrong}
            raise ValueError(
                f"A {_TYPE_NAMES[node_type]} cannot have the relationships this term has with "
                f"{', '.join(sorted(others))}. Remove them first"
            )
        node.node_type = node_type
        for name in ("property_type", "range_datatype"):
            node.properties.pop(name, None)
        if node_type == "property":
            item = (await load_bound(session, ontology_id)).get(uri)
            if item is not None and item.kind == "column":
                node.properties["property_type"] = "datatype"  # A column holds a value.
        await cls.replace_nodes(session, ontology_id, [uri], [node], edges)
        return node

    @classmethod
    async def delete_term(cls, session: AsyncSession, ontology_id: UUID, uri: str) -> None:
        """Delete a term of any kind and its relationships.

        Raises:
            KeyError: If no term has this address.
        """
        await cls.lock(session, ontology_id)
        present = await cls.find_node(session, ontology_id, uri)
        if present is None:
            raise KeyError(uri)
        # An exported term is deprecated with the text it has now, and that
        # text is how it is recognized if it comes back.
        exported = await load_exported(session, ontology_id)
        if uri in exported:
            keep_text(exported[uri], present)
        if item := (await load_bound(session, ontology_id)).get(uri):
            item.accepted_hash = text_hash(present.label, present.definition)
        await session.flush()
        await execute_age_query(
            session,
            cls.graph_name(ontology_id),
            "MATCH (n {uri: $uri}) DETACH DELETE n",
            params={"uri": uri},
        )

    # ------------------------------------------------------------------
    # Write operations -- Relationships
    # ------------------------------------------------------------------

    @classmethod
    async def add_relationship(
        cls,
        session: AsyncSession,
        ontology_id: UUID,
        source_uri: str,
        target_uri: str,
        rel_type: str,
    ) -> None:
        """Create a typed edge between two nodes.

        Any alphanumeric/underscore relationship type is accepted.
        The type is sanitized (uppercased, special chars replaced with
        underscores) before being used as a Cypher edge label.

        Raises:
            DuplicateTermError: If the relationship already exists.
            MissingTermError: If one of the two terms is not in the ontology.
        """
        safe_type = _sanitize_rel_type(rel_type)
        await cls.lock(session, ontology_id)
        for uri in (source_uri, target_uri):
            if not await cls.find_node(session, ontology_id, uri):
                raise MissingTermError(f"{uri} is not in the ontology")
        rows = await execute_age_query(
            session,
            cls.graph_name(ontology_id),
            f"MATCH (a {{uri: $source_uri}})-[r:{safe_type}]->(b {{uri: $target_uri}}) RETURN r",
            params={"source_uri": source_uri, "target_uri": target_uri},
        )
        if rows:
            raise DuplicateTermError("These two terms already have this relationship")
        await cls._create_edge(session, ontology_id, source_uri, target_uri, safe_type)

    @classmethod
    async def delete_relationship(
        cls,
        session: AsyncSession,
        ontology_id: UUID,
        source_uri: str,
        target_uri: str,
        rel_type: str,
    ) -> None:
        """Delete a specific edge between two nodes."""
        name = cls.graph_name(ontology_id)
        safe_type = _sanitize_rel_type(rel_type)

        cypher = (
            f"MATCH (a {{uri: $source_uri}})-[r:{safe_type}]->(b {{uri: $target_uri}}) "
            "DELETE r"
        )
        await execute_age_query(
            session,
            name,
            cypher,
            params={"source_uri": source_uri, "target_uri": target_uri},
        )
        logger.debug(
            "Deleted relationship %s -> %s [%s] from graph '%s'",
            source_uri,
            target_uri,
            safe_type,
            name,
        )

    # ------------------------------------------------------------------
    # Bulk build from LLM output
    # ------------------------------------------------------------------

    @classmethod
    async def build_from_llm_output(
        cls,
        session: AsyncSession,
        ontology_id: UUID,
        assembled: dict,
        namespace_uri: str,
    ) -> BuildResult:
        """Add the LLM assembly output to the graph.

        *assembled* is expected to have keys ``classes``, ``properties``,
        and ``relationships`` as produced by ``LLMClient.assemble_ontology``.
        A term that is already there is completed, never added again. What
        cannot be added is named in the result.
        """
        index = await cls.load_index(session, ontology_id)
        result = BuildResult()

        def address(value: Any) -> str:
            return resolve_address(value, namespace_uri) if isinstance(value, str) else ""

        # The model names a term by the address it gave it, which may not be the
        # one the term gets.
        given: dict[tuple[str, str], str] = {}

        async def add_node(node: GraphNode) -> str:
            asked = node.uri
            node.uri = index.address_for(asked, node.node_type, node.label)
            given[node.node_type, same_address(asked)] = node.uri
            if await cls.merge_node(session, ontology_id, index, node) == "created":
                result.created += 1
            else:
                result.already_there += 1
            return node.uri

        def reference(value: Any, *kinds: str) -> str:
            """The address of a term that the model refers to, trying *kinds* in order."""
            asked = address(value)
            for kind in kinds:
                if (kind, same_address(asked)) in given:
                    return given[kind, same_address(asked)]
                if there := index.landing(asked, kind):
                    return there
            if any(index.is_certified(node.uri) for node in index.at(asked)):
                result.skipped.append(
                    f"a relationship with {asked}: only a person can join it to a certified term"
                )
                return ""
            return asked

        async def add_edge(source: str, target: str, rel_type: str) -> None:
            if not source or not target:
                return
            outcome = await cls.merge_edge(
                session, ontology_id, index, source, target, rel_type
            )
            if outcome == "missing":
                result.skipped.append(
                    f"relationship {source} {rel_type} {target}: a term is missing"
                )
            elif outcome == "conflict":
                result.skipped.append(
                    f"range {target} of {source}: the property holds a datatype"
                )
            elif outcome == "circle":
                result.skipped.append(
                    f"relationship {source} {rel_type} {target}: since a merge it leads to itself"
                )
            elif outcome == "created":
                result.relationships += 1

        # 1. All classes first: a class may name a parent that comes later.
        classes = [
            c for c in assembled.get("classes") or [] if isinstance(c, dict) and address(c.get("uri"))
        ]
        parents: list[tuple[str, str]] = []
        for data in classes:
            uri = address(data["uri"])
            node = named_node(
                uri=uri,
                label=str(data.get("label") or data["uri"]),
                synonyms=data.get("synonyms"),
                description=data.get("description") or "",
            )
            uri = await add_node(node)
            if address(data.get("parent")):
                parents.append((uri, data["parent"]))
        for child, parent in parents:
            await add_edge(child, reference(parent, "class"), "SUBCLASS_OF")

        # 2. Properties, with their domain and range
        for data in assembled.get("properties") or []:
            if not isinstance(data, dict) or not address(data.get("uri")):
                continue
            uri = address(data["uri"])
            domain, range_ = (reference(data.get(k), "class") for k in ("domain", "range"))
            node = named_node(
                uri=uri,
                label=str(data.get("label") or data["uri"]),
                synonyms=data.get("synonyms"),
                description=data.get("description") or "",
                node_type="property",
                properties={"range_datatype": range_} if range_.startswith("xsd:") else {},
            )
            uri = await add_node(node)
            if domain:
                await add_edge(uri, domain, "DOMAIN")
            if range_ and not range_.startswith("xsd:"):
                await add_edge(uri, range_, "RANGE")

        # 3. Explicit relationships
        for data in assembled.get("relationships") or []:
            if not isinstance(data, dict):
                continue
            kind = str(data.get("type") or "").upper()
            source = reference(
                data.get("source_uri"),
                *(("property", "class") if kind in ("DOMAIN", "RANGE") else ("class", "property")),
            )
            target = reference(
                data.get("target_uri"),
                *(("property", "class") if kind == "HAS_PROPERTY" else ("class", "property")),
            )
            if source and target and data.get("type"):
                await add_edge(source, target, str(data["type"]))

        for reason in result.skipped:
            logger.warning("Left out of ontology %s: %s", ontology_id, reason)
        logger.info(
            "Built graph from LLM output: %d new terms, %d already there, "
            "%d relationships, %d left out",
            result.created,
            result.already_there,
            result.relationships,
            len(result.skipped),
        )
        result.addresses = given
        return result
