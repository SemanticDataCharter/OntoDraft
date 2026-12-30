"""Auto Ontology 1.5.0, played back from its saved responses."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import httpx
import yaml

from app.config import Settings

SAVED = Path(__file__).parent / "fixtures" / "auto_ontology_1_5_0"
TOKEN = "test-token"
SETTINGS = Settings(
    _env_file=None, AUTO_ONTOLOGY_URL="http://auto-ontology.test:3000", AUTO_ONTOLOGY_TOKEN=TOKEN
)


class SavedServer(httpx.AsyncBaseTransport):
    """Answers as Auto Ontology did. Tests change ``terms``, ``details`` and ``columns``."""

    def __init__(self, state: str = "certified"):
        self.may_export = True
        self.requests: list[httpx.Request] = []
        self.load(state)

    def load(self, state: str) -> None:
        folder = SAVED / state
        read = lambda name: json.loads((folder / name).read_text())  # noqa: E731
        self.databases, self.schemas = read("dbs.json"), read("schemas.json")
        self.terms = read("terms.json")["terms"]
        ids = [t["id"] for t in self.terms]
        self.details = {i: read(f"term-{i}.json")["data"] for i in ids}
        self.columns = {i: read(f"term-{i}-column-attributes.json")["data"] for i in ids}
        self.queries: dict[str, list] = {i: [] for i in ids}
        self.model = yaml.safe_load((folder / "export.yaml").read_text())

    # What a person does in Auto Ontology

    def term(self, name: str, schema: str | None = None) -> dict:
        """The details of a term. Changing them changes the answer."""
        schemas = {s["id"]: s["schema_name"] for s in self.schemas["schemas"]}
        return next(
            d for d in self.details.values()
            if d["name"] == name and schema in (None, schemas[d["tables"][0]["schema_id"]])
        )

    def column(self, term: str, name: str) -> dict:
        return next(c for c in self.columns[self.term(term)["id"]] if c["name"] == name)

    def certify_everything(self) -> None:
        for detail in self.details.values():
            detail.update(name_certified=True, description_certified=True)
            detail["description"] = detail["description"] or "A definition."
        for column in (c for columns in self.columns.values() for c in columns):
            column.update(certified=True, description=column["description"] or "A definition.")

    def remove_pii_tags(self) -> None:
        for column in (c for columns in self.columns.values() for c in columns):
            column["tags"] = []

    def copy_column(self, term: str, name: str, /, **changes) -> dict:
        new = copy.deepcopy(self.column(term, name)) | changes
        self.columns[self.term(term)["id"]].append(new)
        return new

    # The API

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.headers.get("x-api-key") != TOKEN:
            return httpx.Response(401, json={"detail": "Unauthorized"})
        parts = request.url.path.strip("/").split("/")
        skip, limit = (int(request.url.params.get(k, d)) for k, d in (("skip", 0), ("limit", 1000)))

        def page(items: list, key: str = "data") -> httpx.Response:
            return httpx.Response(200, json={key: items[skip : skip + limit], "total": len(items)})

        match parts[1:]:
            case ["terms"]:
                return page(self.terms, "terms")
            case ["terms", term_id] if term_id in self.details:
                return httpx.Response(200, json={"data": self.details[term_id]})
            case ["terms", term_id, "column-attributes"]:
                return page(self.columns[term_id])
            case ["terms", term_id, "sql-attributes"]:
                return page(self.queries[term_id])
            case ["datasources", "dbs"]:
                return httpx.Response(200, json=self.databases)
            case ["schemas", _]:
                return httpx.Response(200, json=self.schemas)
            case ["model", "export"]:
                if not self.may_export:
                    return httpx.Response(403, json={"detail": "Forbidden"})
                return httpx.Response(200, text=yaml.safe_dump(self.model))
        return httpx.Response(404, json={"detail": "Not Found"})
