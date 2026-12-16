from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

from StellariaPact.cogs.Intake.Cog import IntakeCog
from StellariaPact.cogs.Intake.IntakeLogic import IntakeLogic
from StellariaPact.cogs.Intake.listeners.IntakeEventListener import IntakeEventListenerCog
from StellariaPact.cogs.Intake.services.IntakeDiscordHelper import IntakeDiscordHelper
from StellariaPact.cogs.Intake.views.IntakeReviewView import IntakeReviewView
from StellariaPact.dto.ProposalIntakeDto import ProposalIntakeDto
from StellariaPact.models.OperationLog import OperationLog
from StellariaPact.models.ProposalIntake import ProposalIntake
from StellariaPact.share.auth.RoleGuard import RoleGuard
from StellariaPact.share.enums import IntakeStatus, LogOperationType


@pytest_asyncio.fixture
async def review():
    """准备已有一位管理同意的草案，使用真实数据库事务和模拟的 Discord 帖子。"""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(SQLModel.metadata.create_all)
    intake = ProposalIntake(
        id=1,
        guild_id=2,
        author_id=3,
        review_thread_id=4,
        title="测试提案",
        reason="原因",
        motion="动议",
        implementation="方案",
        executor="执行人",
        reviewer_id=10,
        reviewed_at=datetime.now(timezone.utc),
        review_comment="同意",
    )
    async with AsyncSession(engine, expire_on_commit=False) as session:
        session.add(intake)
        await session.commit()

    thread = Mock(spec=discord.Thread, id=4)
    starter = SimpleNamespace(created_at=datetime.now(timezone.utc), edit=AsyncMock())
    thread.fetch_message = AsyncMock(return_value=starter)
    thread.send = AsyncMock()
    bot = SimpleNamespace(
        db_handler=SimpleNamespace(get_session=lambda: AsyncSession(engine)),
        get_channel=Mock(return_value=thread),
        dispatch=Mock(),
    )
    logic = IntakeLogic(bot)
    logic.discord_helper.update_review_thread_tags = AsyncMock()
    logic.refresh_support_message = AsyncMock(return_value=False)
    interaction = Mock(spec=discord.Interaction, channel=thread, channel_id=4)
    interaction.user = SimpleNamespace(id=20, name="审核人", display_name="小林")
    interaction.response = Mock(spec=discord.InteractionResponse)
    interaction.followup = SimpleNamespace(send=AsyncMock())
    try:
        yield SimpleNamespace(
            bot=bot,
            logic=logic,
            starter=starter,
            thread=thread,
            interaction=interaction,
            dto=ProposalIntakeDto.model_validate(intake),
        )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("entry", ["button", "command"])
async def test_reject_and_refresh(review, entry):
    """从两种入口拒绝，首楼与审核记录均显示实际操作人，刷新不重复通知。"""
    interaction = review.interaction
    with patch.object(RoleGuard, "hasRoles", return_value=True):
        if entry == "button":
            await IntakeReviewView(review.bot).reject(interaction)
        else:
            await IntakeCog.reject_intake_command.callback(review, interaction)
    modal = interaction.response.send_modal.await_args.args[0]
    modal.review_comment = SimpleNamespace(value="与现行规则重复")
    await modal.on_submit(interaction)
    review.bot.dispatch.assert_called_once_with("intake_rejected", interaction, "与现行规则重复")
    listener = IntakeEventListenerCog(review.bot, review)
    await listener.on_intake_rejected(*review.bot.dispatch.call_args.args[1:])

    edit = review.starter.edit.await_args.kwargs
    notice = review.thread.send.await_args
    for content in (edit["content"], notice.args[0]):
        assert "审核拒绝\n👤 **操作人：** <@20>\n\n💬 **审核意见：**" in content
        assert "与现行规则重复" in content
        assert "<@10>" not in content
    assert edit["embed"] is notice.kwargs["embed"] is None
    assert edit["allowed_mentions"].to_dict() == {"parse": []}
    mentions = notice.kwargs["allowed_mentions"].to_dict()
    assert mentions["users"] == [3] and not mentions["parse"]

    # 刷新从已提交的日志恢复操作人。
    await IntakeCog.refresh_intake_display.callback(review, interaction)
    assert review.starter.edit.await_count == 2
    assert review.starter.edit.await_args.kwargs["content"] == edit["content"]
    review.thread.send.assert_awaited_once()


@pytest.mark.asyncio
async def test_refresh_uses_only_latest_rejection_for_this_intake(review):
    """过滤其他服务器、目标、类型和动作，自动关闭或历史缺失时不猜测操作人。"""
    dto = review.dto
    dto.status = IntakeStatus.REJECTED
    helper = review.logic.discord_helper
    async with review.bot.db_handler.get_session() as session:
        fields = dict(
            operator_name="测试",
            operator_display_name="测试",
            op_type=LogOperationType.INTAKE,
            guild_id=2,
            target_type="intake",
            target_id=1,
            action="reject",
        )
        for other in (
            {"guild_id": 9},
            {"target_id": 9},
            {"target_type": "proposal"},
            {"op_type": LogOperationType.PROPOSAL},
            {"action": "approve"},
        ):
            session.add(OperationLog(operator_id=99, **(fields | other)))
        await session.commit()
        for voting_message_id in (None, 5):
            dto.voting_message_id = voting_message_id
            await helper.update_review_thread_message(dto, view=None)
            assert "操作人" not in review.starter.edit.await_args.kwargs["content"]

        dto.voting_message_id = None
        for operator in (21, 22):
            session.add(OperationLog(operator_id=operator, **fields))
        await session.commit()
    await helper.update_review_thread_message(dto, view=None)
    assert "操作人：** <@22>" in review.starter.edit.await_args.kwargs["content"]
    review.thread.send.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status", [IntakeStatus.SUPPORT_COLLECTING, IntakeStatus.MODIFICATION_REQUIRED]
)
async def test_other_reviews_do_not_show_operator(review, status):
    """通过和要求修改的消息不展示操作人。"""
    review.dto.status = status
    await review.logic.discord_helper.update_review_thread_message(
        review.dto, view=None, notify_proposer=True
    )
    assert "操作人" not in review.starter.edit.await_args.kwargs["content"]
    assert "操作人" not in review.thread.send.await_args.args[0]


@pytest.mark.asyncio
async def test_maximum_comment_stays_in_one_message(review):
    """完整保留最长意见，长正文只截断正文部分。"""
    comment = "长" * 2000
    dto = await review.logic.reject_intake(4, 20, comment)
    dto.reason = "正文" * 1200
    await review.logic.discord_helper.update_review_thread_message(dto, view=None)
    edit = review.starter.edit.await_args.kwargs
    notice = review.thread.send.await_args
    for content, embed in (
        (edit["content"], edit["embed"]),
        (notice.args[0], notice.kwargs["embed"]),
    ):
        assert len(content) <= 2000
        assert "操作人：** <@20>" in content
        assert embed.description == comment
    review.thread.send.assert_awaited_once()


def test_embed_threshold_is_per_message():
    """同一意见可在首楼使用卡片、在审核记录中使用正文，恰好满额时仍用正文。"""
    render = IntakeDiscordHelper._format_review_message
    header = "审核拒绝"
    base, _ = render(header, "评", rejected_by_id=20, review_body="文" * 500)
    comment = "评" * (2001 - len(base))
    content, embed = render(header, comment, rejected_by_id=20, review_body="文" * 500)
    assert len(content) == 2000 and embed is None
    _, embed = render(header, comment, rejected_by_id=20, review_body="文" * 501)
    assert embed.description == comment
    notice, embed = render(header, comment, rejected_by_id=20, is_notice=True)
    assert comment in notice and embed is None
