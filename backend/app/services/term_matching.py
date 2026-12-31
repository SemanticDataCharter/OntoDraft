"""Which of our own terms mean the same as a certified term from Auto Ontology.

OntoDraft suggests, a person decides. Nothing here merges two terms without the
hash of a preview that was shown.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.auto_ontology import AutoOntologyItem
from app.models.matching import TermDocument, TermMerge, TermPair
from app.models.ontology import ConceptProvenance, Document, Ontology
from app.services.auto_ontology import text_hash
from app.services.exported_terms import keep_text
from app.services.graph_service import (
    GraphData,
    GraphEdge,
    GraphNode,
    GraphService,
    TermIndex,
    edge_fits,
    leads_up,
)
from app.utils.addresses import as_namespace, resolve_address, same_address
from app.utils.labels import clean_synonyms

DIFFERENT = "different"
RELATED = "related"

_KINDS = {"class": "a class", "property": "a property", "concept": "a term without a type"}


class MatchingRefused(ValueError):
    """What a person asked for cannot be done. The message says why."""


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def comparable(name: str) -> str:
    """A name without capitals, spaces, hyphens and other signs: "E-mail" is "email"."""
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", name).casefold())


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def texts_hash(own: GraphNode, certified: GraphNode) -> str:
    """The texts that a suggestion by the language model was made from."""
    return _digest([
        [node.label, node.description or "", node.definition, node.synonyms] for node in (own, certified)
    ])


# ---------------------------------------------------------------------------
# What there is
# ---------------------------------------------------------------------------


@dataclass
class Pair:
    own: GraphNode
    certified: GraphNode
    by_name: bool
    reason: str = ""  # the language model's
    answer: str = ""
    merged_before: bool = False
    problem: str = ""  # why the two cannot be merged


@dataclass
class Merged:
    """A merge that is in the graph now."""

    record: TermMerge
    node: GraphNode
    can_undo: bool  # the last one of its term


@dataclass
class Group:
    """One line of the coverage view."""

    node: GraphNode
    where: str  # both | databases | here
    documents: list[str] = field(default_factory=list)


@dataclass
class Matching:
    graph: GraphData
    index: TermIndex
    own: list[GraphNode]
    certified: list[GraphNode]
    rows: dict[tuple[str, str], TermPair]
    records: list[TermMerge]
    pairs: list[Pair]
    merges: list[Merged]


def _problem(own: GraphNode, certified: GraphNode) -> str:
    types = own.node_type, certified.node_type
    if "concept" in types or types[0] == types[1]:
        return ""
    return f"Yours is {_KINDS[types[0]]} and the certified term is {_KINDS[types[1]]}."


def _names(node: GraphNode, table: GraphNode | None = None) -> set[str]:
    names = [node.label, *node.synonyms]
    if table:
        names += [f"{table.label} {node.label}"]
    return {name for name in map(comparable, names) if name}


async def load(session: AsyncSession, ontology: Ontology) -> Matching:
    """Lock the ontology and find its pairs."""
    # Nobody else changes the ontology until the transaction ends.
    await GraphService.lock(session, ontology.id)
    graph = await GraphService.get_graph(session, ontology.id)
    index = await GraphService.load_index(session, ontology.id)
    namespace = as_namespace(ontology.namespace_uri)
    certified = [n for n in graph.nodes if index.is_certified(n.uri)]
    own = [
        n for n in graph.nodes
        if n.uri not in index.bound and n.uri.startswith(namespace) and n.node_type in _KINDS
    ]
    rows = {
        (row.own_uri, row.certified_uri): row
        for row in await session.scalars(select(TermPair).where(TermPair.ontology_id == ontology.id))
    }
    records = list(await session.scalars(
        select(TermMerge).where(TermMerge.ontology_id == ontology.id)
        .order_by(TermMerge.created_at, TermMerge.id)
    ))

    by_name: dict[str, list[GraphNode]] = defaultdict(list)
    items = {item.id: item for item in index.bound.values()}
    for node in certified:
        parent = items.get(index.bound[node.uri].parent_id)
        for name in _names(node, index.nodes.get(parent.uri) if parent else None):
            by_name[name].append(node)
    before = {(r.own_uri, uri) for r in records for uri in (r.kept_uri, r.certified_uri)}
    by_uri = {n.uri: n for n in certified}
    pairs = []
    for node in own:
        same = {n.uri: n for name in _names(node) for n in by_name[name]}
        found = {uri: Pair(node, n, by_name=True) for uri, n in same.items()}
        for (own_uri, uri), row in rows.items():
            if own_uri != node.uri or uri not in by_uri:
                continue
            current = row.reason and row.texts_hash == texts_hash(node, by_uri[uri])
            if uri not in found and (current or row.answer):
                found[uri] = Pair(node, by_uri[uri], by_name=False)
            if uri in found:
                found[uri].reason = row.reason if current else ""
                found[uri].answer = row.answer
        for uri, pair in found.items():
            pair.problem = _problem(node, pair.certified)
            pair.merged_before = (node.uri, uri) in before
            pairs.append(pair)
    pairs.sort(key=lambda p: (p.own.label.casefold(), p.own.uri, not p.by_name, p.certified.label.casefold()))

    merges, last = [], {}
    for record in records:
        node = index.nodes.get(record.kept_uri)
        if node and not record.undone and record.own_uri in node.merged:
            last[record.kept_uri] = record.id
            merges.append(Merged(record, node, False))
    for merge in merges:
        merge.can_undo = last[merge.record.kept_uri] == merge.record.id
    return Matching(graph, index, own, certified, rows, records, pairs, merges)


# ---------------------------------------------------------------------------
# Merging
# ---------------------------------------------------------------------------


@dataclass
class Plan:
    """What a merge would do."""

    own: GraphNode
    certified: GraphNode
    result: GraphNode
    edges: list[GraphEdge]
    added_edges: list[GraphEdge]
    dropped: list[GraphEdge]
    new_synonyms: list[str]
    description_from_own: bool
    not_kept: dict[str, str]  # texts of our own term
    deprecated: str  # the address that later exports call deprecated

    @property
    def hash(self) -> str:
        return _digest([
            asdict(self.own), asdict(self.certified), asdict(self.result),
            sorted(_key(e) for e in self.edges), sorted(_key(e) for e in self.dropped),
        ])


def _key(edge: GraphEdge) -> tuple[str, str, str, str]:
    return edge.source_uri, edge.edge_type, edge.target_uri, edge.label or ""


def _moved(edge: GraphEdge, places: dict[str, str]) -> GraphEdge:
    return GraphEdge(
        places.get(edge.source_uri, edge.source_uri), places.get(edge.target_uri, edge.target_uri),
        edge.edge_type, edge.label,
    )


def _of(graph: GraphData, *uris: str) -> list[GraphEdge]:
    """Their relationships, in the same order each time."""
    return sorted((e for e in graph.edges if e.source_uri in uris or e.target_uri in uris), key=_key)


def is_exported(index: TermIndex, uri: str) -> bool:
    item = index.bound.get(uri)
    return uri in index.exported or bool(item and item.exported_before)


def plan(matching: Matching, own_uri: str, certified_uri: str) -> Plan:
    """What the merge gives, and what of it is not kept."""
    index = matching.index
    own, certified = index.nodes.get(own_uri), index.nodes.get(certified_uri)
    if own is None or certified is None or own not in _by_uri(matching.own, own_uri) or (
        not index.is_certified(certified_uri)
    ):
        raise MatchingRefused("The list has changed. Load it again.")
    if problem := _problem(own, certified):
        raise MatchingRefused(f"{problem} They cannot be merged.")

    # The address that something outside may point to stays.
    use_own = is_exported(index, own_uri) and not is_exported(index, certified_uri)
    kept, gone = (own_uri, certified_uri) if use_own else (certified_uri, own_uri)
    known = {name.casefold() for name in (certified.label, *certified.synonyms)}
    new_synonyms = []
    for name in clean_synonyms([own.label, *own.synonyms]):
        if name.casefold() not in known:
            known.add(name.casefold())
            new_synonyms.append(name)
    properties = {
        **{k: v for k, v in own.properties.items() if k in ("property_type", "range_datatype")},
        **certified.properties,
        "merged": [*certified.merged, *own.merged, own_uri],
        "replaces": [*certified.replaces, *own.replaces, gone],
    }
    if own.properties.get("edited"):
        properties["edited"] = True
    if names := [*certified.synonyms, *new_synonyms]:
        properties["synonyms"] = names
    result = GraphNode(
        uri=kept,
        label=certified.label,
        description=certified.description or own.description,
        node_type=certified.node_type if own.node_type == "concept" else own.node_type,
        properties=properties,
    )

    places = {own_uri: kept, certified_uri: kept}
    types_before = {n.uri: n.node_type for n in matching.graph.nodes}
    types = types_before | {gone: result.node_type, kept: result.node_type}
    others = [e for e in matching.graph.edges if not {e.source_uri, e.target_uri} & places.keys()]
    edges: list[GraphEdge] = []
    added, dropped = [], []
    # The certified term's own first: they are there already.
    for uri in (certified_uri, own_uri):
        for edge in _of(matching.graph, uri):
            moved = _moved(edge, places)
            if uri == own_uri and certified_uri in (edge.source_uri, edge.target_uri):
                continue  # Between the two: named once.
            if (
                moved.source_uri == moved.target_uri
                or (edge_fits(edge, types_before) and not edge_fits(moved, types))
                or (moved.edge_type == "SUBCLASS_OF"
                    and leads_up((_key(e)[:3] for e in others + edges), moved.target_uri, moved.source_uri))
                or (moved.edge_type == "RANGE" and "range_datatype" in properties
                    and moved.source_uri == kept)
            ):
                dropped.append(edge)
            elif _key(moved)[:3] not in {_key(e)[:3] for e in edges}:
                edges.append(moved)
                if uri == own_uri:
                    added.append(moved)
    not_kept = {}
    if own.description and result.description != own.description:
        not_kept["description"] = own.description
    if own.definition and own.definition != certified.definition:
        not_kept["definition"] = own.definition
    return Plan(
        own, certified, result, edges, added, dropped, new_synonyms,
        bool(own.description and not certified.description), not_kept,
        gone if gone in index.exported else "",
    )


def plan_all(matching: Matching, pairs: Iterable[tuple[str, str]]) -> list[Plan]:
    """What merging the pairs one after the other gives. Each sees what the earlier ones did."""
    pairs = list(pairs)
    if not pairs:
        raise MatchingRefused("Nothing was chosen.")
    if len({own for own, _ in pairs}) != len(pairs):
        raise MatchingRefused("One of your terms can be merged with one certified term only.")
    plans = []
    places: dict[str, str] = {}  # an earlier merge can move a certified term
    for own_uri, certified_uri in pairs:
        p = plan(matching, own_uri, places.get(certified_uri, certified_uri))
        plans.append(p)
        places[certified_uri] = p.result.uri
        matching = _after(matching, p)
    return plans


def _after(matching: Matching, p: Plan) -> Matching:
    """The ontology as a merge would leave it, without changing anything."""
    gone = {p.own.uri, p.certified.uri}
    nodes = [n for n in matching.graph.nodes if n.uri not in gone] + [p.result]
    edges = [e for e in matching.graph.edges if not gone & {e.source_uri, e.target_uri}] + p.edges
    bound = dict(matching.index.bound)
    bound[p.result.uri] = bound.pop(p.certified.uri)
    index = TermIndex(
        {n.uri: n for n in nodes}, {_key(e)[:3] for e in edges}, matching.index.exported, bound
    )
    return replace(
        matching, graph=GraphData(nodes=nodes, edges=edges), index=index,
        own=[n for n in matching.own if n.uri != p.own.uri],
        certified=[n for n in matching.certified if n.uri != p.certified.uri] + [p.result],
    )


def _by_uri(nodes: list[GraphNode], uri: str) -> list[GraphNode]:
    return [n for n in nodes if n.uri == uri]


async def merge(session: AsyncSession, ontology: Ontology, shown: dict[tuple[str, str], str]) -> int:
    """Merge the pairs in *shown*, each with the hash of the preview a person saw."""
    changed = "Something has changed since. Look at the preview again."
    matching = await load(session, ontology)
    if [p.hash for p in plan_all(matching, shown)] != list(shown.values()):
        raise MatchingRefused(changed)
    places: dict[str, str] = {}
    for (own_uri, certified_uri), seen in shown.items():
        p = plan(matching, own_uri, places.get(certified_uri, certified_uri))
        if p.hash != seen:
            raise MatchingRefused(changed)
        places[certified_uri] = await _merge_one(session, ontology, matching, p)
        matching = await load(session, ontology)
    return len(shown)


async def _merge_one(session: AsyncSession, ontology: Ontology, matching: Matching, p: Plan) -> str:
    index = matching.index
    item = index.bound[p.certified.uri]
    session.add(TermMerge(
        ontology_id=ontology.id, item_id=item.id, created_at=_now(),
        kept_uri=p.result.uri, own_uri=p.own.uri, certified_uri=p.certified.uri,
        before={
            "own": asdict(p.own), "certified": asdict(p.certified),
            "own_edges": [asdict(e) for e in _of(matching.graph, p.own.uri)],
            "certified_edges": [asdict(e) for e in _of(matching.graph, p.certified.uri)],
        },
        added={
            "synonyms": p.new_synonyms,
            "description": p.own.description if p.description_from_own else "",
            "edges": [asdict(e) for e in p.added_edges],
            "dropped": [asdict(e) for e in p.dropped],
            "node_type": p.result.node_type,
        },
        exported=False, undone=False,
    ))
    if p.own.uri in index.exported:
        keep_text(index.exported[p.own.uri], p.own)
    await GraphService.replace_nodes(
        session, ontology.id, [p.own.uri, p.certified.uri], [p.result], p.edges
    )
    await _move_address(session, matching, item, p.certified.uri, p.result.uri)
    await session.flush()
    return p.result.uri


async def _move_address(
    session: AsyncSession, matching: Matching, item: AutoOntologyItem, old: str, new: str
) -> None:
    """The certified term has another address now. What was answered about it stays."""
    if old == new:
        return
    item.uri = new
    for (own_uri, certified_uri), row in matching.rows.items():
        if certified_uri == old and (own_uri, new) not in matching.rows:
            row.certified_uri = new
    await session.flush()


# ---------------------------------------------------------------------------
# Taking a merge apart
# ---------------------------------------------------------------------------


async def undo(session: AsyncSession, ontology: Ontology, merge_id: UUID) -> GraphNode:
    """Give back both terms. What was changed since the merge stays.

    Returns our own term. After an export, the address that stayed keeps its
    certified text, so our own term may come back at another one.
    """
    matching = await load(session, ontology)
    merge = next((m for m in matching.merges if m.record.id == merge_id), None)
    if merge is None:
        raise MatchingRefused("These two terms are not merged now.")
    if not merge.can_undo:
        raise MatchingRefused("Another term was merged into this one later. Take that one apart first.")
    record, kept, index = merge.record, merge.node, matching.index
    before, added = record.before, record.added
    if index.at(record.gone_uri):
        raise MatchingRefused(f"Another term has the address {record.gone_uri} now.")

    own = GraphNode(**before["own"])
    keeps_address = record.kept_uri == record.certified_uri or record.exported
    certified_uri = record.kept_uri if keeps_address else record.certified_uri
    if own.uri == certified_uri:
        own.uri = index.free_address(own.uri, own.node_type)

    properties = dict(kept.properties)
    names = [n for n in kept.synonyms if n not in added["synonyms"]]
    for name, values in (
        ("synonyms", names),
        ("merged", [u for u in kept.merged if u not in (record.own_uri, *own.merged)]),
        ("replaces", [u for u in kept.replaces if u not in (record.gone_uri, *own.replaces)]),
    ):
        if values:
            properties[name] = values
        else:
            properties.pop(name, None)
    was = GraphNode(**before["certified"])
    node_type = kept.node_type
    if node_type == added["node_type"] and node_type != was.node_type:
        node_type = was.node_type
        for name in ("property_type", "range_datatype"):
            properties.pop(name, None)
    if not was.properties.get("edited") and own.properties.get("edited"):
        properties.pop("edited", None)
    certified = GraphNode(
        uri=certified_uri, label=kept.label, node_type=node_type, properties=properties,
        description="" if added["description"] and kept.description == added["description"]
        else kept.description,
    )

    # The relationships since the merge stay with the certified term, unless
    # only our own term can have them.
    types = {n.uri: n.node_type for n in matching.graph.nodes}
    types |= {own.uri: own.node_type, certified.uri: certified.node_type}
    edges: dict[tuple, GraphEdge] = {}

    def put(edge: GraphEdge) -> None:
        if edge.source_uri in types and edge.target_uri in types and edge.source_uri != edge.target_uri:
            edges.setdefault(_key(edge)[:3], edge)

    def now(edge: GraphEdge, places: dict[str, str]) -> GraphEdge:
        """An old relationship, whose other end may have been merged since."""
        ends = {
            uri: node.uri for uri in (edge.source_uri, edge.target_uri)
            if uri not in places and (node := index.replaced_by(uri))
        }
        return _moved(edge, ends | places)

    given = {_key(now(GraphEdge(**e), {}))[:3] for e in added["edges"]}
    for edge in _of(matching.graph, kept.uri):
        if _key(edge)[:3] in given:
            continue
        moved = _moved(edge, {kept.uri: certified.uri})
        put(moved if edge_fits(moved, types) else _moved(edge, {kept.uri: own.uri}))
    places = {record.own_uri: own.uri, record.certified_uri: certified.uri}
    for edge in (GraphEdge(**e) for e in added["dropped"]):
        put(now(edge, places))
    for edge in (GraphEdge(**e) for e in before["own_edges"]):
        put(now(edge, places))

    await GraphService.replace_nodes(
        session, ontology.id, [kept.uri], [certified, own], edges.values()
    )
    record.undone = True
    # Other merges can still be taken apart: what they kept names the terms of now.
    own_now, certified_now = {kept.uri: own.uri}, {kept.uri: certified.uri}
    for other in matching.merges:
        if other.record is record:
            continue
        later = matching.merges.index(other) > matching.merges.index(merge)
        ends = {other.record.own_uri: other.node.uri, other.record.certified_uri: other.node.uri}

        def follow(value: dict) -> dict:
            edge = GraphEdge(**value)
            if later:
                ours = _key(_moved(edge, ends))[:3] in given
                return asdict(_moved(edge, own_now if ours else certified_now))
            return asdict(_moved(edge, places))

        other.record.before = other.record.before | {
            name: [follow(e) for e in other.record.before[name]] for name in ("own_edges", "certified_edges")
        }
        other.record.added = other.record.added | {
            name: [follow(e) for e in other.record.added[name]] for name in ("edges", "dropped")
        }
    item = index.bound[kept.uri]
    await _move_address(session, matching, item, kept.uri, certified.uri)
    for uri in (record.own_uri, record.certified_uri):
        if uri in index.exported:
            index.exported[uri].replaced_by = None
    if own.uri != record.own_uri:
        for row in await session.scalars(select(TermDocument).where(
            TermDocument.ontology_id == ontology.id, TermDocument.uri == record.own_uri
        )):
            row.uri = own.uri
    await session.flush()
    return own


async def follow_graph(session: AsyncSession, ontology_id: UUID) -> None:
    """After a version was restored: find the certified terms that a merge had moved."""
    index = await GraphService.load_index(session, ontology_id)
    records = list(await session.scalars(
        select(TermMerge).where(TermMerge.ontology_id == ontology_id)
        .order_by(TermMerge.created_at.desc(), TermMerge.id)
    ))
    items = {item.id: item for item in index.bound.values()}
    for item_id in dict.fromkeys(r.item_id for r in records):
        item = items.get(item_id)
        mine = [r for r in records if r.item_id == item_id]
        if item is None:
            continue
        merged = [
            r.kept_uri for r in mine
            if r.kept_uri in index.nodes and r.own_uri in index.nodes[r.kept_uri].merged
        ]
        known = [u for r in mine for u in (r.kept_uri, r.certified_uri) if u in index.nodes]
        same = [
            u for u in known
            if text_hash(index.nodes[u].label, index.nodes[u].definition) == item.accepted_hash
        ]
        own = {r.own_uri for r in mine}
        for uri in [*merged, *same, *(u for u in known if u not in own)]:
            item.uri = uri
            break
        for record in mine:
            node = index.nodes.get(record.kept_uri)
            if node:
                record.undone = record.own_uri not in node.merged
    await session.flush()


# ---------------------------------------------------------------------------
# Other answers
# ---------------------------------------------------------------------------


async def answer(
    session: AsyncSession, ontology: Ontology, pairs: Iterable[tuple[str, str]], value: str
) -> int:
    """Remember that two terms are different, or take that back with an empty *value*."""
    matching = await load(session, ontology)
    listed = {(p.own.uri, p.certified.uri): p for p in matching.pairs}
    pairs = list(dict.fromkeys(pairs))
    if not pairs:
        raise MatchingRefused("Nothing was chosen.")
    if any(pair not in listed for pair in pairs):
        raise MatchingRefused("The list has changed. Load it again.")
    for own_uri, certified_uri in pairs:
        row = matching.rows.get((own_uri, certified_uri))
        if row is None:
            row = TermPair(
                ontology_id=ontology.id, own_uri=own_uri, certified_uri=certified_uri,
                reason="", texts_hash="", answer="",
            )
            session.add(row)
        row.answer, row.answered_at = value, _now() if value else None
        if value == RELATED and (certified_uri, "RELATED_TO", own_uri) not in matching.index.edges:
            await GraphService.merge_edge(
                session, ontology.id, matching.index, own_uri, certified_uri, "RELATED_TO"
            )
    await session.flush()
    return len(pairs)


# ---------------------------------------------------------------------------
# Documents, and where a term was found
# ---------------------------------------------------------------------------


async def record_documents(
    session: AsyncSession,
    ontology_id: UUID,
    namespace_uri: str,
    found: Iterable[tuple[UUID, str, dict]],
    addresses: dict[tuple[str, str], str],
) -> None:
    """Remember in which document each term was found.

    *found* holds what the model took from each document, before it put all of
    it together. That can have changed an address, so names count as well.
    """
    index = await GraphService.load_index(session, ontology_id)
    given = set(addresses.values())
    by_name = {
        (node.node_type, comparable(name)): node.uri
        for node in index.nodes.values() if node.uri in given
        for name in (node.label, *node.synonyms)
    }
    rows = {
        (row.uri, row.document_id)
        for row in await session.scalars(
            select(TermDocument).where(TermDocument.ontology_id == ontology_id)
        )
    }
    for document_id, kind, data in found:
        asked = data.get("uri")
        asked = resolve_address(asked, namespace_uri) if isinstance(asked, str) else ""
        uri = addresses.get((kind, same_address(asked))) or by_name.get(
            (kind, comparable(str(data.get("label") or "")))
        )
        if uri and (uri, document_id) not in rows:
            rows.add((uri, document_id))
            session.add(TermDocument(ontology_id=ontology_id, uri=uri, document_id=document_id))
    await session.flush()


async def coverage(session: AsyncSession, ontology: Ontology, matching: Matching) -> list[Group]:
    """Every term once: in both, only in the databases, or only here."""
    names = dict((await session.execute(
        select(Document.id, Document.filename).where(Document.ontology_id == ontology.id)
    )).all())
    of_address: dict[str, set[UUID]] = defaultdict(set)
    recorded = set()
    for row in await session.scalars(
        select(TermDocument).where(TermDocument.ontology_id == ontology.id)
    ):
        of_address[same_address(row.uri)].add(row.document_id)
        recorded.add(row.document_id)
    # Before 4.4.0, only the names the model used at first were kept.
    of_name: dict[str, set[UUID]] = defaultdict(set)
    if older := set(names) - recorded:
        for document_id, uri, data in await session.execute(
            select(
                ConceptProvenance.document_id, ConceptProvenance.concept_uri,
                ConceptProvenance.extracted_data,
            ).where(
                ConceptProvenance.ontology_id == ontology.id, ConceptProvenance.document_id.in_(older),
                ConceptProvenance.concept_uri != "_assembly",
            )
        ):
            of_address[same_address(resolve_address(uri, ontology.namespace_uri))].add(document_id)
            of_name[comparable(str((data or {}).get("label") or ""))].add(document_id)
    groups = []
    for node in matching.graph.nodes:
        certified = matching.index.is_certified(node.uri)
        found: set[UUID] = set()
        if not certified or node.merged:
            for uri in node.merged or [node.uri]:
                found |= of_address.get(same_address(uri), set())
            for name in (node.label, *node.synonyms):
                found |= of_name.get(comparable(name), set())
        where = ("both" if node.merged else "databases") if certified else "here"
        groups.append(Group(node, where, sorted(names[i] for i in found if i in names)))
    return sorted(groups, key=lambda g: (g.node.label.casefold(), g.node.uri))
