from enum import IntEnum


class IntakeStatus(IntEnum):
    """议案准入状态枚举"""

    PENDING_REVIEW = 0
    """待审核"""

    SUPPORT_COLLECTING = 1
    """支持票收集中(已通过)"""

    APPROVED = 2
    """已发布"""

    REJECTED = 3
    """已拒绝"""

    MODIFICATION_REQUIRED = 4
    """需修改"""

    PENDING_EXECUTORS = 5
    """待执行人确认"""

    WITHDRAWN = 6
    """已撤回（区别于审核否决）"""
