"""Alembic environment.

``app.migrations.upgrade_database`` runs this at startup, on a connection it
hands over. On the command line (``alembic revision --autogenerate``) it opens
its own. The database address comes from :mod:`app.config`.
"""

from __future__ import annotations

import asyncio

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import get_settings
from app.models import Base


def _include(_object, name, type_, _reflected, compare_to) -> bool:
    """Leave Apache AGE's own tables out of ``--autogenerate``."""
    return type_ != "table" or compare_to is not None or name in {
        table.name for table in Base.metadata.tables.values()
    }


def _run(connection: Connection) -> None:
    # The models name the schema "public". Without this, the database leaves it
    # out as the default one, and --autogenerate sees two different tables.
    connection.dialect.default_schema_name = None
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        # AGE puts its own schema first in the search path.
        version_table_schema="public",
        include_schemas=True,
        # Not the schemas of Apache AGE and its graphs.
        include_name=lambda name, kind, parents: kind != "schema" or name == "public",
        include_object=_include,
    )
    with context.begin_transaction():
        context.run_migrations()


async def _run_from_command_line() -> None:
    engine = create_async_engine(get_settings().DATABASE_URL, poolclass=pool.NullPool)
    async with engine.begin() as connection:
        await connection.run_sync(_run)
    await engine.dispose()


if (handed_over := context.config.attributes.get("connection")) is not None:
    _run(handed_over)
else:
    asyncio.run(_run_from_command_line())
