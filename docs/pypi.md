# OntoDraft

**Draft an ontology from your documents, then finish it in a graph editor.**

Give OntoDraft PDF, Word, text or Markdown files, and a language model you choose proposes classes, properties and relationships. You correct the draft on a graph canvas and export standard OWL as Turtle, RDF/XML or JSON-LD.

The draft is a starting point. A person who knows the subject should review every term before anyone relies on it.

![The editor with an ontology shown as a graph](https://raw.githubusercontent.com/SemanticDataCharter/OntoDraft/main/docs/screenshots/editor-graph.png)

## Start

You need [Docker](https://docs.docker.com/get-docker/) with Compose 2, running, and Python 3.11 or later.

```bash
pip install ontodraft
ontodraft up
```

Then open http://localhost:8642. The first start downloads the container images.

To draft from documents, add the key of your language model provider (OpenAI, Anthropic, Google or Azure OpenAI) to the settings file and run `ontodraft up` again. `ontodraft settings` prints where the file is.

| Command | What it does |
|---|---|
| `ontodraft up` | Start, or restart with new settings. `--port` picks another port |
| `ontodraft down` | Stop, and keep your ontologies |
| `ontodraft status` | Show what is running |
| `ontodraft logs` | Show the logs. `--follow` keeps going |
| `ontodraft settings` | Print where the settings file is |

**Run it on your own machine.** OntoDraft has no sign-in, so it is reachable from your machine only. The text of your documents goes to the language model provider you configure.

To upgrade, run `pip install --upgrade ontodraft` and `ontodraft up`. Your ontologies stay, and OntoDraft brings its database up to date by itself.

## More

- [Features, screenshots and development setup](https://github.com/SemanticDataCharter/OntoDraft#readme)
- [Upload your ontology to SDCStudio](https://github.com/SemanticDataCharter/OntoDraft/blob/main/docs/upload-to-sdcstudio.md), to link data models to your terms
- [Bring in terms from Auto Ontology](https://github.com/SemanticDataCharter/OntoDraft/blob/main/docs/auto-ontology.md), certified by your people from your databases
- [Changelog](https://github.com/SemanticDataCharter/OntoDraft/blob/main/CHANGELOG.md)

OntoDraft is a fork of [OntoSphere](https://github.com/boricles/ontosphere), created by Boris Villazón-Terrazas, with Boris's agreement. Apache License 2.0.
