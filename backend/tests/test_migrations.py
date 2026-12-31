"""A database from an earlier version is brought up to date by itself. On Apache AGE."""

from __future__ import annotations

import asyncio
import os

import pytest
import pytest_asyncio
from alembic import command
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.config import get_settings
from app.migrations import alembic_config, upgrade_database
from app.migrations.versions import __path__ as steps

URL = os.environ.get("ONTODRAFT_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="ONTODRAFT_TEST_DATABASE_URL is not set")


@pytest_asyncio.fixture()
async def empty():
    """An empty database beside the one the other tests use."""
    name = "ontodraft_upgrade_test"
    admin = create_async_engine(URL, poolclass=NullPool, isolation_level="AUTOCOMMIT")
    async with admin.connect() as conn:
        await conn.execute(text(f"DROP DATABASE IF EXISTS {name}"))
        await conn.execute(text(f"CREATE DATABASE {name}"))
    url = make_url(URL).set(database=name).render_as_string(hide_password=False)
    engine = create_async_engine(url, poolclass=NullPool)
    yield url, engine
    await engine.dispose()
    async with admin.connect() as conn:
        await conn.execute(text(f"DROP DATABASE {name}"))
    await admin.dispose()


async def test_the_steps_give_the_tables_that_the_code_uses(empty, monkeypatch):
    url, _ = empty
    await upgrade_database(url)
    await upgrade_database(url)  # Nothing left to do.

    # What a developer runs. It fails if the models need a step that is missing.
    monkeypatch.setattr(get_settings(), "DATABASE_URL", url)
    await asyncio.to_thread(command.check, alembic_config())


async def test_the_server_and_the_worker_can_start_together(empty):
    url, _ = empty
    await asyncio.gather(*(upgrade_database(url) for _ in range(4)))


async def test_ontologies_from_4_1_0_are_kept(empty):
    import importlib.util
    from pathlib import Path

    url, engine = empty
    path = Path(next(iter(steps))) / "0001_tables_of_4_1_0.py"
    spec = importlib.util.spec_from_file_location("first", path)
    first = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(first)
    async with engine.begin() as conn:
        for statement in first.STATEMENTS:
            await conn.execute(text(statement))
        await conn.execute(text("INSERT INTO users (email, display_name) VALUES ('a@b.test', 'A')"))
        await conn.execute(text(
            "INSERT INTO ontologies (user_id, name, namespace_uri) SELECT id, 'Old', 'https://o.test/#' FROM users"
        ))
    await upgrade_database(url)
    async with engine.begin() as conn:
        rows = (await conn.execute(text("SELECT name, exports_recorded FROM ontologies"))).all()
        assert [tuple(row) for row in rows] == [("Old", False)]
        # What a server of 4.1.0 writes, had somebody gone back to it.
        await conn.execute(text(
            "INSERT INTO ontologies (user_id, name, namespace_uri) SELECT id, 'New', 'https://n.test/#' FROM users"
        ))


async def test_a_database_from_a_newer_version_is_left_alone(empty):
    url, engine = empty
    await upgrade_database(url)
    async with engine.begin() as conn:
        await conn.execute(text("UPDATE alembic_version SET version_num = '9999'"))
    with pytest.raises(RuntimeError, match="newer version of OntoDraft"):
        await upgrade_database(url)


async def test_ontologies_from_4_2_0_are_kept(empty):
    url, engine = empty
    config = alembic_config()

    def to(revision, connection):
        config.attributes["connection"] = connection
        command.upgrade(config, revision)

    async with engine.begin() as conn:
        await conn.run_sync(lambda c: to("0002", c))
        await conn.execute(text("INSERT INTO users (email, display_name) VALUES ('a@b.test', 'A')"))
        await conn.execute(text(
            "INSERT INTO ontologies (user_id, name, namespace_uri) SELECT id, 'Old', 'https://o.test/#' FROM users"
        ))
        await conn.execute(text(
            "INSERT INTO exported_terms (ontology_id, uri, rdf_type) SELECT id, 'https://o.test/#A', 'owl:Class' FROM ontologies"
        ))
    await upgrade_database(url)
    async with engine.begin() as conn:
        assert (await conn.scalar(text("SELECT count(*) FROM exported_terms"))) == 1
        assert (await conn.scalar(text("SELECT count(*) FROM auto_ontology_items"))) == 0


async def test_ontologies_from_4_3_0_are_kept(empty):
    url, engine = empty
    config = alembic_config()

    def to(revision, connection):
        config.attributes["connection"] = connection
        command.upgrade(config, revision)

    async with engine.begin() as conn:
        await conn.run_sync(lambda c: to("0003", c))
        await conn.execute(text("INSERT INTO users (email, display_name) VALUES ('a@b.test', 'A')"))
        await conn.execute(text(
            "INSERT INTO ontologies (user_id, name, namespace_uri) SELECT id, 'Old', 'https://o.test/#' FROM users"
        ))
        await conn.execute(text(
            "INSERT INTO exported_terms (ontology_id, uri, rdf_type) SELECT id, 'https://o.test/#A', 'owl:Class' FROM ontologies"
        ))
        await conn.execute(text(
            "INSERT INTO auto_ontology_items (ontology_id, kind, source_id, uri) "
            "SELECT id, 'term', '1', 'https://o.test/#B' FROM ontologies"
        ))
    await upgrade_database(url)
    async with engine.begin() as conn:
        assert (await conn.execute(text("SELECT uri, replaced_by FROM exported_terms"))).all() == [
            ("https://o.test/#A", None)
        ]
        assert (await conn.execute(text("SELECT uri, exported_before FROM auto_ontology_items"))).all() == [
            ("https://o.test/#B", False)
        ]
        assert (await conn.scalar(text("SELECT count(*) FROM term_merges"))) == 0
