from typing import Literal

from pydantic import BaseModel, ConfigDict


class IntakeExecutor(BaseModel):
    """每个执行目标一份独立回执，个人按用户 ID，部门按确认身份组授权。"""

    model_config = ConfigDict(frozen=True)

    kind: Literal["user", "role"]
    target_id: int
    confirm_role_id: int | None = None
    confirmed_by: int | None = None
    declined_by: int | None = None

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.target_id}"

    @property
    def mention(self) -> str:
        return f"<@{'&' if self.kind == 'role' else ''}{self.target_id}>"

    def can_answer(self, member_id: int, roles: set[int]) -> bool:
        if self.confirmed_by or self.declined_by:
            return False
        if self.kind == "user":
            return self.target_id == member_id
        return self.confirm_role_id in roles

    def display(self) -> str:
        if self.confirmed_by:
            suffix = f"（<@{self.confirmed_by}> 代表确认）" if self.kind == "role" else ""
            return f"✅ {self.mention}{suffix}"
        if self.declined_by:
            return f"❌ {self.mention}（<@{self.declined_by}> 拒绝执行）"
        if self.kind == "role" and self.confirm_role_id != self.target_id:
            return f"⏳ {self.mention}（由 <@&{self.confirm_role_id}> 确认）"
        return f"⏳ {self.mention}"
