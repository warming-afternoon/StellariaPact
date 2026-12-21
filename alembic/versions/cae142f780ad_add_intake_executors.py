"""提案预审执行人确认与部门设置。"""

import sqlalchemy as sa
from alembic import op

from StellariaPact.share.database_types import JSON_TYPE

revision = "cae142f780ad"
down_revision = "b9c1e3f5a7d2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "intake_department",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("role_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(40), nullable=False),
        sa.Column("confirm_role_id", sa.BigInteger(), nullable=False),
        sa.UniqueConstraint("guild_id", "role_id"),
        sa.UniqueConstraint("guild_id", "name"),
    )
    op.add_column("proposal_intake", sa.Column("executors", JSON_TYPE, nullable=True))
    op.add_column(
        "proposal_intake",
        sa.Column("executor_revision", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    # 旧版本无法识别新增状态。避免回退时把未确认的提案当作可批准提案。
    db = op.get_bind()
    if db.scalar(sa.text("SELECT count(*) FROM proposal_intake WHERE status IN (5, 6)")):
        raise RuntimeError("存在待执行人确认或已撤回的提案，请先备份并处理这些记录。")
    with op.batch_alter_table("proposal_intake") as batch:
        batch.drop_column("executor_revision")
        batch.drop_column("executors")
    op.drop_table("intake_department")
