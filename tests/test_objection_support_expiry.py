from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

from StellariaPact.models.ConfirmationSession import ConfirmationSession
from StellariaPact.repository.ConfirmationSessionRepository import (
    ConfirmationSessionRepository,
)


@pytest.mark.asyncio
async def test_get_expired_pending_objection_support():
    """只返回超过 3 天且仍在待附议状态的会话。"""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(SQLModel.metadata.create_all)

    async with AsyncSession(engine) as session:
        old = ConfirmationSession(
            context="objection_support",
            target_id=100,
            status=0,
            required_roles=[],
            confirmed_parties={"发起人": 7},
            created_at=datetime.now(timezone.utc) - timedelta(days=4),
        )
        fresh = ConfirmationSession(
            context="objection_support",
            target_id=200,
            status=0,
            required_roles=[],
            confirmed_parties={"发起人": 8},
            created_at=datetime.now(timezone.utc),
        )
        session.add_all([old, fresh])
        await session.flush()
        old_id = old.id
        await session.commit()

        cutoff = datetime.now(timezone.utc) - timedelta(days=3)
        rows = await ConfirmationSessionRepository(session).get_expired_pending_objection_support(
            cutoff
        )
        assert [row.id for row in rows] == [old_id]
