# Upload your ontology to SDCStudio

[SDCStudio](https://sdcstudio.axius-sdc.com) builds data models. When it creates a component, such as "Pump serial number", it looks for a concept that says what the component means, and links to it. If you upload your ontology, your own terms are among the ones it searches.

Your ontology does not become a data model. It supplies the terms a model links to.

## Before you export

1. **Check the namespace.** Once a published component links to one of your terms, it holds that address permanently. Set your own namespace when you create the ontology in OntoDraft. The form in SDCStudio does not change the addresses in the file.
2. **Label every term, and describe it.** SDCStudio finds terms by their labels and descriptions. A term with no label is never suggested.
3. **Name your relationships.** A named relationship becomes a property. One you leave unnamed is exported as `rdfs:seeAlso`, which only says that two terms are related.
4. **Review the draft.** Remove what the language model got wrong.

## Export and upload

1. In OntoDraft, open the ontology and export it as **Turtle (TTL)**.
2. In SDCStudio, open **Ontologies** and click **Upload Ontology**.
3. Choose the file. SDCStudio takes Turtle or N-Triples, in UTF-8, up to 10 MB.
4. Enter a short **Namespace Abbreviation**, such as `pumps`, and the same **Namespace URI** you used in OntoDraft.
5. Under **Attach to project**, choose the project you will build in. A private ontology is searched only in the projects it is attached to.
6. Leave **Public** off to keep it private.

## Build after you upload

SDCStudio looks for links when it creates a component, so upload and attach the ontology **before** you build. A component you reuse from the catalog keeps the links it was published with.

There are three ways to build:

| Starting from | Use |
|---|---|
| A data file or a template | Upload it in SDCStudio |
| A database, CSV or JSON files, with an AI assistant | [SDC Agents](https://github.com/SemanticDataCharter/SDC_Agents) |
| An application you are building, with an AI assistant | [sdcmodeler](https://github.com/Axius-SDC/sdcmodeler) |

SDC Agents builds in your current project in SDCStudio, so attach the ontology to that project. It also publishes the model in the same step, and a published component cannot change. To review the links before anything is published, build from an upload in the SDCStudio web application instead.

## Private terms in public models

If you publish in a public project and a component links to a term found only in your private ontology, other people see the term's address but not its label or definition. SDCStudio lists these links before you publish in the web application. Make the ontology public first if others should be able to read its terms.

## Changing the ontology later

Use **Replace file** on the ontology's page. Every project it is attached to uses the new version at once. Components already published keep the links they have, so do not reuse an old address for a new meaning.

For the full rules, see SDCStudio's [Semantic Enhancement Guide](https://axius-sdc.com/docs/user-guides/semantic-enhancement.html).
