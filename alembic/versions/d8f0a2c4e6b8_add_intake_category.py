"""Add category to proposal intake."""

import sqlalchemy as sa
from alembic import op

revision = "d8f0a2c4e6b8"
down_revision = "cae142f780ad"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("proposal_intake") as batch_op:
        batch_op.add_column(sa.Column("category", sa.String(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("proposal_intake") as batch_op:
        batch_op.drop_column("category")
