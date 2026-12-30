# Bring in terms from Auto Ontology

[Auto Ontology](https://github.com/NVIDIA/auto-ontology), an open-source project from NVIDIA, proposes a business term for each table of your databases and describes its columns. Your people correct and certify them there. OntoDraft reads the certified ones and puts them in an ontology you can edit, combine with your own terms and export.

OntoDraft only reads. It changes nothing in Auto Ontology.

> **Upgraded from 4.2.0 or earlier?** Your settings file does not have the two lines below. Add them yourself: an upgrade never changes that file.

## Before you start

**Certify columns too.** Auto Ontology certifies a term's name, its description and each of its columns separately. OntoDraft takes a term when its name and description are both certified, and a column when the column is certified and its term comes in. If nobody certified the columns, you get terms for tables only and a nearly empty column map.

**Make an API token** in Auto Ontology, under the user menu, **API Tokens**. Its owner needs permission to read the catalog and to export the model. OntoDraft uses the export to leave out placeholders and to notice when a text quotes a value from your database.

**Add two lines to the settings file.** `ontodraft settings` prints where it is. In a clone, it is `.env`.

```
ONTODRAFT_AUTO_ONTOLOGY_URL=http://host.docker.internal:3000
ONTODRAFT_AUTO_ONTOLOGY_TOKEN=your-token
```

Then run `ontodraft up` again (in a clone, `docker compose up -d`).

- Give the address you open Auto Ontology at. If it runs on the same computer, write `host.docker.internal` in place of `localhost`, because OntoDraft runs in a container. On Linux this does not reach a port that Auto Ontology publishes on `127.0.0.1` only. Its own Docker Compose file publishes port 3000 on every address, which works.
- Use an `https://` address for an Auto Ontology on another computer. The token travels with every request.
- One OntoDraft reads one Auto Ontology.

The token and the column names of your databases are now in OntoDraft. It has no sign-in, so keep it reachable from your own computer only, as it is when installed.

## Read, check, add

Open an ontology and choose **Auto Ontology** above the graph, then **Read**. Reading changes nothing in your ontology. It fills these lists:

| List | What it holds |
|---|---|
| Replaced | Terms you added that Auto Ontology no longer has. See [After a source is reset](#after-a-source-is-reset) |
| Changed | Terms you added whose certified text is different now, old and new beside each other |
| To add | Certified terms, ready to come in |
| To check | Certified terms that a person has to look at first |
| In this ontology | Terms you added, with their addresses |
| Not ready | What was left out, and why |

**To check** holds two kinds: a text that quotes a value from your database, such as a customer's name used as an example, and a term or column that is tagged as personal data. Read them, and confirm only those with nothing private in them. OntoDraft does not keep a text that quotes a value until you confirm it. The check compares texts with the sample values Auto Ontology holds, so it does not find everything. It gives no values for a column tagged as personal data: OntoDraft holds that column and its table's term, but cannot tell when the text of another column quotes such a value. Read what you add.

**To add:** choose the terms and columns you want. Each becomes an untyped term, exported as a `skos:Concept`:

- A table's term gets an address made from its name, such as `Invoice`.
- A column's term stands beside it with an address made from both names, such as `InvoiceDueDate`, and is linked to it with `skos:related`. Its name stays "Due Date".

Nothing joins a term you already have by itself, not even one with the same name: the same word can mean one thing in a contract and another in a table. The list says when a name is already here. To join such terms, see [Match your own terms](#match-your-own-terms).

## Say what a term is

An untyped term does not say whether it is a class or a property. To set it, turn on editing, select the term and choose its **Type**. OntoDraft suggests a class for a table and a property for a column. You decide, one term at a time.

You can change the type later, also after an export. The address and the text stay. If the term has a relationship that the new type cannot have, such as a parent class for a property, OntoDraft names it, and you remove it first.

## Match your own terms

Terms from your documents and terms from your databases often mean the same thing. Choose **Match terms** above the graph to find such pairs and decide on each. A pair has one of your own terms, from a document, a file or your keyboard, and one certified term.

**Same name** lists pairs whose names or synonyms are equal when capitals, spaces and hyphens do not count. For a column, the name of its table in front counts too: "Invoice due date" finds the column "Due Date" of "Invoice".

**Same meaning** lists pairs that your language model suggests, with its reason. It compares only when you choose **Compare by meaning**, and the page says first which provider gets how many terms. It sends names, synonyms and descriptions. It does not send the names of tables and columns, or a certified term that is tagged as personal data or quotes a value from your database, even if you confirmed it. A suggestion goes away when one of the two texts changes.

Choose one or more pairs, then answer:

| Answer | What happens |
|---|---|
| Same meaning | A preview shows the merge. Nothing changes until you confirm it |
| Different | The pair is not suggested again |
| Different, but related | The same, and the two terms are linked |

You can change an answer under **Answered**.

### What a merge does

The two terms become one:

- The certified name and definition stay, and stay read-only. The name and synonyms of your own term become synonyms.
- Your description is used if the certified term has none. If it has one, the preview shows yours as not kept.
- Your relationships move along. One that would make no sense afterwards, such as a term being its own parent, is left out, and the preview names it.
- The merged term is a class or a property if your own term was. Two terms with different types cannot be merged.
- The address that you exported stays. If you exported both or neither, the certified term's address stays. The other address leads to the merged term: a document that names your old term adds to the merged one. If the other address was exported, later exports list it as deprecated and name the new one (`dcterms:isReplacedBy`).

The column map follows the address.

### Take a merge apart

Choose **Take apart** under **Answered**. Both terms come back with their own text and relationships. What you changed since the merge stays with the certified term.

This also works after an export. The address that stayed then keeps the certified text, because others may use it. If that was the address of your own term, your own term gets a new one.

### Coverage

**Coverage** lists every term once: in both, only in the databases, or only here, with the documents a term was found in. OntoDraft records these documents from version 4.4.0 on. For documents read before that, it compares names, so some can be missing.

## Editing

The name and definition of a certified term are read-only here. Change them in Auto Ontology, certify them, read again, and accept the change under **Changed**. The address stays, and so do the synonyms, descriptions and relationships you added. Those are yours to edit.

If a term loses its certification, its text here stays as it was.

## After a source is reset

When somebody resets or removes and adds a source in Auto Ontology, every term gets a new identity there. OntoDraft then lists the old terms under **Replaced**, with a suggestion for each. Matches on the same table and column are filled in, and others are only suggested. Check the list and confirm it. Each term keeps its address and text.

Until you answer, OntoDraft adds nothing new, because the same column could get a second address. Exports still work.

If nothing replaces a term, choose **Keep it as our own term**. You can then edit it, and it leaves the column map.

## The column map

**Download** under **Column map** gives a CSV file that says which address each database column means. It covers columns whose terms you added and exported, because an export makes an address permanent. A foreign key gets the address of the column it points to when Auto Ontology lists both under one attribute.

**Do not share this file or upload it with the ontology.** It names your databases, tables and columns. The ontology does not.

## If you made a vocabulary with SDC_Agents

The Vocabulary toolset of [SDC_Agents](https://github.com/SemanticDataCharter/SDC_Agents) gives its own addresses to Auto Ontology terms. To keep them:

1. Create the ontology in OntoDraft with the same namespace.
2. Before you add terms, open **Auto Ontology** and choose the file `.sdc-cache/vocabulary/registry.json` under **Addresses from SDC_Agents**.
3. Read, and add your terms. Those that SDC_Agents exported get the address they had.

A term you exported and later left out in SDC_Agents is exported as deprecated.

## Tested version

This release was tested with Auto Ontology 1.5.0, running and with recorded answers. A version that answers differently gives an error, and what you read before stays.
