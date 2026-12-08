"""p9_002: drop the unused SNOMED CT tables.

Nothing in the running application reads or writes ``snomed_concepts`` or
``snomed_relationships``: the models existed but were never registered by the
app, and no route or service touched them. They are dropped here; the original
migration (``s3_022_snomed_ct``) remains the reference for recreating them, and
this migration's ``downgrade`` restores them verbatim.

Revision ID: p9_002_drop_snomed_tables
Revises: p9_001_drop_redundant_indexes
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = 'p9_002_drop_snomed_tables'
down_revision = 'p9_001_drop_redundant_indexes'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_table('snomed_relationships')
    op.drop_table('snomed_concepts')


def downgrade() -> None:
    op.create_table(
        'snomed_concepts',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('concept_id', sa.String(length=20), nullable=False),
        sa.Column('term', sa.Text(), nullable=False),
        sa.Column('term_ar', sa.Text(), nullable=True),
        sa.Column('semantic_tag', sa.String(length=50), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.text('true')),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('concept_id'),
    )
    op.create_index('ix_snomed_concepts_concept_id', 'snomed_concepts', ['concept_id'], unique=True)

    op.create_table(
        'snomed_relationships',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('source_id', sa.String(length=20), nullable=False),
        sa.Column('target_id', sa.String(length=20), nullable=False),
        sa.Column('relationship_type', sa.String(length=50), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.text('true')),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_snomed_relationships_source', 'snomed_relationships', ['source_id'])
    op.create_index('ix_snomed_relationships_target', 'snomed_relationships', ['target_id'])
