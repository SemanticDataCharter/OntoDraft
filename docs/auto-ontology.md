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

Nothing joins a term you already have, not even one with the same name: the same word can mean one thing in a contract and another in a table. The list says when a name is already here. If you have terms from documents and from databases, look for such pairs yourself.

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
