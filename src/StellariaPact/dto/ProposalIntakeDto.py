from datetime import datetime

from StellariaPact.dto.IntakeExecutor import IntakeExecutor
from StellariaPact.share.BaseDto import BaseDto
from StellariaPact.share.enums import IntakeStatus


class ProposalIntakeDto(BaseDto):
    """
    提案草案的数据传输对象
    """

    id: int
    """主键ID"""

    guild_id: int
    """服务器ID"""

    author_id: int
    """提案提出者的用户ID"""

    title: str
    """标题"""

    reason: str
    """提案原因"""

    motion: str
    """议案动议"""

    implementation: str
    """执行方案"""

    executor: str
    """执行人"""

    category: str | None = None
    """提案分类；旧草案为空"""

    executors: list[IntakeExecutor] | None = None
    executor_revision: int = 0

    is_special: bool = False
    """是否为特殊提案草案"""

    status: IntakeStatus
    """审核状态，见 IntakeStatus。"""

    review_thread_id: int | None
    """审核贴ID"""

    discussion_thread_id: int | None
    """讨论帖ID"""

    voting_message_id: int | None
    """投票频道消息ID"""

    required_votes: int
    """需多少票才能正式发布"""

    reviewer_id: int | None
    """第一位审核人用户ID"""

    reviewed_at: datetime | None
    """第一位审核时间"""

    review_comment: str | None
    """第一位审核意见"""

    reviewer_id_2: int | None = None
    """第二位审核人用户ID"""

    reviewed_at_2: datetime | None = None
    """第二位审核时间"""

    review_comment_2: str | None = None
    """第二位审核意见"""

    reviewer_id_3: int | None = None
    """第三位审核人用户ID"""

    reviewed_at_3: datetime | None = None
    """第三位审核时间"""

    review_comment_3: str | None = None
    """第三位审核意见"""

    @property
    def executor_progress(self) -> str:
        if not self.executors:
            return self.executor
        completed = sum(bool(x.confirmed_by) for x in self.executors)
        rows = [f"已确认 {completed}/{len(self.executors)}"]
        return "\n".join(rows + [x.display() for x in self.executors])

    @property
    def review_count(self) -> int:
        """已记录的不同管理批准人数（仅用于审核进度）。"""
        return len({
            reviewer for reviewer in (self.reviewer_id, self.reviewer_id_2, self.reviewer_id_3)
            if reviewer is not None
        })
