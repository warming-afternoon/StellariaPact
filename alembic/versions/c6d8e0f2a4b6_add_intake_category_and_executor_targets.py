"""Add category and executor sign-off list to proposal intake."""

import sqlalchemy as sa
from alembic import op

revision = "c6d8e0f2a4b6"
down_revision = "b9c1e3f5a7d2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("proposal_intake") as batch_op:
        batch_op.add_column(sa.Column("category", sa.String(), nullable=True))
        batch_op.add_column(sa.Column("executor_targets", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("proposal_intake") as batch_op:
        batch_op.drop_column("executor_targets")
        batch_op.drop_column("category")
