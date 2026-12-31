# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [4.4.0] - 2026-12-30

### Added

- Match your own terms with certified terms from Auto Ontology. OntoDraft finds pairs with the same name, and your language model can suggest pairs with the same meaning when you ask it to. For each pair you say whether they mean the same, are different, or are different but related. See [the guide](docs/auto-ontology.md#match-your-own-terms).
- Two terms that mean the same can be merged, after a preview. The certified text stays, and so does the address you exported. The other address leads to the merged term, and exports list it as deprecated with `dcterms:isReplacedBy` if it was exported before.
- A merge can be taken apart, also after an export.
- A coverage list: which terms are in your documents and your databases, only in the databases, or only here, with the documents each was found in.
- You can set the type of a term: class, property, or no type yet.
- An import reads `dcterms:isReplacedBy` on deprecated terms.

### Changed

- A document never adds to a certified term unless you merged one of your own terms with it. This also holds once the certified term has a type.

## [4.3.0] - 2026-12-30

### Added

- Terms from [Auto Ontology](https://github.com/NVIDIA/auto-ontology), NVIDIA's open-source tool that proposes terms for database tables and columns. OntoDraft reads the terms and columns that people certified there, and adds the ones you choose as untyped terms. See [the guide](docs/auto-ontology.md).
- A text that quotes a value from the database, and a term or column tagged as personal data, wait until a person confirms them.
- When a certified text changes in Auto Ontology, OntoDraft shows the old and new text and applies the change when you accept it. The address stays.
- After a source is reset in Auto Ontology, a list of suggested matches lets each term keep its address.
- A column map: a private CSV file with the address that each database column means.
- Addresses from the vocabulary registry of SDC_Agents can be imported.
- Settings `ONTODRAFT_AUTO_ONTOLOGY_URL` and `ONTODRAFT_AUTO_ONTOLOGY_TOKEN`. An upgrade does not add them to an existing settings file.

### Changed

- The name and definition of a term from Auto Ontology are read-only in OntoDraft.
- When a change to a term is refused, the editor says why.

## [4.2.0] - 2026-12-30

### Added

- Permanent addresses. A term in your namespace that you delete after an export is listed as deprecated (`owl:deprecated`) in later exports, and its address is never given to another term. This also holds when you restore an earlier version, and when you move an export to another installation. Undo, or a term of the same name and kind, brings it back.
- Definitions (`skos:definition`), beside the description. You can edit them, and imports and exports hold them.
- SKOS vocabularies can be imported. A concept becomes an untyped term with its names and definition, and is exported as a `skos:Concept`. `skos:broader`, `skos:narrower` and `skos:related` are kept.
- An import reads deprecated terms, keeps them out of the graph and exports them as deprecated.
- The database is brought up to date when OntoDraft starts. If that fails, OntoDraft stops with the reason and changes nothing.

### Changed

- One place gives out addresses. Leave the address empty when you add a class, and it is made from the label: "Water pump" becomes `WaterPump`. Two addresses that differ only in capitals count as the same one.
- A drafted property with the name of a class, such as "owner" beside "Owner", gets an address of its own (`ownerProperty`) and is no longer left out when the two addresses are equal.
- Every term in an ontology from an earlier version counts as exported, because earlier versions did not record exports.

### Fixed

- Editing or deleting a property said that it worked and changed nothing. Both now work, and an address that does not exist is an error.
- Undoing a delete also brings back the relationships of the term.
- Clearing the description of a term works.
- A named relationship is no longer exported at the address of a class with the same name.

## [4.1.0] - 2026-12-30

### Added

- `pip install ontodraft` and `ontodraft up` start OntoDraft with Docker, without a clone or a build. The command downloads a container image of the same version, keeps your settings in one file, and is reachable from your machine only.
- A container image for Intel, AMD and Arm: `ghcr.io/semanticdatacharter/ontodraft`. It serves the web page and the API at one address.
- A security policy, a contribution guide, a code of conduct, and forms for issues and pull requests.
- A release workflow: a signed tag publishes the image, the PyPI package and the GitHub release.
- CI also tests Python 3.12 and 3.13, checks the backend with ruff, and tries the `ontodraft` command.

### Changed

- PDF text is read with `pypdf`. Its predecessor, PyPDF2, is no longer maintained and has a known vulnerability (PYSEC-2026-1835).

### Removed

- The backend no longer installs `python-magic` and `apache-age-python`, which it did not use, or the system libraries they need.

## [4.0.0] - 2026-12-29

The first version of OntoDraft, a fork of [OntoSphere](https://github.com/boricles/ontosphere) 0.4.0 by Boris Villazón-Terrazas. Entries for 0.4.0 and earlier are OntoSphere's. The version starts at 4.0.0 because every tool in the Semantic Data Charter family carries the number of the reference model it belongs to, now SDC4.

### Changed

- Renamed from OntoSphere to OntoDraft: packages, user interface, database, queue and default graph. Environment variables start with `ONTODRAFT_` in place of `ONTOSPHERE_`. An OntoSphere database is not picked up; export its ontologies and import them.
- You now choose the namespace. The wizard no longer fills one in, and the API requires a full `http://` or `https://` address. `#` is added when it ends in neither `#` nor `/`. The wizard warns about `example.org`, `.com` and `.net`.
- The graph is an outline: each class with its properties and subclasses indented below it, in columns that fit the window. Boxes fit their labels. A term with several parents stands below one of them, and its other links are drawn as lines. In a large graph these lines are faint until you select a term. An edit keeps your place, and a search moves to what it finds.
- Docker Compose publishes its ports on this machine only (`127.0.0.1`), because OntoDraft has no sign-in.

### Added

- Guide: [Upload your ontology to SDCStudio](docs/upload-to-sdcstudio.md).
- An import says what it left out, by kind and count, on the screen and in the API (`left_out`). A file that gives no classes and no properties is an error, and nothing is saved.
- An import reads properties without a domain or a range, `owl:unionOf` domains and ranges, and datatype ranges. Annotation and datatype properties keep their type on export.
- Synonyms. A drafted term has its full name as its label, and abbreviations and other names as synonyms: "Systolic Blood Pressure (SBP)" becomes "Systolic Blood Pressure" with the synonym "SBP". You can edit the synonyms of a class, search finds them, and exports and imports hold them as `skos:altLabel`. An import does not change the labels in your file.
- Dark mode, with a button at the bottom of the sidebar. It follows your system until you use the button, and then remembers your choice in that browser.
- Google Gemini as a language model provider, and base addresses that already hold a path, such as `https://api.openai.com/v1`.
- `ONTODRAFT_CHUNK_SIZE`, with larger pieces by default (12,000 characters instead of 4,000), so a document takes about a third of the requests.
- Tests against a real Apache AGE database, and a CI workflow that also runs the Quick Start.

### Fixed

- One term per address. Adding documents, or importing again, completes a term that is there and never adds a second one or replaces its text. The editor refuses an address or a relationship that already exists.
- Unnamed relationships were exported as one property that related all of their first terms to all of their second terms. Each pair is now an `rdfs:seeAlso`, and an import reads it back.
- Validation reported errors for a property used between several pairs of classes.
- The README said the side panel shows provenance. It does not yet.
- The Anthropic provider failed with current Claude models, which refuse two of the fields that were sent.
- A document that failed, for example at a rate limit, left an empty ontology marked Ready. The run now waits for short rate limits. When it cannot go on, the editor shows the provider's reason and a **Try again** button.
- A run that failed could leave the ontology on Processing for good.
- Restoring a version emptied the ontology. Versions now hold everything in the graph, and restoring puts it back.
- A change is saved before the API answers. With current FastAPI versions it was saved after, so the editor could reload the old graph.
- A description containing `$$`, or a name such as `$uri`, could not be saved, and the term was dropped.
- A subclass link was lost when the language model listed the child before its parent, and a property was lost when it used a class from an earlier run.
- The Quick Start: the backend stopped on the `CORS_ORIGINS` value in `.env.example`, and its database password was not the one Docker Compose set.
- `npm run build` works, and the frontend packages have no known vulnerabilities (Vite 8, React Router 7). The Docker image installs the locked versions.
- OWL export: a property used between several pairs of classes (for example several unnamed RELATED_TO edges, which all become `relatedTo`) now gets one `rdfs:domain` / `rdfs:range` with `owl:unionOf`. Several `rdfs:domain` triples mean the intersection of the classes in OWL.
- OWL export: HAS_PROPERTY from a class to a property is now written as the property's `rdfs:domain`, not as `owl:hasKey`, which means something else and takes an RDF list. HAS_PROPERTY between two classes becomes an object property.
- OWL export: properties with a datatype range (`range_datatype`, for example `xsd:float`) are now `owl:DatatypeProperty` with that `rdfs:range`. Before, they were exported as object properties and the datatype was dropped, because the graph read did not carry extra node properties.
- The orphan-class check counts a class that is a member of a domain or range union as related.
- The eight database tests run. They failed at setup on SQLite, which has no `public` schema and no `gen_random_uuid()`.

## [0.4.0] - 2026-05-25

### Added

- Semantic diff between ontology versions — compare any two versions to see added, removed, and modified classes and relationships with colored visual indicators.
- Compatibility checks — automatic detection of breaking changes when comparing versions: orphaned edges, broken class hierarchies, relationship type changes, high-impact removals, and domain/range violations; displayed as error/warning banners in the diff view.
- Version comparison UI — checkbox selection in Version History to pick two versions and compare them.

### Fixed

- Relationship type validation was too restrictive — now accepts any valid relationship type including DISJOINT_WITH and custom types; fixed RELATED_TO/RELATES_TO naming mismatch across backend services.
- Frontend stuck on "Processing complete" overlay after ontology generation — added HTTP polling fallback to detect completion when WebSocket is unavailable.
- Drag-to-connect not working on newly added nodes until edit mode toggled — edgehandles now re-initializes automatically when graph data changes.
- Added owl:disjointWith support in RDF import, export, diff, and version rollback.

### Changed

- Removed restrictive relationship type whitelist — any alphanumeric relationship type is now accepted after sanitization.
- LLM prompt updated to include RELATED_TO and DISJOINT_WITH as relationship types.

## [0.3.0] - 2026-05-24

### Added

- Auto-generate class URIs from labels — typing a label auto-fills the URI field with a slugified version using the ontology namespace; URI remains editable for manual override.
- Relationship type picker — after drag-to-connect, a dialog lets you choose the relationship type (SUBCLASS_OF, HAS_PROPERTY, RELATED_TO, EQUIVALENT_TO, DISJOINT_WITH, or custom) instead of defaulting to RELATED_TO.
- Undo/redo for graph editing — client-side mutation stack with Ctrl+Z/Ctrl+Shift+Z keyboard shortcuts; supports undo of add class, delete class, and add relationship operations; undo/redo buttons in toolbar with action descriptions.
- Import existing ontology — new option in the Create Ontology wizard to import .ttl, .owl, .rdf, .jsonld files directly instead of generating from documents; uses rdflib to parse classes, properties, and relationships.

### Changed

- AddClassDialog: Label field moved above URI field for more intuitive flow; added "Auto-generated from label" helper text.

## [0.2.0] - 2026-05-16

### Added

- Visual graph editing — drag between nodes to create relationships, right-click for context menus, toggle edit mode from the toolbar.
- Robust WebSocket reconnection — exponential backoff with dormant mode.
- Class and relationship management in the UI — add classes, draw edges, and delete nodes.
- Refreshed README with screenshots, quick start guide, and updated roadmap.

### Fixed

- editMode reference lost during merge conflict resolution in GraphViewer.tsx.
- Connection banner not appearing on initial WebSocket failure.

## [0.1.0] - 2026-04-19

### Added

- PDF document upload with automatic text extraction and chunking.
- LLM-powered entity and property extraction (Azure OpenAI, OpenAI, Anthropic).
- Automatic ontology assembly with deduplication and hierarchy inference.
- Apache AGE graph storage with per-ontology named graphs.
- Interactive Cytoscape.js force-directed graph visualization.
- Multi-format export: JSON, Turtle (TTL), JSON-LD, RDF/XML.
- SHACL validation of generated ontologies via pyshacl.
- Ontology versioning with snapshot creation on each generation.
- Real-time WebSocket progress updates during processing.
- Background task processing via Celery + Redis.
- Docker Compose orchestration for all services (frontend, backend, PostgreSQL + AGE, Redis).

### Known Issues

- No authentication or authorization; intended for local / trusted-network use only.
- WebSocket reconnection after network interruption is not yet handled gracefully.
- SHACL violation details are not yet surfaced in the graph editor UI.
