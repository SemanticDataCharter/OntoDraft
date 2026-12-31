"""Merge terms from documents with terms from Auto Ontology."""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def _uri(name: str) -> sa.Column:
    return sa.Column(name, sa.Text(), nullable=False)


def _flag(name: str) -> sa.Column:
    return sa.Column(name, sa.Boolean(), server_default=sa.text("false"), nullable=False)


def _table(name: str, *columns, index: bool = True) -> None:
    op.create_table(
        name,
        sa.Column("ontology_id", sa.Uuid(), nullable=False),
        *columns,
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["ontology_id"], ["public.ontologies.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        schema="public",
    )
    if index:
        op.create_index(f"ix_public_{name}_ontology_id", name, ["ontology_id"], schema="public")


def upgrade() -> None:
    _table(
        "term_pairs",
        _uri("own_uri"),
        _uri("certified_uri"),
        sa.Column("reason", sa.Text(), server_default="", nullable=False),
        sa.Column("texts_hash", sa.String(64), server_default="", nullable=False),
        sa.Column("answer", sa.String(16), server_default="", nullable=False),
        sa.Column("answered_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("ontology_id", "own_uri", "certified_uri"),
    )
    _table(
        "term_merges",
        sa.Column("item_id", sa.Uuid(), nullable=True),
        _uri("kept_uri"),
        _uri("own_uri"),
        _uri("certified_uri"),
        sa.Column("before", sa.JSON(), nullable=False),
        sa.Column("added", sa.JSON(), nullable=False),
        _flag("exported"),
        _flag("undone"),
        sa.ForeignKeyConstraint(["item_id"], ["public.auto_ontology_items.id"], ondelete="SET NULL"),
    )
    _table(
        "term_documents",
        _uri("uri"),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["document_id"], ["public.documents.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("ontology_id", "uri", "document_id"),
    )
    _table(
        "meaning_comparisons",
        sa.Column("running_since", sa.DateTime(), nullable=True),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("done", sa.Integer(), server_default="0", nullable=False),
        sa.Column("total", sa.Integer(), server_default="0", nullable=False),
        sa.Column("error", sa.Text(), server_default="", nullable=False),
        sa.UniqueConstraint("ontology_id"),
        index=False,
    )
    op.add_column("exported_terms", sa.Column("replaced_by", sa.Text(), nullable=True), schema="public")
    op.add_column("auto_ontology_items", _flag("exported_before"), schema="public")


def downgrade() -> None:
    op.drop_column("auto_ontology_items", "exported_before", schema="public")
    op.drop_column("exported_terms", "replaced_by", schema="public")
    for name in ("meaning_comparisons", "term_documents", "term_merges", "term_pairs"):
        op.drop_table(name, schema="public")
