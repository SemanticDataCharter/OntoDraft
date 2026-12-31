"""Bringing what people certified in Auto Ontology into an ontology.

One rule runs through all of this: OntoDraft suggests and shows, a person
decides. Nothing joins an existing term, changes a text, moves an address or
disappears by itself.
"""

from __future__ import annotations

import csv
import io
import json
import logging
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.auto_ontology import AutoOntologyItem, AutoOntologySource
from app.models.ontology import ExportedTerm, Ontology
from app.services.auto_ontology import (
    AutoOntologyClient,
    Item,
    Reading,
    text_hash,
)
from app.services.graph_service import GraphNode, GraphService, TermIndex
from app.services.source_terms import restore_merged
from app.utils.addresses import (
    address_from_label,
    as_namespace,
    is_valid_address,
)
from app.utils.labels import clean_synonyms

logger = logging.getLogger(__name__)

STALLED = timedelta(minutes=5)

# What an item is to this ontology.
NEW = "new"  # it may be added
HELD = "held"  # a person has to see it first
BLOCKED = "blocked"  # not certified, without a definition, ...
IN = "in"
CHANGED = "changed"  # certified with another text than the one here
UNCERTIFIED = "uncertified"  # here, and no longer certified there
MISSING = "missing"  # here, and no longer there
DETACHED = "detached"  # here, and a person said that nothing there replaces it
REMOVED = "removed"  # it was here; it keeps its address


class ImportRefused(ValueError):
    """What a person asked for cannot be done. The message says why."""


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _review_hash(item: AutoOntologyItem) -> str:
    """A confirmation holds for this text and these reasons, and no others."""
    return text_hash(
        item.text_hash, json.dumps([sorted(item.holds or []), sorted(item.pii_columns or [])])
    )


def is_confirmed(item: AutoOntologyItem) -> bool:
    return not item.holds or item.confirmed_hash == _review_hash(item)


async def load_source(session: AsyncSession, ontology_id: UUID) -> AutoOntologySource | None:
    return await session.scalar(
        select(AutoOntologySource).where(AutoOntologySource.ontology_id == ontology_id)
    )


async def load_items(session: AsyncSession, ontology_id: UUID) -> list[AutoOntologyItem]:
    rows = await session.scalars(
        select(AutoOntologyItem)
        .where(AutoOntologyItem.ontology_id == ontology_id)
        .order_by(AutoOntologyItem.name, AutoOntologyItem.id)
    )
    return list(rows)


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------


def is_reading(source: AutoOntologySource | None) -> bool:
    """Whether a reading is on its way. One that stopped getting further is not."""
    return bool(source and source.reading_since and _now() - source.reading_since < STALLED)


async def note_progress(session: AsyncSession, ontology_id: UUID, done: int, total: int) -> None:
    source = await load_source(session, ontology_id)
    if source:
        source.reading_since, source.read_done, source.read_total = _now(), done, total


async def note_failure(session: AsyncSession, ontology_id: UUID, message: str) -> None:
    """What was read before stays as it is."""
    source = await load_source(session, ontology_id)
    if source:
        source.reading_since, source.error = None, message


async def start_reading(session: AsyncSession, ontology_id: UUID, version: str | None) -> None:
    await GraphService.lock(session, ontology_id)
    source = await load_source(session, ontology_id)
    if is_reading(source):
        raise ImportRefused("Auto Ontology is already being read.")
    if source is None:
        source = AutoOntologySource(ontology_id=ontology_id)
        session.add(source)
    if version is not None:
        source.stated_version = version.strip()
    source.reading_since, source.read_done, source.read_total, source.error = _now(), 0, 0, ""
    await session.flush()


async def store_reading(
    session: AsyncSession, ontology_id: UUID, reading: Reading, origin: str
) -> None:
    """Keep what was read. The ontology does not change.

    A text that a person has to see first is not kept, only its hash.
    """
    await GraphService.lock(session, ontology_id)
    source = await load_source(session, ontology_id)
    if source is None:
        raise ImportRefused("This ontology was deleted.")
    items = await load_items(session, ontology_id)
    known = {(i.kind, i.source_id): i for i in items}
    warnings = list(reading.warnings)
    if reading.from_queries:
        warnings.append(
            f"{reading.from_queries} attributes come from queries, not from columns. They cannot "
            "come in yet."
        )
    if source.origin and source.origin != origin and any(i.uri for i in items):
        warnings.append(f"The terms here came from {source.origin}. This is {origin}.")
    seen: set[UUID] = set()

    async def keep(read: Item, parent: AutoOntologyItem | None) -> AutoOntologyItem:
        row = known.get((read.kind, read.source_id))
        if row is None:
            row = AutoOntologyItem(
                ontology_id=ontology_id, kind=read.kind, source_id=read.source_id,
                confirmed_hash="", accepted_hash="", uri=None,
            )
            session.add(row)
        row.parent_id = parent.id if parent else None
        row.text_hash = read.text_hash
        row.columns = [asdict(c) for c in read.columns]
        row.tables = [asdict(t) for t in read.tables]
        row.blocked, row.holds, row.pii_columns = read.blocked, read.holds, read.pii_columns
        row.present, row.detached = True, False
        _set_text(row, read, keep_it=is_confirmed(row))
        await session.flush()
        seen.add(row.id)
        return row

    for term in reading.terms:
        row = await keep(term, None)
        for child in term.children:
            await keep(child, row)
    for row in items:
        if row.id in seen:
            continue
        if row.uri:
            row.present = False
        else:
            await session.delete(row)

    source.origin, source.read_at, source.reading_since = origin, _now(), None
    source.error, source.warnings = "", warnings
    await session.flush()


def _set_text(row: AutoOntologyItem, read: Item, keep_it: bool) -> None:
    """Keep a text, or only that there is one.

    The name is kept unless it quotes a value itself, so that a person can
    recognize the row. The definition of an uncertified one is of no use here.
    """
    row.text_withheld = not keep_it
    row.name = read.name if keep_it or not read.name_quotes else ""
    row.definition = read.definition if keep_it and read.certified else ""
    row.synonyms = read.synonyms if keep_it and read.certified else []


# ---------------------------------------------------------------------------
# What there is to decide
# ---------------------------------------------------------------------------


@dataclass
class View:
    """An item with what it is to the ontology now."""

    item: AutoOntologyItem
    state: str
    label: str = ""  # in the ontology
    definition: str = ""
    same_name: list[str] = field(default_factory=list)


@dataclass
class Match:
    """An address whose item is gone, and the item that may have replaced it."""

    old: AutoOntologyItem
    new: AutoOntologyItem | None = None
    by_column: bool = False


@dataclass
class Overview:
    index: TermIndex
    views: dict[UUID, View]
    matches: list[Match]

    @property
    def waiting(self) -> list[AutoOntologyItem]:
        """Items that need an answer before anything new gets an address."""
        return [m.old for m in self.matches if not m.old.detached]


def _state(item: AutoOntologyItem, node: GraphNode | None) -> str:
    if item.uri and (node is not None or not item.present):
        if item.detached:
            return DETACHED if node is not None else REMOVED
        if not item.present:
            # Removed here and gone there: nothing is waiting for an answer. An
            # address from a registry was never here, so it does wait.
            return MISSING if node is not None or item.added_at is None else REMOVED
        if item.blocked:
            return UNCERTIFIED
        if text_hash(node.label, node.definition) == item.text_hash:
            return IN
        return CHANGED if is_confirmed(item) else HELD
    if item.blocked:
        return BLOCKED
    if not is_confirmed(item):
        return HELD
    return REMOVED if item.uri and item.added_at else NEW


async def overview(session: AsyncSession, ontology_id: UUID) -> Overview:
    index = await GraphService.load_index(session, ontology_id)
    items = await load_items(session, ontology_id)
    bound = {i.uri for i in items if i.uri}
    names: dict[str, list[str]] = defaultdict(list)
    for node in index.nodes.values():
        if node.uri not in bound:
            for name in {n.casefold() for n in (node.label, *node.synonyms)}:
                names[name].append(node.uri)
    views = {}
    for item in items:
        node = index.nodes.get(item.uri or "")
        view = views[item.id] = View(item, _state(item, node))
        if node is not None:
            view.label, view.definition = node.label, node.definition
        elif item.name:
            view.same_name = names.get(item.name.casefold(), [])
    return Overview(index, views, suggest(items, {i for i, v in views.items() if v.state == REMOVED}))


def _column_ids(item: AutoOntologyItem) -> list[str]:
    columns = item.columns or []
    if item.kind == "column":  # The first is its own; the others point to it.
        columns = columns[:1]
    return [c["column_id"] for c in columns if c["column_id"]]


def _column_names(item: AutoOntologyItem) -> list[tuple]:
    columns = item.columns or []
    if item.kind == "column":
        columns = columns[:1]
    names = [(c["database"], c["schema"], c["table"], c["column"]) for c in columns]
    return [n for n in names if all(n)]


def _table_keys(item: AutoOntologyItem) -> tuple[frozenset, frozenset]:
    tables = item.tables or []
    ids = frozenset(t["table_id"] for t in tables if t["table_id"])
    # An SDC_Agents registry does not hold the name of the database.
    return ids, frozenset((t["schema"], t["table"]) for t in tables if t["schema"] and t["table"])


def suggest(items: Iterable[AutoOntologyItem], leave_out: set[UUID] = frozenset()) -> list[Match]:
    """For each address whose item is gone, the item of the same column.

    By the ids of the columns, which stay after a reset, then by the names of
    database, schema, table and column, which stay after the source was removed
    and read in again. The name of a table alone never makes a suggestion: two
    schemas can both have a "customer".
    """
    items = list(items)
    old = [i for i in items if i.uri and not i.present and i.id not in leave_out]
    free = [i for i in items if not i.uri and i.present]
    found: dict[UUID, tuple[AutoOntologyItem, bool]] = {}
    taken: set[UUID] = set()
    for keys, by_column in ((_column_ids, True), (_column_names, True)):
        holders: dict[tuple, list[AutoOntologyItem]] = defaultdict(list)
        for candidate in free:
            for key in keys(candidate):
                holders[candidate.kind, key].append(candidate)
        scores = []
        for item in old:
            shared: dict[UUID, int] = defaultdict(int)
            by_id = {}
            for key in keys(item):
                for candidate in holders[item.kind, key]:
                    shared[candidate.id] += 1
                    by_id[candidate.id] = candidate
            best = max(shared.values(), default=0)
            first = [by_id[i] for i, n in shared.items() if n == best]
            if len(first) == 1:  # Two that fit as well are no suggestion.
                scores.append((best, item, first[0]))
        for _, item, candidate in sorted(scores, key=lambda s: -s[0]):
            if item.id not in found and candidate.id not in taken:
                found[item.id] = (candidate, by_column)
                taken.add(candidate.id)
    # A term from a registry has tables and no columns. Shown, not preselected.
    for item in (i for i in old if i.kind == "term" and i.id not in found):
        for position in (0, 1):
            key = _table_keys(item)[position]
            same = [
                c for c in free
                if c.kind == "term" and c.id not in taken and key and _table_keys(c)[position] == key
            ]
            if len(same) == 1:
                found[item.id] = (same[0], False)
                taken.add(same[0].id)
                break
    return [Match(i, *found.get(i.id, (None, False))) for i in old]


# ---------------------------------------------------------------------------
# What a person decides
# ---------------------------------------------------------------------------


def _pick(view: Overview, ids: Iterable[UUID]) -> list[View]:
    ids = list(dict.fromkeys(ids))
    if not ids:
        raise ImportRefused("Nothing was chosen.")
    if any(i not in view.views for i in ids):
        raise ImportRefused("The list has changed. Load it again.")
    return [view.views[i] for i in ids]


async def fetch_texts(
    client: AutoOntologyClient, items: list[AutoOntologyItem], parents: dict[UUID, AutoOntologyItem]
) -> dict[UUID, dict]:
    """Get texts that are not kept, straight from Auto Ontology, to show them once."""
    by_term: dict[str, list[AutoOntologyItem]] = defaultdict(list)
    for item in items:
        by_term[item.source_id if item.kind == "term" else parents[item.parent_id].source_id].append(item)
    texts = {}
    for term_id, wanted in by_term.items():
        raw = {}
        if any(i.kind == "term" for i in wanted):
            raw["term", term_id] = await client.term(term_id)
        if any(i.kind == "column" for i in wanted):
            raw |= {("column", str(a["id"])): a for a in await client.column_attributes(term_id)}
        for item in wanted:
            found = raw.get((item.kind, item.source_id)) or {}
            read = Item(
                item.source_id, item.kind,
                str(found.get("name") or "").strip(), str(found.get("description") or "").strip(),
                clean_synonyms(found.get("synonyms"), str(found.get("name") or "").strip()),
            )
            if read.text_hash != item.text_hash:
                raise ImportRefused("Auto Ontology has changed since it was read. Read it again.")
            texts[item.id] = {
                "name": read.name, "definition": read.definition, "synonyms": read.synonyms,
                "review_hash": _review_hash(item),
            }
    return texts


async def confirm(
    session: AsyncSession,
    ontology_id: UUID,
    client: AutoOntologyClient,
    reviewed: dict[UUID, str],
) -> int:
    """A person saw these texts and says that they may come in.

    *reviewed* gives the hash that was shown with each text, so nobody confirms
    a text that they did not see.
    """
    rows = {i.id: i for i in await load_items(session, ontology_id)}
    if not reviewed or any(
        i not in rows or not rows[i].holds or rows[i].blocked for i in reviewed
    ):
        raise ImportRefused("The list has changed. Load it again.")
    items = [rows[i] for i in reviewed]
    texts = await fetch_texts(client, items, rows)
    await GraphService.lock(session, ontology_id)  # after the requests, which can take a while
    for item in items:
        await session.refresh(item)
    if any(_review_hash(i) != reviewed[i.id] or not i.present for i in items):
        raise ImportRefused("Auto Ontology has been read again since. Look at the texts again.")
    for item in items:
        shown = texts[item.id]
        item.confirmed_hash, item.confirmed_at = reviewed[item.id], _now()
        item.text_withheld = False
        item.name, item.definition = shown["name"], shown["definition"]
        item.synonyms = shown["synonyms"]
    await session.flush()
    return len(items)


async def add(session: AsyncSession, ontology: Ontology, ids: Iterable[UUID]) -> int:
    """Add terms and column attributes to the graph, each at an address of its own."""
    view = await overview(session, ontology.id)
    chosen = _pick(view, ids)
    if view.waiting:
        raise ImportRefused(
            f"{len(view.waiting)} terms from here are no longer in Auto Ontology. Say what replaced "
            "them first: otherwise the same column could get a second address."
        )
    chosen_ids = {v.item.id for v in chosen}
    for v in chosen:
        name = v.item.name or "A term"
        if v.state not in (NEW, REMOVED) or not v.item.present:
            raise ImportRefused(f"{name} cannot be added now. Load the list again.")
        if v.item.kind == "column":
            parent = view.views.get(v.item.parent_id)
            here = parent and parent.item.uri and parent.item.uri in view.index.nodes
            if not here and v.item.parent_id not in chosen_ids:
                raise ImportRefused(f"{name} comes in only with the term of its table.")

    for v in sorted(chosen, key=lambda v: v.item.kind != "term"):
        item = v.item
        parent = view.views[item.parent_id].item if item.kind == "column" else None
        if not item.uri:
            under = view.index.nodes[parent.uri].label + " " if parent else ""
            try:
                asked = address_from_label(under + item.name, ontology.namespace_uri)
            except ValueError as exc:
                raise ImportRefused(f"No address can be made from the name {item.name!r}.") from exc
            item.uri = view.index.free_address(asked, "concept")
            view.index.bind(item)
        node = GraphNode(
            uri=item.uri, label=item.name, node_type="concept",
            properties={"definition": item.definition}
            | ({"synonyms": item.synonyms} if item.synonyms else {}),
        )
        await restore_merged(session, ontology.id, node, view.index.nodes)
        if await GraphService.merge_node(session, ontology.id, view.index, node) != "created":
            raise ImportRefused(f"The address {item.uri} is in use.")
        if parent:
            await GraphService.merge_edge(
                session, ontology.id, view.index, item.uri, parent.uri, "RELATED_TO"
            )
        item.added_at, item.accepted_hash = _now(), item.text_hash
    await session.flush()
    logger.info("Added %d terms from Auto Ontology to %s", len(chosen), ontology.id)
    return len(chosen)


async def accept(session: AsyncSession, ontology_id: UUID, changes: dict[UUID, str]) -> int:
    """Take over the texts that changed in Auto Ontology.

    *changes* gives the hash of the new text that was shown.
    """
    view = await overview(session, ontology_id)
    for v in _pick(view, changes):
        item = v.item
        if v.state != CHANGED or item.text_hash != changes[item.id]:
            raise ImportRefused("The list has changed. Load it again.")
        await GraphService.set_certified_text(
            session, ontology_id, view.index, item.uri, item.name, item.definition,
            item.synonyms or [],
        )
        item.accepted_hash = item.text_hash
    await session.flush()
    return len(changes)


async def match(
    session: AsyncSession, ontology_id: UUID, pairs: dict[UUID, UUID], keep: Iterable[UUID] = ()
) -> int:
    """After a reset: move addresses to the items that replaced the old ones.

    *keep* names those that nothing replaces. They stay as they are, and can
    then be edited here.
    """
    view = await overview(session, ontology_id)
    keep = set(keep)
    asked = {m.old.id for m in view.matches}
    news = list(pairs.values())
    if not pairs and not keep:
        raise ImportRefused("Nothing was chosen.")
    if len(set(news)) != len(news) or keep & pairs.keys():
        raise ImportRefused("Each term can have one answer, and replace one other.")
    if not (keep | pairs.keys()) <= asked:
        raise ImportRefused("The list has changed. Load it again.")
    rows = {i: v.item for i, v in view.views.items()}
    for new_id in news:
        if new_id not in rows or rows[new_id].uri or not rows[new_id].present:
            raise ImportRefused("The list has changed. Load it again.")
    moved: dict[UUID, UUID] = {}
    for old_id, new_id in pairs.items():
        old, new = rows[old_id], rows[new_id]
        if old.kind != new.kind:
            raise ImportRefused("A term cannot be replaced by a column, or the other way round.")
        for name in (
            "source_id", "parent_id", "name", "definition", "synonyms", "text_hash", "text_withheld",
            "columns", "tables", "blocked", "holds", "pii_columns", "confirmed_hash", "confirmed_at",
        ):
            setattr(old, name, getattr(new, name))
        old.present, old.detached = True, False
        moved[new_id] = old_id
    for item in rows.values():
        if item.parent_id in moved:
            item.parent_id = moved[item.parent_id]
    for old_id in keep:
        rows[old_id].detached = True
    await session.flush()
    for new_id in moved:
        await session.delete(rows[new_id])
    await session.flush()
    return len(pairs) + len(keep)


# ---------------------------------------------------------------------------
# The column map
# ---------------------------------------------------------------------------

_MAP_FIELDS = (
    "database", "schema", "table", "column", "database_id", "schema_id", "table_id", "column_id"
)


@dataclass
class ColumnMap:
    rows: list[dict[str, str]]
    not_exported: int


def column_map(view: Overview) -> ColumnMap:
    """Which term each column means. Only for terms that were exported.

    A foreign key gets the address of the attribute it points to. A column with
    an attribute of its own keeps that one.
    """
    rows: dict[str, dict[str, str]] = {}
    not_exported = 0
    here = sorted(
        (
            v.item for v in view.views.values()
            if v.item.kind == "column" and v.item.uri in view.index.nodes and not v.item.detached
        ),
        key=lambda i: i.uri,
    )
    for own in (True, False):
        for item in here:
            if item.uri not in view.index.exported:
                not_exported += own
                continue
            columns = item.columns or []
            for column in columns[:1] if own else columns[1:]:
                rows.setdefault(
                    column["column_id"], {k: column[k] for k in _MAP_FIELDS} | {"term": item.uri}
                )
    return ColumnMap(sorted(rows.values(), key=lambda r: [r[k] for k in _MAP_FIELDS]), not_exported)


def as_csv(column_map: ColumnMap) -> str:
    out = io.StringIO()
    writer = csv.DictWriter(out, [*_MAP_FIELDS, "term"], lineterminator="\n")
    writer.writeheader()
    writer.writerows(column_map.rows)
    return out.getvalue()


# ---------------------------------------------------------------------------
# Addresses from SDC_Agents
# ---------------------------------------------------------------------------


@dataclass
class RegistryResult:
    addresses: int = 0
    deprecated: int = 0
    left_out: list[str] = field(default_factory=list)


async def import_registry(session: AsyncSession, ontology: Ontology, content: bytes) -> RegistryResult:
    """Take over the addresses that an SDC_Agents vocabulary gave out.

    Each waits for its term: the term gets this address when it is added, and
    nothing else does.
    """
    try:
        registry = json.loads(content)
        entries = registry["entries"]
        items = [(str(uri), dict(entry)) for uri, entry in entries.items()]
        namespace = str(registry["namespace"] or "")
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ImportRefused(
            "This is not the registry of an SDC_Agents vocabulary. It is the file "
            ".sdc-cache/vocabulary/registry.json."
        ) from exc
    if not items:
        raise ImportRefused("This registry holds no addresses.")
    own = as_namespace(ontology.namespace_uri)
    if namespace != own:
        raise ImportRefused(
            f"The registry uses the namespace {namespace}, and this ontology {own}. "
            "Addresses never change, so the two must be the same."
        )
    view = await overview(session, ontology.id)
    by_source = {v.item.source_id: v.item for v in view.views.values() if v.item.kind == "term"}
    result = RegistryResult()
    for uri, entry in items:
        source_id = str(entry.get("ao_id") or "")
        if not uri.startswith(own) or not is_valid_address(uri) or not source_id:
            result.left_out.append(f"{uri}: not a usable entry")
            continue
        item, node = by_source.get(source_id), view.index.nodes.get(uri)
        if (item and item.uri) or view.index.bound_at(uri):
            if not item or item.uri != uri:
                result.left_out.append(f"{uri}: the term or the address is already in use here")
            continue
        if (node and node.node_type != "concept") or (not node and view.index.at(uri)):
            typed = " with a type. If it is the same term, set it to no type yet and try again"
            result.left_out.append(
                f"{uri}: another term here has this address" + (typed if node else "")
            )
            continue
        if item is None:
            item = AutoOntologyItem(
                ontology_id=ontology.id, kind="term", source_id=source_id, present=False,
                name=str(entry.get("exported_label") or ""), confirmed_hash="", accepted_hash="",
                tables=_registry_tables(entry), columns=[], blocked=[], holds=[], detached=False,
            )
            session.add(item)
        item.uri, item.exported_before = uri, bool(entry.get("exported_at"))
        if node:  # Its vocabulary was imported as a file before.
            item.added_at, item.accepted_hash = _now(), text_hash(node.label, node.definition)
        elif not entry.get("included"):
            item.detached = not item.present
            if entry.get("exported_at") and uri not in view.index.exported:
                row = ExportedTerm(
                    ontology_id=ontology.id, uri=uri, rdf_type="skos:Concept",
                    label=str(entry.get("exported_label") or ""),
                )
                session.add(row)
                view.index.exported[uri] = row
                result.deprecated += 1
        view.index.bind(item)
        by_source[source_id] = item
        result.addresses += 1
    await session.flush()
    return result


def _registry_tables(entry: dict) -> list[dict]:
    """The tables of an entry, in the form items keep them.

    The registry lists ids, table names and schemas apart from each other, each
    in alphabetical order, so names belong together only when there is one.
    """
    ids, names, schemas = (
        [str(v) for v in entry.get(k) or []] for k in ("table_ids", "tables", "schemas")
    )
    empty = dict.fromkeys(_MAP_FIELDS, "")
    if len(names) == 1 and len(schemas) == 1:
        return [empty | {"table_id": ids[0] if ids else "", "table": names[0], "schema": schemas[0]}]
    return [empty | {"table_id": i} for i in ids]
