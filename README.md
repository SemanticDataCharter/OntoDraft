# OntoDraft

**Draft an ontology from your documents, then finish it in a graph editor.**

[![PyPI](https://img.shields.io/pypi/v/ontodraft.svg)](https://pypi.org/project/ontodraft/)
[![CI](https://github.com/SemanticDataCharter/OntoDraft/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/SemanticDataCharter/OntoDraft/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![SDC4](https://img.shields.io/badge/SDC-Generation_4-green.svg)](https://github.com/SemanticDataCharter/SDCRM)

OntoDraft is an open-source ontology generator and editor. Give it PDF, Word, text or Markdown files, and a large language model you choose proposes classes, properties and relationships. You correct the draft on a graph canvas and export standard OWL as Turtle, RDF/XML or JSON-LD.

The draft is a starting point. A person who knows the subject should review every term before anyone relies on it.

![The editor with an ontology shown as a graph](docs/screenshots/editor-graph.png)

*The screenshots show a draft that a language model made from a clinical guideline: all of it here, and a small part below. Nobody has reviewed it.*

> **Fork of OntoSphere.** OntoDraft continues [OntoSphere](https://github.com/boricles/ontosphere), created by [Boris Villazón-Terrazas, PhD](https://www.linkedin.com/in/boris-villazon-terrazas-phd/) ([@boricles](https://github.com/boricles)), with Boris's agreement. Thank you, Boris. See [NOTICE](NOTICE) and the [CHANGELOG](CHANGELOG.md) for what changed.

> **Run it on your own machine.** OntoDraft has no sign-in, so Docker Compose makes it reachable from your machine only. The text of your documents goes to the language model provider you configure.

---

## Features

### Document-to-Ontology Pipeline

Upload PDF, Word, text or Markdown files and let LLMs (Azure OpenAI, OpenAI, Anthropic, or Google) extract entities, properties, and relationships. The database records which document each extracted term came from. Processing runs asynchronously via Celery workers with real-time progress updates over WebSocket.

Each 12,000 characters, about four pages, takes two requests to the model, and each run takes one more. A free plan may allow only a few requests a day. If a document fails, the editor says why and you can try it again.

### Visual Graph Editing

Toggle edit mode to modify your ontology directly on the graph canvas. Right-click nodes to edit, delete, or start a new relationship. Right-click empty space to add a new class. Drag between nodes to connect them. The graph is an outline, with each class's properties and subclasses below it. Select a term to see its other links.

<p align="center">
  <img src="docs/screenshots/add-relationship-context.png" alt="Right-click context menu" width="48%">
  <img src="docs/screenshots/add-class-dialog.png" alt="Add Class dialog" width="48%">
</p>

<p align="center">
  <img src="docs/screenshots/add-relationship-dialog.png" alt="Add Relationship dialog" width="48%">
  <img src="docs/screenshots/ontology-detail.png" alt="Ontology editor detail view" width="48%">
</p>

### Import Existing Ontologies

Already have an ontology? Import it directly. The Create Ontology wizard offers an "Import existing ontology" mode that accepts Turtle (.ttl), OWL/RDF-XML (.owl, .rdf), and JSON-LD (.jsonld) files. OntoDraft reads the classes, the properties, the concepts of a SKOS vocabulary and the relationships between them, with no LLM processing. A SKOS concept becomes an **untyped term**, because a vocabulary does not say whether a concept is a class or a property. It then lists what it left out, such as restrictions, individuals or labels in other languages, so you know what will not be in your exports. A file with no classes, properties or concepts is refused with the reason.

### Bring In Terms from Auto Ontology

[Auto Ontology](https://github.com/NVIDIA/auto-ontology) from NVIDIA proposes terms for the tables and columns of your databases, and your people certify them there. OntoDraft reads the certified ones, shows you what is new or changed, and adds what you choose. Texts that quote a value from your database, and terms tagged as personal data, wait until a person has looked at them. Each term keeps its address when it is renamed, and after a source is reset once you confirm the matches. A private file says which term each column means. If a term from your documents means the same as a certified one, you can merge the two after a preview, and take them apart again. See [Bring in terms from Auto Ontology](docs/auto-ontology.md).

### One Term, One Address

Adding documents or importing a file completes the terms you already have. It never adds a second term at the same address, and it never replaces text that is there. Two addresses that differ only in capitals count as the same one, so a property "owner" beside a class "Owner" gets the address `ownerProperty`.

**An address is permanent once you export it.** Somebody may have linked to it. If you delete an exported term, later exports list it with `owl:deprecated true`, and OntoDraft does not give its address to another term. Undo, or adding a term of the same name and kind, brings it back. This covers the terms in your own namespace, not terms you imported from somebody else's.

### Ontology Browser

Browse and manage your ontologies from the dashboard. Each ontology tracks its processing status, document count, and version history.

![Ontology list](docs/screenshots/ontology-list.png)

### Search and Inspect

Search for terms by name or synonym, and see a term's synonyms, description, definition and relationships in the side panel. Labels are full names, and abbreviations are kept as synonyms.

![Search node](docs/screenshots/search-node.png)

### Dark Mode

The app follows your system's light or dark setting. The button at the bottom of the sidebar changes it.

![The editor in dark mode](docs/screenshots/editor-dark.png)

### Multi-Format Export

Export to JSON, Turtle (TTL), JSON-LD, and RDF/XML for use in downstream tools and triple stores.

![Export formats](docs/screenshots/graph-export-formats.png)

### Versioning

Each drafting run saves a version, and you can save one at any time with **Save Version**. Compare versions and roll back when needed.

![Version history](docs/screenshots/version-history.png)

### SHACL Validation

Validate generated ontologies against SHACL shape constraints. Violations are surfaced directly in the editor.

---

## Choose your namespace first

Every term in your ontology gets an address (an IRI) that starts with the namespace you enter when you create it. Use a domain you control, such as `https://data.your-domain.org/pumps#`. `example.org` is fine for a trial, but not for an ontology you will share: nobody can publish there, and other people's drafts use the same addresses.

## Use your ontology in SDCStudio

The Turtle file works in any tool that reads OWL. One use is [SDCStudio](https://sdcstudio.axius-sdc.com), which builds data models that link to the terms in your ontology. See [Upload your ontology to SDCStudio](docs/upload-to-sdcstudio.md).

## Quick Start

You need [Docker](https://docs.docker.com/get-docker/) with Compose 2, running, and Python 3.11 or later.

```bash
pip install ontodraft
ontodraft up
```

Open http://localhost:8642. The first start downloads the container images.

To draft from documents, add the key of your language model provider to the settings file and run `ontodraft up` again. `ontodraft settings` prints where the file is. Without a key you can still import, edit and export ontologies.

`ontodraft down` stops it and keeps your ontologies. `ontodraft --help` lists the other commands.

On a Mac with Apple silicon, Docker runs the database under emulation, because Apache AGE publishes this version for Intel and AMD processors only.

### From a clone

Use this to change the code. It reloads as you edit. It keeps its own data, apart from the `ontodraft` command's.

```bash
# Clone the repository
git clone https://github.com/SemanticDataCharter/OntoDraft.git
cd OntoDraft

# Create your environment file
cp .env.example .env

# Edit .env and set your LLM API key:
#   ONTODRAFT_LLM_API_KEY=your-actual-key
#   ONTODRAFT_LLM_API_BASE=https://YOUR-RESOURCE.openai.azure.com

# Start all services
docker compose up --build -d

# Open the application
#   Frontend:  http://localhost:5173
#   API docs:  http://localhost:8000/docs
```

Database tables are created automatically on first startup.

```bash
docker compose down        # stop, keep data
docker compose down -v     # stop, wipe data
```

---

## Tech Stack

| Layer      | Technology                                                |
|------------|-----------------------------------------------------------|
| Frontend   | React 18, TypeScript, Vite, Cytoscape.js, Tailwind CSS   |
| Backend    | Python 3.11, FastAPI, SQLAlchemy 2.0 (async), Pydantic v2|
| Database   | PostgreSQL 16 + Apache AGE (graph queries)                |
| Queue      | Redis + Celery                                            |
| LLM        | Azure OpenAI / OpenAI / Anthropic / Google (pluggable)    |
| Export     | RDFLib (Turtle, JSON-LD, RDF/XML)                         |
| Validation | pyshacl (SHACL shapes)                                    |

## Architecture

```
                   +---------------------+
                   |     Frontend         |
                   |  React + Vite        |
                   |  Port 5173           |
                   +----------+----------+
                              |
                              | REST / WebSocket
                              v
                   +----------+----------+
                   |     Backend          |
                   |  FastAPI + Uvicorn   |
                   |  Port 8000           |
                   +---+------------+----+
                       |            |
              +--------+--+    +----+--------+
              | PostgreSQL |    |    Redis    |
              | + Apache   |    | (broker +   |
              |   AGE      |    |  pub/sub)   |
              | Port 5432  |    | Port 6379   |
              +------------+    +------+------+
                                       |
                                +------+------+
                                |   Celery    |
                                |   Worker    |
                                +-------------+
```

---

## Configuration

All configuration is via environment variables. With the `ontodraft` command they are in the file that `ontodraft settings` names, and only the `ONTODRAFT_` ones apply. In a clone, copy `.env.example` to `.env`.

| Variable                       | Default       | Description                            |
|--------------------------------|---------------|----------------------------------------|
| `ONTODRAFT_LLM_PROVIDER`     | `azure`       | `openai`, `azure`, `anthropic` or `google` |
| `ONTODRAFT_LLM_API_BASE`     | --            | Base URL for the LLM API. For Google: `https://generativelanguage.googleapis.com/v1beta/openai`. For Anthropic: `https://api.anthropic.com/v1` |
| `ONTODRAFT_LLM_API_KEY`      | --            | API key for the LLM provider           |
| `ONTODRAFT_LLM_MODEL`        | `gpt-4o`      | Model / deployment name                |
| `ONTODRAFT_AUTO_ONTOLOGY_URL`, `ONTODRAFT_AUTO_ONTOLOGY_TOKEN` | -- | Address and API token of [Auto Ontology](docs/auto-ontology.md), if you use it |
| `ONTODRAFT_CHUNK_SIZE`       | `12000`       | Characters of a document sent in one request |
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | `ontodraft` | Database that Docker Compose creates and uses |
| `DATABASE_URL`                 | local database | Async SQLAlchemy connection string, only without Docker |
| `REDIS_URL`                    | `redis://redis:6379/0` | Redis for Celery and pub/sub  |
| `CORS_ORIGINS`                 | `localhost:*` | Allowed CORS origins                   |

See `.env.example` for the full list.

## API Documentation

Interactive API docs are available when the backend is running:

- **Swagger UI**: [http://localhost:8000/docs](http://localhost:8000/docs)
- **ReDoc**: [http://localhost:8000/redoc](http://localhost:8000/redoc)

---

## Development Setup (Without Docker)

### Backend

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Requires a local PostgreSQL with Apache AGE extension and Redis. Set `DATABASE_URL` in `backend/.env` if your database is not `ontodraft:ontodraft@localhost:5432/ontodraft`.

### Frontend

```bash
cd frontend
npm install
npm run dev
```

### Tests

```bash
cd backend && pytest -v
```

The graph tests need Apache AGE and are skipped without it. To run them, start `docker compose up -d postgres` and set `ONTODRAFT_TEST_DATABASE_URL` to its address, for example `postgresql+asyncpg://ontodraft:changeme@localhost:5432/ontodraft`. They add test data to that database.

---

## Roadmap

- [x] Document upload and text extraction (PDF, Word, text, Markdown)
- [x] LLM-based entity/property extraction, with the source document recorded
- [x] Automatic ontology assembly
- [x] Apache AGE graph storage
- [x] Interactive graph visualization (Cytoscape.js)
- [x] Multi-format export (JSON, Turtle, JSON-LD, RDF/XML)
- [x] SHACL validation
- [x] Ontology versioning
- [x] Real-time progress via WebSocket
- [x] Docker Compose orchestration
- [x] `pip install ontodraft`, with a ready-made container image
- [x] Robust WebSocket reconnect with dormant mode
- [x] Visual graph editing (drag-to-connect, context menus)
- [x] Auto-generate class URIs from labels
- [x] Relationship type picker in drag-to-connect flow
- [x] Undo/redo for graph editing operations
- [x] Import existing ontology files (.ttl, .owl, .rdf, .jsonld)
- [x] Semantic diff between ontology versions (git-style diff)
- [x] Compatibility checks for breaking changes (schema-registry style)
- [x] Permanent addresses for exported terms
- [x] SKOS vocabularies and definitions
- [x] Certified terms from Auto Ontology, with a column map
- [x] Match and merge terms from documents and databases
- [ ] SHACL violation visualization in graph editor
- [ ] Dry-run replay of agent tasks against ontology changes
- [ ] MCP server
- [ ] Provenance in the side panel and the export
- [ ] SPARQL query endpoint
- [ ] Collaborative editing
- [ ] Authentication and authorization (OAuth 2.0 / OIDC)

## Contributing

Bug reports, ideas and pull requests are welcome: [open an issue](https://github.com/SemanticDataCharter/OntoDraft/issues/new/choose) or see [CONTRIBUTING](CONTRIBUTING.md). Report a security problem [privately](SECURITY.md).

## License

[Apache License 2.0](LICENSE), as for OntoSphere. Keep the [NOTICE](NOTICE) file with any copy you distribute.
