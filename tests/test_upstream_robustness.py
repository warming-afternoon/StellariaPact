from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import SQLModel, select
from sqlmodel.ext.asyncio.session import AsyncSession

from StellariaPact.cogs.Punishment.listeners.PunishmentListener import PunishmentListener
from StellariaPact.cogs.Voting.VotingLogic import VotingLogic
from StellariaPact.models.UserActivity import UserActivity
from StellariaPact.models.VoteOption import VoteOption
from StellariaPact.models.VoteSession import VoteSession
from StellariaPact.share.enums import VoteOptionStatus


def build_bot(engine):
    """构造只依赖数据库的 Bot 替身。"""
    return SimpleNamespace(
        db_handler=SimpleNamespace(get_session=lambda: AsyncSession(engine)),
        dispatch=MagicMock(),
        user=None,
    )


@pytest.mark.asyncio
async def test_load_active_mutes_clears_expired_records():
    """启动加载缓存时应清空已过期的禁言时间戳。"""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(SQLModel.metadata.create_all)
    now = datetime.now(timezone.utc)
    async with AsyncSession(engine) as session:
        session.add(
            UserActivity(
                user_id=1,
                context_thread_id=10,
                validation=1,
                mute_end_time=now + timedelta(hours=1),
            )
        )
        session.add(
            UserActivity(
                user_id=2,
                context_thread_id=10,
                validation=1,
                mute_end_time=now - timedelta(hours=1),
            )
        )
        await session.commit()

    listener = PunishmentListener(build_bot(engine))
    try:
        await listener._load_active_mutes_into_cache()
    finally:
        listener.clear_expired_mutes.cancel()

    assert set(listener.active_mutes[10]) == {1}
    async with AsyncSession(engine) as session:
        rows = (await session.exec(select(UserActivity))).all()
        by_user = {row.user_id: row.mute_end_time for row in rows}
        assert by_user[1] is not None
        assert by_user[2] is None
    await engine.dispose()


@pytest.mark.asyncio
async def test_tally_and_close_session_closes_active_objections():
    """关闭投票会话时应同步关闭进行中的异议选项。"""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(SQLModel.metadata.create_all)
    async with AsyncSession(engine) as session:
        vote_session = VoteSession(
            guild_id=1,
            context_thread_id=100,
            context_message_id=200,
            total_choices=1,
            status=1,
        )
        session.add(vote_session)
        await session.flush()
        session_id = vote_session.id
        session.add(
            VoteOption(
                session_id=session_id,
                option_type=1,
                choice_index=1,
                choice_text="异议",
                creator_id=7,
                voting_status=VoteOptionStatus.ACTIVE,
            )
        )
        await session.commit()

    logic = VotingLogic(build_bot(engine))
    await logic.tally_and_close_session(SimpleNamespace(id=session_id, context_message_id=200))

    async with AsyncSession(engine) as session:
        option = (await session.exec(select(VoteOption))).one()
        assert option.voting_status == VoteOptionStatus.CLOSED
        stored_session = await session.get(VoteSession, session_id)
        assert stored_session is not None
        assert stored_session.status == 0
    await engine.dispose()
