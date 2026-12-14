import logging
from datetime import datetime
from typing import Optional, Sequence

from sqlalchemy import update
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from StellariaPact.models.ConfirmationSession import ConfirmationSession
from StellariaPact.models.Proposal import Proposal
from StellariaPact.qo.confirmation_session import CreateConfirmationSessionQo
from StellariaPact.share.enums.ConfirmationStatus import ConfirmationStatus

logger = logging.getLogger(__name__)


class ConfirmationSessionRepository:
    """
    处理确认会话相关数据库操作。
    """

    def __init__(self, session: AsyncSession):
        self.session = session

    async def create_confirmation_session(
        self, qo: CreateConfirmationSessionQo
    ) -> ConfirmationSession:
        """
        创建一个新的确认会话，并将发起者自动记录为第一个确认人。
        返回创建的 ConfirmationSession ORM 对象。
        """
        confirmed_parties = {}
        # 查找发起者拥有的、且此会话需要的第一个角色，并将其设为默认确认
        for role_key in qo.initiator_role_keys:
            if role_key in qo.required_roles:
                confirmed_parties[role_key] = qo.initiator_id
                break  # 只确认一个角色

        session = ConfirmationSession(
            context=qo.context,
            target_id=qo.target_id,
            message_id=qo.message_id,
            required_roles=qo.required_roles,
            confirmed_parties=confirmed_parties,
            reason=qo.reason,
            payload=qo.payload,
        )
        self.session.add(session)
        await self.session.flush()
        await self.session.refresh(session)

        assert session.id is not None, "Session ID should not be None after flush"
        logger.debug(f"创建确认会话 {session.id}，上下文: {qo.context}")
        return session

    async def update_confirmation_session_message_id(self, session_id: int, message_id: int):
        """
        更新确认会话的消息ID。
        """
        statement = (
            update(ConfirmationSession)
            .where(ConfirmationSession.id == session_id)  # type: ignore
            .values(message_id=message_id)
        )
        await self.session.exec(statement)  # type: ignore
        logger.debug(f"更新确认会话 {session_id} 的消息ID为 {message_id}")

    async def get_confirmation_session_by_message_id(
        self, message_id: int
    ) -> Optional[ConfirmationSession]:
        """
        根据消息ID获取确认会话。
        """
        statement = select(ConfirmationSession).where(ConfirmationSession.message_id == message_id)
        result = await self.session.exec(statement)
        return result.one_or_none()

    async def get_confirmation_session_by_id(
        self, session_id: int
    ) -> Optional[ConfirmationSession]:
        """按主键获取确认会话。"""
        return await self.session.get(ConfirmationSession, session_id)

    async def get_pending_objection_support_session(
        self, target_message_id: int
    ) -> Optional[ConfirmationSession]:
        """
        获取指定投票面板上仍在征集附议的异议会话。
        """
        statement = select(ConfirmationSession).where(
            ConfirmationSession.context == "objection_support",  # type: ignore[arg-type]
            ConfirmationSession.target_id == target_message_id,  # type: ignore[arg-type]
            ConfirmationSession.status == ConfirmationStatus.PENDING,  # type: ignore[arg-type]
        )
        return (await self.session.exec(statement)).one_or_none()

    async def migrate_pending_objection_support_target(
        self, old_target_id: int, new_target_id: int
    ) -> int:
        """把待附议会话从旧面板消息迁移到新面板消息。"""
        statement = (
            update(ConfirmationSession)
            .where(
                ConfirmationSession.context == "objection_support",  # type: ignore[arg-type]
                ConfirmationSession.target_id == old_target_id,  # type: ignore[arg-type]
                ConfirmationSession.status == ConfirmationStatus.PENDING,  # type: ignore[arg-type]
            )
            .values(target_id=new_target_id)
        )
        result = await self.session.exec(statement)  # type: ignore[arg-type]
        return result.rowcount or 0

    async def get_expired_pending_objection_support(
        self, cutoff: datetime
    ) -> Sequence[ConfirmationSession]:
        """获取超过截止时间仍在征集附议的异议会话。"""
        statement = select(ConfirmationSession).where(
            ConfirmationSession.context == "objection_support",  # type: ignore[arg-type]
            ConfirmationSession.status == ConfirmationStatus.PENDING,  # type: ignore[arg-type]
            ConfirmationSession.created_at <= cutoff,  # type: ignore[arg-type]
        )
        return (await self.session.exec(statement)).all()

    async def invalidate_rediscuss_consents(
        self,
        thread_ids: set[int],
        *,
        ended_option_ids: set[int] | None = None,
        replaced_by: int | None = None,
    ) -> dict[int, list[int]]:
        """作废匹配的整次发起人征询，按帖子返回待清理的公开面板。"""
        if not thread_ids or (replaced_by is None and not ended_option_ids):
            return {}

        pending = (
            ConfirmationSession.context == "proposal_rediscuss",
            ConfirmationSession.status == ConfirmationStatus.PENDING,
        )
        threads = Proposal.discussion_thread_id.in_(thread_ids)  # type: ignore[attr-defined]
        if replaced_by is not None:
            # 先取得 SQLite 写锁，再读取票数并创建替代请求，与答复和结算串行。
            proposal_ids = select(Proposal.id).where(threads)
            await self.session.exec(
                update(ConfirmationSession)
                .where(*pending, ConfirmationSession.target_id.in_(proposal_ids))
                .values(status=ConfirmationStatus.PENDING)
            )

        # 结束异议的调用方已在当前事务内写入关闭或删除状态。
        statement = (
            select(ConfirmationSession, Proposal.discussion_thread_id)
            .join(Proposal, Proposal.id == ConfirmationSession.target_id)
            .where(*pending, threads)
        )
        ended_keys = {str(option_id) for option_id in ended_option_ids or ()}
        panels: dict[int, list[int]] = {}
        for session, thread_id in (await self.session.exec(statement)).all():
            payload = session.payload or {}
            consents = payload.get("objection_consents")
            # 普通提案组双重确认不参与替换，也不因某条异议结束而失效。
            if not consents or (replaced_by is None and ended_keys.isdisjoint(consents)):
                continue
            session.status = ConfirmationStatus.CANCELED
            session.canceler_id = replaced_by
            session.payload = {**payload, "rediscuss_stale": True}
            if message_ids := payload.get("message_ids"):
                panels.setdefault(thread_id, []).extend(message_ids.values())

        # 先释放待确认请求的唯一索引，再由调用方在同一事务中创建新请求。
        await self.session.flush()
        return panels

    async def lock_pending_rediscuss_session(self, session_id: int) -> ConfirmationSession | None:
        """先取得写锁，再读取同一重新讨论请求，串行处理多个面板的答复。"""
        statement = (
            update(ConfirmationSession)
            .where(
                ConfirmationSession.id == session_id,  # type: ignore
                ConfirmationSession.context == "proposal_rediscuss",
                ConfirmationSession.status == ConfirmationStatus.PENDING,
            )
            .values(status=ConfirmationStatus.PENDING)
            .returning(ConfirmationSession)
        )
        result = await self.session.exec(statement)
        return result.scalar_one_or_none()

    async def add_confirmation(
        self, session: ConfirmationSession, role: str, user_id: int
    ) -> ConfirmationSession:
        """
        向确认会话添加一个确认方。
        """
        # 确保 confirmed_parties 是一个可修改的字典
        if session.confirmed_parties is None:
            session.confirmed_parties = {}

        # 创建副本以触发 SQLAlchemy 的变更检测
        new_confirmed_parties = session.confirmed_parties.copy()
        new_confirmed_parties[role] = user_id
        session.confirmed_parties = new_confirmed_parties

        # 检查是否所有角色都已确认
        if set(session.required_roles) == set(session.confirmed_parties.keys()):
            session.status = ConfirmationStatus.COMPLETED

        self.session.add(session)
        await self.session.flush()
        logger.debug(f"用户 {user_id} 确认了角色 {role}，会话 {session.id}")
        return session

    async def cancel_confirmation_session(
        self, session: ConfirmationSession, user_id: int
    ) -> ConfirmationSession:
        """
        取消一个确认会话。
        """
        session.status = ConfirmationStatus.CANCELED
        session.canceler_id = user_id
        self.session.add(session)
        await self.session.flush()
        logger.debug(f"用户 {user_id} 取消了确认会话 {session.id}")
        return session

    async def create_objection_support_session(
        self, target_message_id: int, creator_id: int, reason: str
    ) -> ConfirmationSession:
        """
        专门为异议支持（附议）创建一个确认会话
        """
        parties = {"发起人": creator_id}
        confirmation_session = ConfirmationSession(
            context="objection_support",
            target_id=target_message_id,  # 绑定主投票面板的 message_id
            message_id=None,  # 稍后在发送消息后更新
            status=ConfirmationStatus.PENDING,
            required_roles=[],  # 动态身份组校验将在 Logic 层完成
            confirmed_parties=parties,
            reason=reason,
        )
        self.session.add(confirmation_session)
        await self.session.flush()
        await self.session.refresh(confirmation_session)

        return confirmation_session

    async def add_objection_supporter(
        self, session: ConfirmationSession, user_id: int
    ) -> ConfirmationSession:
        """
        向异议支持会话中添加一名支持者，自动分配键名（如 "支持者 1"）
        """
        # 确保字典可修改
        parties = session.confirmed_parties.copy() if session.confirmed_parties else {}

        # 计算当前的支持者序号
        supporter_count = len([k for k in parties.keys() if k.startswith("支持者")])
        new_key = f"支持者 {supporter_count + 1}"

        parties[new_key] = user_id
        session.confirmed_parties = parties

        # 满足 3 人（发起人 + 2 名支持者）则自动变更为完成状态
        if len(parties) >= 3:
            session.status = ConfirmationStatus.COMPLETED

        self.session.add(session)
        return session

    async def cancel_objection_support(
        self, session: ConfirmationSession
    ) -> ConfirmationSession:
        """因逾期撤销异议支持"""
        session.status = ConfirmationStatus.CANCELED
        self.session.add(session)
        return session

    async def remove_objection_supporter(
        self, session: ConfirmationSession, user_id: int
    ) -> ConfirmationSession:
        """
        从异议支持会话中移除一名支持者，并重新排列支持者序号。
        """
        if not session.confirmed_parties:
            return session

        parties = session.confirmed_parties.copy()

        # 找到该 user_id 对应的键（不能是发起人）
        keys_to_remove = [k for k, v in parties.items() if v == user_id and k != "发起人"]
        if not keys_to_remove:
            return session

        for k in keys_to_remove:
            del parties[k]

        # 整理剩下的支持者序号
        new_parties = {}
        supporter_idx = 1
        for k, v in parties.items():
            if k == "发起人":
                new_parties[k] = v
            else:
                new_parties[f"支持者 {supporter_idx}"] = v
                supporter_idx += 1

        session.confirmed_parties = new_parties
        self.session.add(session)
        return session
