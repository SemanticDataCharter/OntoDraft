"""Reading NVIDIA Auto Ontology: its REST API, and the rules for what may come in.

Auto Ontology drafts what a company's data means from its databases, and the
company's people certify it. This module reads every term and column attribute
and says of each whether it may come in, and if not, why. It stores nothing and
gives out no addresses.

Sample values are read for one purpose: to find a text that quotes one. They
are not returned. A text that may quote one is returned here, but it is marked
as held, and the caller must not store it until a person has confirmed it.

Based on the Vocabulary toolset of SDC_Agents (Apache-2.0, Axius SDC, Inc.).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import yaml

from app.config import Settings
from app.utils.labels import clean_synonyms

PAGE = 100
MIN_SAMPLE_LENGTH = 3  # shorter values ("1", "NY") are in almost any definition
_ON_THIS_COMPUTER = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}
_YamlLoader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)

# Why something cannot come in as it is.
NOT_CERTIFIED = "not_certified"
NO_DEFINITION = "no_definition"
PLACEHOLDER = "placeholder"
PLACEHOLDER_UNKNOWN = "placeholder_unknown"
NO_COLUMN = "no_column"
# Why a person has to look first.
PII = "pii"
QUOTES_A_VALUE = "quotes_a_value"


class AutoOntologyError(RuntimeError):
    """Something a person can put right. The message is shown on the screen."""


@dataclass(frozen=True)
class Column:
    """A column of a database. The ids are Auto Ontology's."""

    database_id: str
    schema_id: str
    table_id: str
    column_id: str
    database: str = ""
    schema: str = ""
    table: str = ""
    column: str = ""

    @property
    def names(self) -> tuple[str, str, str, str]:
        return self.database, self.schema, self.table, self.column

    def __str__(self) -> str:
        return ".".join(name or "?" for name in self.names)


@dataclass
class Item:
    """A term, or a column attribute of one, as it was read."""

    source_id: str
    kind: str  # term | column
    name: str
    definition: str
    synonyms: list[str] = field(default_factory=list)
    # A column attribute: the column it was made from, then the foreign keys that
    # point to it. A term: the columns of its attributes.
    columns: list[Column] = field(default_factory=list)
    tables: list[Column] = field(default_factory=list)  # of a term, without a column
    blocked: list[str] = field(default_factory=list)
    holds: list[str] = field(default_factory=list)
    name_quotes: bool = False  # the name itself, not only the definition
    pii_columns: list[str] = field(default_factory=list)
    children: list[Item] = field(default_factory=list)

    @property
    def text_hash(self) -> str:
        return text_hash(self.name, self.definition)

    @property
    def certified(self) -> bool:
        return NOT_CERTIFIED not in self.blocked


@dataclass
class Reading:
    terms: list[Item]
    warnings: list[str] = field(default_factory=list)
    from_queries: int = 0  # attributes made from SQL queries, which do not come in

    def items(self) -> Iterable[Item]:
        for term in self.terms:
            yield term
            yield from term.children


# ---------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------


def text_hash(name: str, definition: str) -> str:
    """What a confirmation is tied to: another name or definition needs a new one."""
    return hashlib.sha256(json.dumps([name, definition], ensure_ascii=False).encode()).hexdigest()


def quotes_a_value(text: str, values: Iterable[Any]) -> bool:
    """Whether *text* holds one of the values as a whole word, in any capitals."""
    text = text.casefold()
    for value in values:
        value = str(value).strip().casefold()
        if len(value) < MIN_SAMPLE_LENGTH or value not in text:
            continue
        start = r"(?<!\w)" if value[0].isalnum() else ""
        end = r"(?!\w)" if value[-1].isalnum() else ""
        if re.search(start + re.escape(value) + end, text):
            return True
    return False


def _has_pii_tag(item: dict) -> bool:
    return any(
        isinstance(tag, dict) and str(tag.get("name", "")).strip().casefold() == "pii"
        for tag in item.get("tags") or []
    )


def _text(value: Any) -> str:
    return str(value or "").strip()


# ---------------------------------------------------------------------------
# The API
# ---------------------------------------------------------------------------


def origin(settings: Settings) -> str:
    """The deployment, without the token. Empty when none is set."""
    parts = urlsplit(settings.AUTO_ONTOLOGY_URL)
    return f"{parts.scheme}://{parts.netloc}".lower() if parts.netloc else ""


def configuration_problem(settings: Settings) -> str | None:
    """What is wrong with the settings, or None."""
    if not settings.AUTO_ONTOLOGY_URL or not settings.AUTO_ONTOLOGY_TOKEN.get_secret_value():
        return (
            "Set ONTODRAFT_AUTO_ONTOLOGY_URL and ONTODRAFT_AUTO_ONTOLOGY_TOKEN in the settings "
            "file, and start OntoDraft again."
        )
    if urlsplit(settings.AUTO_ONTOLOGY_URL).hostname in _ON_THIS_COMPUTER and _in_a_container():
        return (
            "OntoDraft runs in a container, where localhost is the container itself. In "
            "ONTODRAFT_AUTO_ONTOLOGY_URL, write host.docker.internal instead."
        )
    return None


def _in_a_container() -> bool:
    return Path("/.dockerenv").exists()


class AutoOntologyClient:
    """The few calls OntoDraft makes. All of them only read."""

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        if problem := configuration_problem(settings):
            raise AutoOntologyError(problem)
        # Redirects are not followed: they would take the token somewhere else.
        self._http = httpx.AsyncClient(
            base_url=settings.AUTO_ONTOLOGY_URL.rstrip("/"),
            headers={"x-api-key": settings.AUTO_ONTOLOGY_TOKEN.get_secret_value()},
            timeout=60,
            follow_redirects=False,
            transport=transport,
        )

    async def __aenter__(self) -> AutoOntologyClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self._http.aclose()

    async def _send(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            response = await self._http.request(method, path, **kwargs)
        except httpx.TimeoutException as exc:
            raise AutoOntologyError("Auto Ontology did not answer in time.") from exc
        except httpx.HTTPError as exc:
            raise AutoOntologyError(
                f"Auto Ontology could not be reached at {self._http.base_url.host}. "
                "Check that it is running and that the address in the settings file is right."
            ) from exc
        if response.is_redirect:
            raise AutoOntologyError(
                "Auto Ontology answered with a redirect. Put the address it leads to in the "
                "settings file."
            )
        return response

    @staticmethod
    def _check(response: httpx.Response, what: str) -> None:
        if response.status_code in (401, 403):
            raise AutoOntologyError(
                f"Auto Ontology refused the token for {what}. Its owner needs permission to read "
                "the catalog. Tokens are made in Auto Ontology under the user menu, API Tokens."
            )
        if response.status_code == 404:
            raise AutoOntologyError(f"Auto Ontology no longer has {what}. Read it again.")
        if response.is_error:
            raise AutoOntologyError(
                f"Auto Ontology answered {what} with an error ({response.status_code})."
            )

    async def _get(self, path: str, what: str, **params: Any) -> dict:
        response = await self._send("GET", path, params=params or None)
        self._check(response, what)
        try:
            body = response.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise AutoOntologyError(
                f"The answer for {what} is not from Auto Ontology's API. Check the address in the "
                "settings file."
            )
        return body

    async def _pages(self, path: str, key: str, what: str, **params: Any) -> list[dict]:
        """Every entry of a list. A list that changes on the way is an error.

        An entry that is missed would look as if it had been deleted.
        """
        found: dict[str, dict] = {}
        received = 0
        while True:
            page = await self._get(path, what, skip=received, limit=PAGE, **params)
            batch, total = page.get(key), page.get("total")
            if not isinstance(batch, list) or not isinstance(total, int):
                raise AutoOntologyError(
                    f"The answer for {what} has another form than expected. This version of Auto "
                    "Ontology may not be supported yet."
                )
            found.update({str(entry["id"]): entry for entry in batch})
            received += len(batch)
            if received >= total or not batch:
                break
        if len(found) != total:
            raise AutoOntologyError(f"{what.capitalize()} changed during the reading. Read it again.")
        return list(found.values())

    async def terms(self) -> list[dict]:
        return await self._pages("/api/terms", "terms", "the list of terms", sort_by="name")

    async def term(self, term_id: str) -> dict:
        body = await self._get(f"/api/terms/{term_id}", "a term")
        return body.get("data") or {}

    async def column_attributes(self, term_id: str) -> list[dict]:
        return await self._pages(
            f"/api/terms/{term_id}/column-attributes", "data", "the columns of a term"
        )

    async def sql_attributes(self, term_id: str) -> list[dict]:
        return await self._pages(
            f"/api/terms/{term_id}/sql-attributes", "data", "the queries of a term"
        )

    async def schema_names(self) -> tuple[dict[str, str], dict[str, str]]:
        """The names of the databases and of the schemas, by id."""
        databases = (await self._get("/api/datasources/dbs", "the databases")).get("data") or []
        schemas: dict[str, str] = {}
        for database in databases:
            body = await self._get(f"/api/schemas/{database['id']}", "the schemas of a database")
            schemas.update({str(s["id"]): _text(s["schema_name"]) for s in body.get("schemas") or []})
        return {str(d["id"]): _text(d["name"]) for d in databases}, schemas

    async def export(self) -> dict | None:
        """The whole model, or None when the token may not read it.

        Only this says which terms are placeholders, and gives sample values of
        columns that have no attribute, such as foreign keys.
        """
        response = await self._send(
            "POST", "/api/model/export", json={"databases": [], "format": "auto_ontology"}
        )
        if response.status_code in (401, 403):
            return None
        self._check(response, "the model")
        try:
            model = yaml.load(response.text, Loader=_YamlLoader)  # a safe loader
        except yaml.YAMLError as exc:
            raise AutoOntologyError("Auto Ontology's export could not be read.") from exc
        return model if isinstance(model, dict) else {}


# ---------------------------------------------------------------------------
# Reading everything
# ---------------------------------------------------------------------------

Progress = Callable[[int, int], Awaitable[None]]


async def read_everything(client: AutoOntologyClient, progress: Progress | None = None) -> Reading:
    """Read all terms with their column attributes, and apply the rules."""
    databases, schemas = await client.schema_names()
    model = await client.export()
    reading = Reading(terms=[])
    statuses: dict[str, str] | None = None
    samples: dict[str, list] = {}  # by table id
    if model is None:
        reading.warnings.append(
            "The token may not export the model, so placeholders cannot be told apart and no new "
            "term can come in. Give its owner the permission to export the model."
        )
    else:
        layer = model.get("semantic_layer") or {}
        statuses = {str(t["id"]): _text(t.get("generation_status")) for t in layer.get("terms") or []}
        for table in _tables(model):
            samples[str(table["id"])] = [
                value for column in table.get("columns") or [] for value in column.get("sample_values") or []
            ]

    summaries = await client.terms()
    for done, summary in enumerate(summaries):
        if progress:
            await progress(done, len(summaries))
        term_id = str(summary["id"])
        detail = await client.term(term_id)
        attributes = await client.column_attributes(term_id)
        queries = await client.sql_attributes(term_id)
        reading.from_queries += len(queries)
        status = None if statuses is None else statuses.get(term_id, "")
        reading.terms.append(
            _read_term(term_id, detail, attributes, queries, status, samples, databases, schemas)
        )
    if progress:
        await progress(len(summaries), len(summaries))
    if tagged := sum(len(term.pii_columns) for term in reading.terms):
        columns = "1 column is" if tagged == 1 else f"{tagged} columns are"
        reading.warnings.append(
            f"{columns} tagged as personal data. Auto Ontology does not give the values of such "
            "a column, so OntoDraft cannot see when the text of another column quotes one. Read "
            "the texts before you add them."
        )
    return reading


def _tables(model: dict) -> Iterable[dict]:
    for database in (model.get("data_layer") or {}).get("databases") or []:
        for schema in database.get("schemas") or []:
            yield from schema.get("tables") or []


def _read_term(
    term_id: str,
    detail: dict,
    attributes: list[dict],
    queries: list[dict],
    status: str | None,
    samples: dict[str, list],
    databases: dict[str, str],
    schemas: dict[str, str],
) -> Item:
    def place(raw: dict, table_id: str, table: str, column_id: str = "", column: str = "") -> Column:
        database_id, schema_id = _text(raw.get("db_id")), _text(raw.get("schema_id"))
        return Column(
            database_id, schema_id, table_id, column_id,
            databases.get(database_id, ""), schemas.get(schema_id, ""), table, column,
        )

    tables = [place(t, _text(t.get("id")), _text(t.get("name"))) for t in detail.get("tables") or []]
    # What a text of this term must not quote: values of any column of its tables.
    values = [value for table in tables for value in samples.get(table.table_id, [])]
    values += [value for a in attributes for value in a.get("sample_values") or []]

    def item(raw: dict, kind: str, certified: bool, **fields: Any) -> Item:
        name, definition = _text(raw.get("name")), _text(raw.get("description"))
        new = Item(
            source_id=str(raw["id"]), kind=kind, name=name, definition=definition,
            synonyms=clean_synonyms(raw.get("synonyms"), name), **fields,
        )
        if not certified or not name:
            new.blocked.append(NOT_CERTIFIED)
        if not definition:
            new.blocked.append(NO_DEFINITION)
        if quotes_a_value("\n".join([name, definition, *new.synonyms]), values):
            new.holds.append(QUOTES_A_VALUE)
            new.name_quotes = quotes_a_value(name, values)
        return new

    children: list[Item] = []
    pii_columns: list[str] = []
    for raw in attributes:
        found = [raw.get("primary_column"), *(raw.get("referenced_columns") or [])]
        columns = [
            place(c, _text(c.get("table_id")), _text(c.get("table_name")), _text(c.get("id")), _text(c.get("column_name")))
            for c in found if isinstance(c, dict)
        ]
        child = item(raw, "column", bool(raw.get("certified")), columns=columns)
        if not raw.get("primary_column"):
            child.blocked.append(NO_COLUMN)
        if _has_pii_tag(raw):
            child.holds.append(PII)
            child.pii_columns = [str(columns[0]) if columns else child.name]
            pii_columns += child.pii_columns
        children.append(child)

    term = item(
        {**detail, "id": term_id}, "term",
        bool(detail.get("name_certified")) and bool(detail.get("description_certified")),
        tables=tables, columns=[c.columns[0] for c in children if c.columns], children=children,
    )
    if status is None:
        term.blocked.append(PLACEHOLDER_UNKNOWN)
    elif status != "generated":
        term.blocked.append(PLACEHOLDER)
    # Auto Ontology does not give the values of a tagged column, so nobody has
    # checked whether the definition of the term quotes one.
    if pii_columns or _has_pii_tag(detail) or any(_has_pii_tag(q) for q in queries):
        term.holds.append(PII)
        term.pii_columns = pii_columns
    return term
