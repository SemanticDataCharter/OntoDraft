# Contributing to OntoDraft

Bug reports, fixes, documentation and ideas are welcome. Please follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Before you start

- **A bug or a small fix:** open an issue, or go straight to a pull request.
- **A new feature, or a change to the API or the export:** open an issue first, so we can agree on it before you spend time.
- **A security problem:** report it [privately](SECURITY.md).

## The parts

| Folder | What it is |
|---|---|
| `backend/` | The API and the worker: Python, FastAPI, Celery |
| `frontend/` | The web page: React, TypeScript |
| `src/ontodraft/` | The `ontodraft` command that `pip install ontodraft` gives |
| `Dockerfile` | The image that command runs, with the backend and the built page |
| `docker-compose.yml` | The development setup, which reloads when you change code |

## Set up

Fork the repository, then:

```bash
git clone https://github.com/YOUR_USERNAME/OntoDraft.git
cd OntoDraft
git checkout dev
cp .env.example .env        # add your language model key
docker compose up --build -d
```

The page is at http://localhost:5173. The worker does not reload: after a change to its code, run `docker compose restart celery-worker`.

## Test

```bash
# Backend
cd backend && pip install -e ".[dev]" && ruff check app tests && pytest

# Frontend
cd frontend && npm ci && npm run lint && npm test && npm run build

# The ontodraft command
pip install -e ".[dev]" && ruff check src tests && pytest

# The ontodraft command with a real image
docker build -t ontodraft:test . && ONTODRAFT_IMAGE=ontodraft:test tests/smoke.sh
```

The graph tests need Apache AGE and are skipped without it. See [Tests](README.md#tests) to run them. CI runs everything.

## Pull requests

1. Branch from `dev`, and open the pull request against `dev`.
2. Add a test for new behavior, and a line under `[Unreleased]` in `CHANGELOG.md`.
3. Keep one subject to a pull request.

Your contribution is licensed under the [Apache License 2.0](LICENSE).

## Releases (maintainers)

1. On `dev`, set the version. `tests/test_cli.py` checks that every file has the same one. Date the entry in `CHANGELOG.md`.
2. Merge `dev` into `main` with a merge commit.
3. Tag that commit with the release key and push the tag: `git tag -s v4.1.0 -m "OntoDraft 4.1.0"`.

The [release workflow](.github/workflows/release.yml) then checks the signature, publishes the image, tries the package with it, and publishes to PyPI and GitHub. Versions start with 4, the generation of the Semantic Data Charter reference model.
