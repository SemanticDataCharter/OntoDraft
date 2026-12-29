"""Graph service for managing Apache AGE ontology graphs.

All methods interact with a per-ontology Apache AGE graph via Cypher queries
executed through the ``execute_age_query`` database helper.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import create_age_graph, execute_age_query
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


XSD_NAMESPACE = "http://www.w3.org/2001/XMLSchema#"

_ABSOLUTE_IRI = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]*://|(urn|tag|info|did|ark|doi):)", re.IGNORECASE)


def resolve_address(uri: str, namespace_uri: str) -> str:
    """Return the full address of a term.

    A language model answers with fragments (``Pump``), while the editor and an
    import use full addresses. Without one form, the same term could be stored
    twice and exported at one address with two labels. ``xsd:`` datatypes keep
    their short form.
    """
    uri = uri.strip()
    if uri.startswith(XSD_NAMESPACE):
        return "xsd:" + uri[len(XSD_NAMESPACE):]
    if not uri or uri.startswith("xsd:") or _ABSOLUTE_IRI.match(uri):
        return uri
    if not namespace_uri.endswith(("#", "/")):
        namespace_uri += "#"
    return namespace_uri + re.sub(r"\s+", "_", uri.lstrip("#"))


class DuplicateTermError(ValueError):
    """The address, or the relationship, is already in the ontology."""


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
    node_type: str = "class"  # class | property | individual
    properties: dict[str, Any] = field(default_factory=dict)

    @property
    def synonyms(self) -> list[str]:
        """Other names of the term, kept in ``properties["synonyms"]``."""
        return clean_synonyms(self.properties.get("synonyms"))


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


@dataclass
class BuildResult:
    """What adding a set of terms did to the graph."""

    created: int = 0
    already_there: int = 0
    relationships: int = 0
    skipped: list[str] = field(default_factory=list)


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
        for row in node_rows:
            props = _vertex_props(row[0])
            node_type = props.get("node_type", "")
            # Derive from the AGE vertex label if node_type property is absent
            if not node_type:
                node_type = props.get("_label", "class").lower()
            graph.nodes.append(
                GraphNode(
                    uri=props.get("uri", ""),
                    label=props.get("label", ""),
                    description=props.get("description", ""),
                    node_type=node_type or "class",
                    properties={
                        k: v
                        for k, v in props.items()
                        if not k.startswith("_")
                        and k not in ("uri", "label", "description", "node_type")
                    },
                )
            )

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
        """Return all :Class node URIs in the graph."""
        name = cls.graph_name(ontology_id)
        rows = await execute_age_query(
            session,
            name,
            "MATCH (n:Class) RETURN n",
            columns="n agtype",
        )
        uris = []
        for row in rows:
            uri = _vertex_props(row[0]).get("uri", "")
            if uri:
                uris.append(uri)
        return uris

    # ------------------------------------------------------------------
    # Write operations -- Classes
    # ------------------------------------------------------------------

    @classmethod
    async def add_class(
        cls,
        session: AsyncSession,
        ontology_id: UUID,
        uri: str,
        label: str,
        description: str = "",
        parent_uri: str | None = None,
        synonyms: list[str] | None = None,
    ) -> None:
        """Create a class at a new address, optionally under a parent class.

        Raises:
            DuplicateTermError: If a term already has this address.
            MissingTermError: If the parent is not in the ontology.
        """
        await cls.lock(session, ontology_id)
        if await cls.find_node(session, ontology_id, uri):
            raise DuplicateTermError(f"A term already has the address {uri}")
        if parent_uri and not await cls.find_node(session, ontology_id, parent_uri):
            raise MissingTermError(f"The parent {parent_uri} is not in the ontology")

        await cls._create_node(
            session,
            ontology_id,
            GraphNode(
                uri=uri,
                label=label,
                description=description,
                properties={"synonyms": names} if (names := clean_synonyms(synonyms, label)) else {},
            ),
        )
        if parent_uri:
            await cls._create_edge(session, ontology_id, uri, parent_uri, "SUBCLASS_OF")

    @classmethod
    async def find_node(
        cls, session: AsyncSession, ontology_id: UUID, uri: str
    ) -> dict[str, Any] | None:
        """Return the properties of the node at *uri*, or None."""
        rows = await execute_age_query(
            session,
            cls.graph_name(ontology_id),
            "MATCH (n {uri: $uri}) RETURN n",
            params={"uri": uri},
            columns="n agtype",
        )
        return _vertex_props(rows[0][0]) if rows else None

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
            index.nodes[node.uri] = node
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
            terms is not in the ontology, or ``"conflict"`` when a property
            that holds a datatype is given a class as its range.
        """
        edge = (source_uri, _sanitize_rel_type(rel_type), target_uri)
        if edge in index.edges:
            return "present"
        if source_uri not in index.nodes or target_uri not in index.nodes:
            return "missing"
        if edge[1] == "RANGE" and "range_datatype" in index.nodes[source_uri].properties:
            return "conflict"
        await cls._create_edge(
            session, ontology_id, source_uri, target_uri, edge[1], label
        )
        index.edges.add(edge)
        return "created"

    @classmethod
    async def update_class(
        cls,
        session: AsyncSession,
        ontology_id: UUID,
        uri: str,
        label: str | None = None,
        description: str | None = None,
        synonyms: list[str] | None = None,
    ) -> None:
        """Update properties on an existing :Class node."""
        name = cls.graph_name(ontology_id)
        set_clauses: list[str] = []
        params: dict[str, Any] = {"uri": uri}

        if label is not None:
            set_clauses.append("n.label = $label")
            params["label"] = label
        if description is not None:
            set_clauses.append("n.description = $description")
            params["description"] = description
        if synonyms is not None:
            set_clauses.append("n.synonyms = $synonyms")
            params["synonyms"] = clean_synonyms(synonyms, label or "")

        if not set_clauses:
            return
        # Text a person wrote is not completed or replaced from documents.
        set_clauses.append("n.edited = true")

        cypher = (
            f"MATCH (n:Class {{uri: $uri}}) SET {', '.join(set_clauses)}"
        )
        await execute_age_query(session, name, cypher, params=params)
        logger.debug("Updated class '%s' in graph '%s'", uri, name)

    @classmethod
    async def delete_class(
        cls,
        session: AsyncSession,
        ontology_id: UUID,
        uri: str,
    ) -> None:
        """Delete a :Class node and all edges connected to it."""
        name = cls.graph_name(ontology_id)
        await execute_age_query(
            session,
            name,
            "MATCH (n:Class {uri: $uri}) DETACH DELETE n",
            params={"uri": uri},
        )
        logger.debug("Deleted class '%s' from graph '%s'", uri, name)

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

        async def add_node(node: GraphNode) -> bool:
            outcome = await cls.merge_node(session, ontology_id, index, node)
            if outcome == "conflict":
                result.skipped.append(
                    f"{node.node_type} {node.uri}: another kind of term has this address"
                )
            elif outcome == "created":
                result.created += 1
            else:
                result.already_there += 1
            return outcome != "conflict"

        async def add_edge(source: str, target: str, rel_type: str) -> None:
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
            if await add_node(node) and address(data.get("parent")):
                parents.append((uri, address(data["parent"])))
        for child, parent in parents:
            await add_edge(child, parent, "SUBCLASS_OF")

        # 2. Properties, with their domain and range
        for data in assembled.get("properties") or []:
            if not isinstance(data, dict) or not address(data.get("uri")):
                continue
            uri, domain, range_ = (address(data.get(k)) for k in ("uri", "domain", "range"))
            node = named_node(
                uri=uri,
                label=str(data.get("label") or data["uri"]),
                synonyms=data.get("synonyms"),
                description=data.get("description") or "",
                node_type="property",
                properties={"range_datatype": range_} if range_.startswith("xsd:") else {},
            )
            if not await add_node(node):
                continue
            if domain:
                await add_edge(uri, domain, "DOMAIN")
            if range_ and not range_.startswith("xsd:"):
                await add_edge(uri, range_, "RANGE")

        # 3. Explicit relationships
        for data in assembled.get("relationships") or []:
            if not isinstance(data, dict):
                continue
            source, target = address(data.get("source_uri")), address(data.get("target_uri"))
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
        return result
