"""Remember exported terms, so that their addresses are permanent."""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ontologies",
        sa.Column("exports_recorded", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        schema="public",
    )
    # Startup records the terms of these, and then sets it to true.
    op.execute("UPDATE public.ontologies SET exports_recorded = false")
    op.create_table(
        "exported_terms",
        sa.Column("ontology_id", sa.Uuid(), nullable=False),
        sa.Column("uri", sa.Text(), nullable=False),
        sa.Column("rdf_type", sa.String(64), nullable=False),
        sa.Column("label", sa.Text(), server_default="", nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("definition", sa.Text(), server_default="", nullable=False),
        sa.Column("synonyms", sa.JSON(), nullable=True),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["ontology_id"], ["public.ontologies.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        schema="public",
    )
    op.create_index(
        "ix_public_exported_terms_ontology_id", "exported_terms", ["ontology_id"], schema="public"
    )


def downgrade() -> None:
    op.drop_table("exported_terms", schema="public")
    op.drop_column("ontologies", "exports_recorded", schema="public")
