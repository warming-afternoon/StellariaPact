from dataclasses import dataclass
from datetime import datetime

from .ThreadPunishmentHistoryDto import ThreadPunishmentHistoryDto


@dataclass(frozen=True, slots=True)
class PunishmentSnapshotDto:
    """记录管理员打开累计处罚窗口时看到的处罚状态。"""

    cumulative_count: int
    """有效累计次数。"""

    latest_id: int | None
    """最近的处罚记录 ID，无历史时为空。"""

    lifted_at: datetime | None
    """最近一条处罚的解除时间。"""

    @classmethod
    def from_history(cls, history: ThreadPunishmentHistoryDto) -> "PunishmentSnapshotDto":
        """仅保留提交时需要核对的字段。"""
        latest = history.latest
        return cls(
            cumulative_count=history.cumulative_count,
            latest_id=latest.id if latest else None,
            lifted_at=latest.lifted_at if latest else None,
        )
