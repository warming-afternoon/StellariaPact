"""执行人盖章与提案分类。"""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

from StellariaPact.cogs.Intake import ExecutorTargets as ET
from StellariaPact.cogs.Intake.IntakeLogic import IntakeLogic
from StellariaPact.cogs.Intake.views.ExecutorConfirmView import ExecutorConfirmView
from StellariaPact.cogs.Intake.views.IntakeReviewView import IntakeReviewView
from StellariaPact.dto.ProposalIntakeDto import ProposalIntakeDto
from StellariaPact.models.ProposalIntake import ProposalIntake
from StellariaPact.share import BusinessRuleError
from StellariaPact.share.auth.RoleGuard import RoleGuard
from StellariaPact.share.ProposalContentFormatter import ProposalContentFormatter

AUTHOR, BOB, ROLE = 3, 30, 500


def test_build_targets_author_auto_confirmed_and_default():
    t = ET.build_targets(AUTHOR, [AUTHOR, BOB, BOB], [ROLE])
    assert [(x["type"], x["id"], x["status"]) for x in t] == [
        ("user", AUTHOR, ET.CONFIRMED),
        ("user", BOB, ET.PENDING),
        ("role", ROLE, ET.PENDING),
    ]
    # 都不选：提案人本人执行，直接算确认
    only = ET.build_targets(AUTHOR, [], [])
    assert only == [{"type": "user", "id": AUTHOR, "status": ET.CONFIRMED, "by": AUTHOR}]
    assert ET.all_confirmed(only)


def test_respond_user_and_role_and_roundtrip():
    t = ET.loads(ET.dumps(ET.build_targets(AUTHOR, [BOB], [ROLE])))
    assert ET.respond(t, 999, [], True) == []  # 不是执行人
    assert len(ET.respond(t, BOB, [], True)) == 1
    assert not ET.all_confirmed(t)
    changed = ET.respond(t, 777, [ROLE, 1], True)  # 身份组成员代表确认
    assert changed and changed[0]["by"] == 777
    assert ET.all_confirmed(t)
    ET.respond(t, BOB, [], False)  # 反悔
    assert not ET.all_confirmed(t)
    assert "❌ 已拒绝" in ET.panel_text(t, AUTHOR) and "修改执行人" in ET.panel_text(t, AUTHOR)


def test_replace_keeps_confirmed_resets_rejected():
    old = ET.build_targets(AUTHOR, [BOB, 31], [])
    ET.respond(old, BOB, [], True)
    ET.respond(old, 31, [], False)
    new = ET.replace_targets(old, AUTHOR, [BOB, 31, 32], [])
    st = {x["id"]: x["status"] for x in new}
    assert st == {BOB: ET.CONFIRMED, 31: ET.PENDING, 32: ET.PENDING}


def test_legacy_and_bad_json_need_no_signoff():
    assert ET.loads(None) is None and ET.loads("") is None and ET.loads("not json") is None
    assert ET.all_confirmed(None)
    assert ET.loads('[{"type":"x","id":1},{"type":"role","id":"2","status":"??"}]') == [
        {"type": "role", "id": 2, "status": ET.PENDING, "by": None}
    ]


def test_categories_from_config():
    assert ET.categories_from_config(None) == list(ET.DEFAULT_CATEGORIES)
    assert ET.categories_from_config({"intake_categories": [" A ", "", "B"]}) == ["A", "B"]
    assert ET.categories_from_config({"intake_categories": "bad"}) == list(ET.DEFAULT_CATEGORIES)


def test_review_body_shows_category():
    dto = SimpleNamespace(
        is_special=False, category="活动和赛事", author_id=AUTHOR, id=1, title="t",
        reason="r", motion="m", implementation="i", executor="e",
    )
    assert "🗂️ **分类：** 活动和赛事" in ProposalContentFormatter.format_review_body(dto, 0)
    dto.category = None
    assert "分类" not in ProposalContentFormatter.format_review_body(dto, 0)


@pytest_asyncio.fixture
async def env():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(SQLModel.metadata.create_all)
    intake = ProposalIntake(
        id=1, guild_id=2, author_id=AUTHOR, review_thread_id=4, title="测试提案",
        reason="原因", motion="动议", implementation="方案", executor="bot 组",
        category="bot 和工具功能",
        executor_targets=ET.dumps(ET.build_targets(AUTHOR, [BOB], [ROLE])),
    )
    async with AsyncSession(engine, expire_on_commit=False) as session:
        session.add(intake)
        await session.commit()
    thread = Mock(spec=discord.Thread, id=4)
    thread.send = AsyncMock()
    starter = SimpleNamespace(created_at=datetime.now(timezone.utc), edit=AsyncMock())
    thread.fetch_message = AsyncMock(return_value=starter)
    bot = SimpleNamespace(
        db_handler=SimpleNamespace(get_session=lambda: AsyncSession(engine)),
        get_channel=Mock(return_value=thread),
        dispatch=Mock(),
    )

    def make_interaction(uid, roles=()):
        i = Mock(spec=discord.Interaction, channel=thread, channel_id=4)
        i.user = SimpleNamespace(
            id=uid, name=f"u{uid}", display_name=f"u{uid}",
            roles=[SimpleNamespace(id=r) for r in roles],
        )
        i.response = Mock(spec=discord.InteractionResponse)
        i.response.send_message = AsyncMock()
        i.response.edit_message = AsyncMock()
        i.message = None
        return i

    try:
        yield SimpleNamespace(engine=engine, bot=bot, thread=thread, make=make_interaction)
    finally:
        await engine.dispose()


async def _targets(env):
    async with AsyncSession(env.engine) as s:
        row = await s.get(ProposalIntake, 1)
        return ET.loads(row.executor_targets)


@pytest.mark.asyncio
async def test_signoff_flow_gates_approval(env):
    logic = IntakeLogic(env.bot)
    # 执行人没确认：服务层拒绝批准
    with pytest.raises(BusinessRuleError):
        await logic.approve_intake(4, 20, "同意")
    # 审核按钮也先挡住，不弹审核表单
    i = env.make(20)
    with patch.object(RoleGuard, "hasRoles", return_value=True):
        await IntakeReviewView(env.bot).approve(i)
    assert "执行人还没有全部确认" in i.response.send_message.await_args.args[0]
    i.response.send_modal.assert_not_called()

    view = ExecutorConfirmView(env.bot)
    stranger = env.make(999)
    await view.confirm(stranger)
    assert "不是这份草案列出的执行人" in stranger.response.send_message.await_args.args[0]

    await view.confirm(env.make(BOB))
    member = env.make(777, roles=[ROLE])
    await view.confirm(member)
    assert ET.all_confirmed(await _targets(env))
    panel = member.response.edit_message.await_args.kwargs["content"]
    assert "全部执行人已确认" in panel
    assert "执行人已全部确认" in env.thread.send.await_args.args[0]

    # 全部确认后可以批准（第一位管理）
    dto, done = await logic.approve_intake(4, 20, "同意")
    assert isinstance(dto, ProposalIntakeDto) and not done and dto.review_count == 1


@pytest.mark.asyncio
async def test_reject_notifies_author(env):
    await ExecutorConfirmView(env.bot).reject(env.make(BOB))
    t = await _targets(env)
    assert [x["status"] for x in t if x["id"] == BOB] == [ET.REJECTED]
    msg = env.thread.send.await_args
    assert "拒绝承担" in msg.args[0] and f"<@{AUTHOR}>" in msg.args[0]
