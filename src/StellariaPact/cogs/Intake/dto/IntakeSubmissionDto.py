from pydantic import BaseModel, Field


class IntakeSubmissionDto(BaseModel):
    """
    草案提交的数据传输对象
    """

    author_id: int = Field(..., description="提交者用户ID")
    """提交者用户ID"""

    guild_id: int = Field(..., description="服务器ID")
    """服务器ID"""

    title: str = Field(..., description="提案标题")
    """提案标题"""

    reason: str = Field(..., description="提案原因")
    """提案原因"""

    motion: str = Field(..., description="动议内容")
    """动议内容"""

    implementation: str = Field(..., description="实施方案")
    """实施方案"""

    executor: str = Field(..., max_length=100, description="执行人")
    """执行人"""

    category: str | None = None
    """提案分类"""

    executor_targets: str | None = None
    """执行人盖章名单（JSON）"""

    is_special: bool = False
    """是否为特殊提案草案"""
