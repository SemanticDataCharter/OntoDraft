"""The tables of OntoDraft 4.1.0.

Versions up to 4.1.0 created these at startup and kept no record of it, so
every statement leaves a table that is there alone.
"""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS public.users (
        email VARCHAR(320) NOT NULL,
        display_name VARCHAR(255) NOT NULL,
        id UUID DEFAULT gen_random_uuid() NOT NULL,
        created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT now() NOT NULL,
        PRIMARY KEY (id)
    )""",
    """CREATE UNIQUE INDEX IF NOT EXISTS ix_public_users_email ON public.users (email)""",
    """CREATE TABLE IF NOT EXISTS public.ontologies (
        user_id UUID NOT NULL,
        name VARCHAR(255) NOT NULL,
        description TEXT DEFAULT '' NOT NULL,
        namespace_uri VARCHAR(2048) NOT NULL,
        status VARCHAR(20) DEFAULT 'draft' NOT NULL,
        updated_at TIMESTAMP WITHOUT TIME ZONE DEFAULT now(),
        id UUID DEFAULT gen_random_uuid() NOT NULL,
        created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT now() NOT NULL,
        PRIMARY KEY (id),
        FOREIGN KEY(user_id) REFERENCES public.users (id) ON DELETE CASCADE
    )""",
    """CREATE INDEX IF NOT EXISTS ix_public_ontologies_user_id ON public.ontologies (user_id)""",
    """CREATE TABLE IF NOT EXISTS public.documents (
        ontology_id UUID NOT NULL,
        filename VARCHAR(512) NOT NULL,
        content_type VARCHAR(255) NOT NULL,
        file_path VARCHAR(2048) NOT NULL,
        file_size INTEGER NOT NULL,
        status VARCHAR(20) DEFAULT 'pending' NOT NULL,
        error_message TEXT,
        id UUID DEFAULT gen_random_uuid() NOT NULL,
        created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT now() NOT NULL,
        PRIMARY KEY (id),
        FOREIGN KEY(ontology_id) REFERENCES public.ontologies (id) ON DELETE CASCADE
    )""",
    """CREATE INDEX IF NOT EXISTS ix_public_documents_ontology_id ON public.documents (ontology_id)""",
    """CREATE TABLE IF NOT EXISTS public.ontology_versions (
        ontology_id UUID NOT NULL,
        version_number INTEGER NOT NULL,
        snapshot_jsonld JSON,
        description TEXT DEFAULT '' NOT NULL,
        id UUID DEFAULT gen_random_uuid() NOT NULL,
        created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT now() NOT NULL,
        PRIMARY KEY (id),
        FOREIGN KEY(ontology_id) REFERENCES public.ontologies (id) ON DELETE CASCADE
    )""",
    """CREATE INDEX IF NOT EXISTS ix_public_ontology_versions_ontology_id ON public.ontology_versions (ontology_id)""",
    """CREATE TABLE IF NOT EXISTS public.concept_provenance (
        ontology_id UUID NOT NULL,
        concept_uri VARCHAR(2048) NOT NULL,
        document_id UUID,
        prompt_text TEXT NOT NULL,
        response_text JSON,
        extracted_data JSON,
        id UUID DEFAULT gen_random_uuid() NOT NULL,
        created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT now() NOT NULL,
        PRIMARY KEY (id),
        FOREIGN KEY(ontology_id) REFERENCES public.ontologies (id) ON DELETE CASCADE,
        FOREIGN KEY(document_id) REFERENCES public.documents (id) ON DELETE SET NULL
    )""",
    """CREATE INDEX IF NOT EXISTS ix_public_concept_provenance_ontology_id ON public.concept_provenance (ontology_id)""",
)


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    raise NotImplementedError("This would delete every ontology.")
