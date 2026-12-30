# Security policy

## Supported versions

| Version | Security fixes |
|---|---|
| 4.1.x | Yes |
| Earlier | No. Upgrade to 4.1 |

## Report a vulnerability

**Do not open a public issue.** Report it privately: open this repository's **Security** tab and choose [Report a vulnerability](https://github.com/SemanticDataCharter/OntoDraft/security/advisories/new).

Say which version you use and how you run it, what an attacker could do, and how to reproduce it. Leave out real API keys and confidential documents.

We acknowledge a report within 48 hours, give a first assessment within 5 business days, and publish an advisory once a fix is available.

## What to know before you run it

OntoDraft is for one person on their own machine.

- **It has no sign-in.** Anyone who can reach it can read, change and delete every ontology. The `ontodraft` command and Docker Compose make it reachable from your machine only (`127.0.0.1`). Do not put it on a network without your own access control in front of it.
- **Your documents go to the language model provider you configure.** OntoDraft sends their text there to draft the ontology. Check that you may share them.
- **Your API key is in a plain text file**: the one `ontodraft settings` names, or `.env` in a clone. The command makes its file readable by you only. Anyone who can use Docker on your machine can also read the key from the running containers.
- **Uploaded documents stay** in a Docker volume on your machine until you delete the volume.
- **A document can try to steer the language model.** The result is only a draft ontology, but review it before you use it.

## How releases are protected

- A release starts only from a tag signed with the release key. The workflow checks the signature against a fixed fingerprint.
- PyPI receives the package through Trusted Publishing, so no PyPI password or token is stored.
- Workflow actions are pinned to exact commits, and the build tools for the package to exact hashes. Dependabot proposes updates.
