"""Keep what was read from Auto Ontology."""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def _text(name: str) -> sa.Column:
    return sa.Column(name, sa.Text(), server_default="", nullable=False)


def _flag(name: str, value: str) -> sa.Column:
    return sa.Column(name, sa.Boolean(), server_default=sa.text(value), nullable=False)


def _own() -> list[sa.Column]:
    return [
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    ]


def upgrade() -> None:
    op.create_table(
        "auto_ontology_sources",
        sa.Column("ontology_id", sa.Uuid(), nullable=False),
        _text("origin"),
        sa.Column("stated_version", sa.String(64), server_default="", nullable=False),
        sa.Column("read_at", sa.DateTime(), nullable=True),
        sa.Column("reading_since", sa.DateTime(), nullable=True),
        sa.Column("read_done", sa.Integer(), server_default="0", nullable=False),
        sa.Column("read_total", sa.Integer(), server_default="0", nullable=False),
        _text("error"),
        sa.Column("warnings", sa.JSON(), nullable=True),
        *_own(),
        sa.ForeignKeyConstraint(["ontology_id"], ["public.ontologies.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("ontology_id"),
        schema="public",
    )
    op.create_table(
        "auto_ontology_items",
        sa.Column("ontology_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("source_id", sa.String(64), nullable=False),
        sa.Column("parent_id", sa.Uuid(), nullable=True),
        _text("name"),
        _text("definition"),
        sa.Column("synonyms", sa.JSON(), nullable=True),
        sa.Column("text_hash", sa.String(64), server_default="", nullable=False),
        _flag("text_withheld", "false"),
        *(
            sa.Column(name, sa.JSON(), nullable=True)
            for name in ("columns", "tables", "blocked", "holds", "pii_columns")
        ),
        sa.Column("confirmed_hash", sa.String(64), server_default="", nullable=False),
        sa.Column("confirmed_at", sa.DateTime(), nullable=True),
        _flag("present", "true"),
        _flag("detached", "false"),
        sa.Column("uri", sa.Text(), nullable=True),
        sa.Column("accepted_hash", sa.String(64), server_default="", nullable=False),
        sa.Column("added_at", sa.DateTime(), nullable=True),
        *_own(),
        sa.ForeignKeyConstraint(["ontology_id"], ["public.ontologies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["parent_id"], ["public.auto_ontology_items.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        schema="public",
    )
    op.create_index(
        "ix_public_auto_ontology_items_ontology_id",
        "auto_ontology_items",
        ["ontology_id"],
        schema="public",
    )


def downgrade() -> None:
    op.drop_table("auto_ontology_items", schema="public")
    op.drop_table("auto_ontology_sources", schema="public")
