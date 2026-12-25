from datetime import datetime
from typing import Optional

from sqlalchemy import Column
from sqlmodel import Field

from StellariaPact.models.BaseModel import BaseModel
from StellariaPact.share.database_types import JSON_TYPE, UTCDateTime
from StellariaPact.share.enums import IntakeStatus


class ProposalIntake(BaseModel, table=True):
    """
    提案预审核模型
    """

    __tablename__ = "proposal_intake"  # type: ignore

    guild_id: int = Field(index=True, description="服务器ID")
    """服务器ID"""
    author_id: int = Field(index=True, description="提案提出者的用户ID")
    """提案提出者的用户ID"""

    is_special: bool = Field(default=False, description="是否为特殊提案草案")
    """是否为特殊提案草案"""

    # 提案核心字段
    title: str = Field(description="标题")
    """标题"""
    reason: str = Field(description="提案原因")
    """提案原因"""
    motion: str = Field(description="议案动议")
    """议案动议"""
    implementation: str = Field(description="执行方案")
    """执行方案"""
    category: Optional[str] = Field(default=None, description="提案分类")
    """提案分类；旧草案为空。"""
    executor: str = Field(description="执行人")
    """供公示、讨论等既有流程展示的文本，不能作为确认凭据。"""

    executors: list[dict] | None = Field(default=None, sa_column=Column(JSON_TYPE, nullable=True))
    """预审执行人快照。旧提案保留空值，不能从旧文本推断身份。"""

    executor_revision: int = Field(default=0)
    """编辑版本，旧面板不得为新内容确认。"""

    status: int = Field(default=IntakeStatus.PENDING_REVIEW, index=True)
    """审核状态，见 IntakeStatus。"""

    review_thread_id: Optional[int] = Field(default=None, description="审核贴ID")
    """审核贴ID"""
    discussion_thread_id: Optional[int] = Field(default=None, description="讨论帖ID")
    """讨论帖ID"""
    voting_message_id: Optional[int] = Field(default=None, description="投票频道消息ID")
    """投票频道消息ID"""
    required_votes: int = Field(default=20, description="需多少票才能正式发布")
    """需多少票才能正式发布"""

    # 审核相关字段（三位管理审核）
    reviewer_id: Optional[int] = Field(default=None, description="第一位审核人用户ID")
    """第一位审核人用户ID"""
    reviewed_at: Optional[datetime] = Field(
        default=None, sa_type=UTCDateTime, description="第一位审核时间"
    )
    """第一位审核时间"""
    review_comment: Optional[str] = Field(default=None, description="第一位审核意见")
    """第一位审核意见"""

    reviewer_id_2: Optional[int] = Field(default=None, description="第二位审核人用户ID")
    """第二位审核人用户ID"""
    reviewed_at_2: Optional[datetime] = Field(
        default=None, sa_type=UTCDateTime, description="第二位审核时间"
    )
    """第二位审核时间"""
    review_comment_2: Optional[str] = Field(default=None, description="第二位审核意见")
    """第二位审核意见"""

    reviewer_id_3: Optional[int] = Field(default=None, description="第三位审核人用户ID")
    """第三位审核人用户ID"""
    reviewed_at_3: Optional[datetime] = Field(
        default=None, sa_type=UTCDateTime, description="第三位审核时间"
    )
    """第三位审核时间"""
    review_comment_3: Optional[str] = Field(default=None, description="第三位审核意见")
    """第三位审核意见"""
