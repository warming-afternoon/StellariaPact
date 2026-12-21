from sqlalchemy import UniqueConstraint
from sqlmodel import Field

from StellariaPact.models.BaseModel import BaseModel


class IntakeDepartment(BaseModel, table=True):
    """允许作为执行人的部门和有权代表该部门确认的身份组。"""

    __tablename__ = "intake_department"
    __table_args__ = (
        UniqueConstraint("guild_id", "role_id"),
        UniqueConstraint("guild_id", "name"),
    )

    guild_id: int
    role_id: int
    name: str = Field(max_length=40)
    confirm_role_id: int
