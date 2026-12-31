# Upload your ontology to SDCStudio

[SDCStudio](https://sdcstudio.axius-sdc.com) builds data models. A component in a model, such as "Pump serial number", can link to a concept that says what it means. SDCStudio can look for that concept. If you upload your ontology, your own terms are among the ones it searches.

Your ontology does not become a data model. It supplies the terms a model links to.

## Before you export

1. **Check the namespace.** Once a published component links to one of your terms, it holds that address permanently. Set your own namespace when you create the ontology in OntoDraft. The form in SDCStudio does not change the addresses in the file.
2. **Label every term, and describe it.** SDCStudio finds terms by their labels, descriptions and definitions. A term with no label is never suggested. Use the full name as the label, and keep abbreviations and other names as synonyms: "Systolic Blood Pressure", with the synonym "SBP". OntoDraft does this for the terms it drafts. The export holds synonyms as `skos:altLabel`, which the automatic search for links does not read.
3. **Name your relationships.** A named relationship becomes a property. One you leave unnamed is exported as `rdfs:seeAlso`, which only says that two terms are related.
4. **Review the draft.** Remove what the language model got wrong.

## Export and upload

1. In OntoDraft, open the ontology and export it as **Turtle (TTL)**.
2. In SDCStudio, open **Ontologies** and click **Upload Ontology**.
3. Choose the file. SDCStudio takes Turtle or N-Triples, in UTF-8, up to 10 MB.
4. Enter a short **Namespace Abbreviation**, such as `pumps`, and the same **Namespace URI** you used in OntoDraft.
5. Under **Attach to project**, choose the project you will build in. A private ontology is searched only in the projects it is attached to.
6. Leave **Public** off to keep it private.
7. Check the abbreviation, namespace, description and organization before you click **Upload Ontology**. You cannot edit them afterwards. The organization is the one that owns or maintains the ontology, not the publisher of the documents you drafted it from.

### From a terminal

Instead of steps 2 to 7, you can upload the file with [sdcmodeler](https://github.com/Axius-SDC/sdcmodeler) 4.15.0 or later. It needs an API key from SDCStudio.

```bash
sdcmodeler ontology upload pumps.ttl --abbrev pumps --namespace https://yourdomain/pumps# --project PROJECT_ID
```

It says what will be sent and which project's team will be able to read the ontology, and then asks. Leave out `--project` to see your projects and their ids. An ontology uploaded this way is always private. It also refuses OntoDraft's column map, which is private and must stay on your machine.

## Build after you upload

When SDCStudio builds a whole model, from an upload or through an AI assistant, it looks for a link for each new component, so upload and attach the ontology **before** you build. A component you reuse from the catalog keeps the links it was published with.

A component you create by hand gets no link by itself. Save it as a draft, click **Edit**, and use **Suggest links** in the **Semantic Linking** step. Tick the links you want, click **Keep**, then save the component.

Your settings in SDCStudio also affect which links you are offered, and in which order. In **Settings**, on the **Preferences** tab, **Ontologies in semantic linking** lists each ontology you can see. A new upload starts as **Normal**, with the same weight as the standard ontologies. Set it to **Preferred** to rank its terms higher, and check that it is not **Excluded**, because then it is never searched. The **Weights** on that tab say how much each setting counts. The closest match in meaning still comes first; the weights help choose which terms are compared, and decide between matches that are nearly equal. These settings are your own, so a teammate can be offered different links.

There are three ways to build a whole model:

| Starting from | Use |
|---|---|
| A data file or a template | Upload it in SDCStudio |
| A database, CSV or JSON files, with an AI assistant | [SDC Agents](https://github.com/SemanticDataCharter/SDC_Agents) |
| An application you are building, with an AI assistant | [sdcmodeler](https://github.com/Axius-SDC/sdcmodeler) |

SDC Agents builds in your current project in SDCStudio, so attach the ontology to that project. Unless you ask for a draft, it also publishes the model in the same step, and a published component cannot change.

To review the links before anything is published, ask the assistant to build a **draft**. This needs SDC Agents 4.11.0 or later. You then check the draft, correct it and publish it in SDCStudio:

- Each new component's links are in its own form, where you can also use **Suggest links**.
- The model has links of its own. Check them on the model's page, under **Edit**.
- Correct the draft instead of building it again. Another build makes, and charges for, another model.

[Build a draft to check first](https://github.com/SemanticDataCharter/SDC_Agents/blob/main/docs/user/workflows.md#workflow-1b-build-a-draft-to-check-first) in the SDC Agents documentation has the steps and the cost. Drafts need SDCStudio 4.37.21 or later, and changing the model's own links needs 4.37.25. You can also build from an upload in the SDCStudio web application and review the links there.

## Private terms in public models

If you publish in a public project and a component links to a term found only in your private ontology, other people see the term's address but not its label or definition. SDCStudio lists these links before you publish in the web application. Make the ontology public first if others should be able to read its terms.

## Changing the ontology later

Use **Replace file** on the ontology's page, or `sdcmodeler ontology replace`, which first saves a copy of the present file. Every project it is attached to uses the new version at once. Components already published keep the links they have, so an address must never get a new meaning. OntoDraft 4.2.0 and later see to that: a term you delete after an export stays in the file, marked as deprecated, and its address is not given to another term.

SDCStudio does not read that mark yet, so **Suggest links** can still offer a deprecated term. Check that a term is still in your ontology before you keep a link to it.

For the full rules, see SDCStudio's [Semantic Enhancement Guide](https://axius-sdc.com/docs/user-guides/semantic-enhancement.html).
