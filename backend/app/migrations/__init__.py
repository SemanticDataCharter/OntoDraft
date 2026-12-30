"""Brings the database to the form this version needs, at every start.

People upgrade with ``pip install --upgrade`` and keep their database, so
nobody is there to run a command. Each step is a file in ``versions``.
"""

from __future__ import annotations

import logging
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from alembic.util import CommandError
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

logger = logging.getLogger(__name__)


def alembic_config() -> Config:
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).parent).replace("%", "%%"))
    return config


def _upgrade(connection: Connection) -> None:
    config = alembic_config()
    config.attributes["connection"] = connection
    try:
        command.upgrade(config, "head")
    except CommandError as exc:
        known = {step.revision for step in ScriptDirectory.from_config(config).walk_revisions()}
        found = connection.execute(text("SELECT version_num FROM public.alembic_version")).scalar()
        if found and found not in known:
            raise RuntimeError(
                "This database was made by a newer version of OntoDraft. Install that version "
                "or a later one. Nothing was changed."
            ) from exc
        raise


async def upgrade_database(url: str) -> None:
    """Apply the steps this database has not had, all or none.

    The server and the worker both call this and start together, so the second
    one waits and then finds nothing to do.
    """
    from app.database import fix_misplaced_tables

    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text("SELECT pg_advisory_xact_lock(hashtext('ontodraft_upgrade'))")
            )
            await fix_misplaced_tables(connection)
            await connection.run_sync(_upgrade)
    finally:
        await engine.dispose()
    logger.info("The database is up to date.")
