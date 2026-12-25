import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

from StellariaPact.cogs.Intake.dto.IntakeSubmissionDto import IntakeSubmissionDto
from StellariaPact.cogs.Intake.ExecutorConfig import ExecutorConfig
from StellariaPact.cogs.Intake.IntakeModal import IntakeModal
from StellariaPact.cogs.Intake.services.IntakeDiscordHelper import IntakeDiscordHelper
from StellariaPact.cogs.Intake.services.IntakeDraftService import IntakeDraftService
from StellariaPact.cogs.Intake.services.IntakeExecutors import answer_executor
from StellariaPact.cogs.Intake.services.IntakeReviewService import IntakeReviewService
from StellariaPact.cogs.Intake.views.ExecutorPicker import ExecutorPicker
from StellariaPact.cogs.Intake.views.IntakeEditModal import IntakeEditModal
from StellariaPact.cogs.Intake.views.IntakeReviewView import IntakeReviewView
from StellariaPact.dto.ProposalIntakeDto import ProposalIntakeDto
from StellariaPact.models import IntakeDepartment
from StellariaPact.share import BusinessRuleError, DiscordUtils
from StellariaPact.share.enums import IntakeStatus
from StellariaPact.share.UnitOfWork import UnitOfWork


@pytest_asyncio.fixture
async def bot(tmp_path):
    # 独立 SQLite 文件，使用真实事务测试多个确认同时到达。
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'db.sqlite').as_posix()}")
    async with engine.begin() as connection:
        await connection.run_sync(SQLModel.metadata.create_all)
    handler = SimpleNamespace(get_session=lambda: AsyncSession(engine))
    bot = SimpleNamespace(db_handler=handler, config={"channels": {"intake_review": 8}})
    async with UnitOfWork(handler) as uow:
        uow.session.add_all(
            [
                IntakeDepartment(guild_id=7, role_id=30, confirm_role_id=31, name="技术组"),
                IntakeDepartment(guild_id=7, role_id=40, confirm_role_id=40, name="管理组"),
            ]
        )
    try:
        yield bot
    finally:
        await engine.dispose()


def draft(**kwargs):
    values = dict(
        author_id=10,
        guild_id=7,
        title="添加检索功能",
        reason="不便查找",
        motion="新增索引",
        implementation="制作并更新",
        user_ids=[10, 20],
        role_ids=[30],
    )
    return IntakeSubmissionDto(**{**values, **kwargs})


async def submit(bot, dto=None, tid=11, fail=False):
    forum = MagicMock(spec=discord.ForumChannel)
    forum.flags.require_tag = False
    forum.create_thread = AsyncMock(return_value=SimpleNamespace(thread=SimpleNamespace(id=tid)))
    if fail:
        forum.create_thread.side_effect = RuntimeError("论坛不可用")
    with patch.object(DiscordUtils, "fetch_channel", AsyncMock(return_value=forum)):
        result = await IntakeDraftService(bot).process_submit_intake(
            dto or draft(),
            IntakeDiscordHelper(bot),
            special_authorized=True,
        )
    kwargs = forum.create_thread.await_args.kwargs
    assert kwargs["view"].is_persistent()
    if result.status == IntakeStatus.PENDING_EXECUTORS:
        assert kwargs["name"].startswith("[待执行人确认]")
        assert not any(x.label == "✅ 批准" for x in kwargs["view"].children)
    return result


async def reply(bot, who=20, key="user:20", *, roles=(), revision=0, accept=True, **kwargs):
    params = dict(
        intake_id=1,
        thread_id=11,
        guild_id=7,
        actor_id=who,
        roles=set(roles),
        revision=revision,
        key=key,
        accept=accept,
    )
    async with UnitOfWork(bot.db_handler) as uow:
        return await answer_executor(uow, **{**params, **kwargs})


async def edit(bot, dto):
    helper = IntakeDiscordHelper(bot)
    helper.update_review_thread_message = AsyncMock()
    helper.update_review_thread_tags = AsyncMock()
    with patch.object(DiscordUtils, "fetch_thread", AsyncMock(return_value=None)):
        return await IntakeReviewService(bot, helper).edit_intake(1, dto)


@pytest.mark.asyncio
async def test_selection_and_real_review_gate(bot):
    row = await submit(bot)
    assert row.executor == "<@10>、<@20>、<@&30>"
    assert row.executors[0].confirmed_by == 10
    async with UnitOfWork(bot.db_handler) as uow:
        assert not await uow.intake.get_all_pending_intakes()
    with pytest.raises(ValueError):
        async with UnitOfWork(bot.db_handler) as uow:
            await uow.intake.record_approval(11, 100, "提前审批")
    for opts in [
        dict(who=21),
        dict(guild_id=8),
        dict(thread_id=22),
        dict(key="role:30", roles=[30]),
    ]:
        with pytest.raises(BusinessRuleError):
            await reply(bot, **opts)
    assert (await reply(bot)).status == IntakeStatus.PENDING_EXECUTORS
    with pytest.raises(BusinessRuleError):
        await reply(bot)
    ready = await reply(bot, 70, "role:30", roles=[31])
    assert ready.status == IntakeStatus.PENDING_REVIEW
    assert ready.executors[-1].confirmed_by == 70
    assert "代表确认" in ready.executor_progress
    assert ready.review_count == 0
    async with UnitOfWork(bot.db_handler) as uow:
        for reviewer in (101, 102, 103):
            approved, count = await uow.intake.record_approval(11, reviewer, "同意")
        assert count == 3 and approved.status == IntakeStatus.SUPPORT_COLLECTING
    with pytest.raises(BusinessRuleError):
        await edit(bot, draft())


@pytest.mark.asyncio
async def test_decline_edit_retry_and_withdraw(bot):
    await submit(bot)
    await reply(bot)
    rejected = await reply(bot, 70, "role:30", roles=[31], accept=False)
    assert rejected.status == IntakeStatus.MODIFICATION_REQUIRED
    assert rejected.executors[-1].declined_by == 70
    changed = await edit(bot, draft(role_ids=[40]))
    assert changed.executors[1].confirmed_by == 20
    assert changed.status == IntakeStatus.PENDING_EXECUTORS
    with pytest.raises(BusinessRuleError, match="已更新"):
        await reply(bot, 70, "role:40", roles=[40])
    await reply(bot, 70, "role:40", roles=[40], revision=1)
    async with UnitOfWork(bot.db_handler) as uow:
        await uow.intake.record_approval(11, 101, "同意")
    changed = await edit(
        bot, draft(role_ids=[40], implementation="改为长期维护", executor_revision=1)
    )
    assert changed.review_count == 0
    assert [x.confirmed_by for x in changed.executors] == [10, None, None]
    with pytest.raises(BusinessRuleError):
        await reply(bot, 20, "withdraw", revision=2)
    assert (await reply(bot, 10, "withdraw", revision=2)).status == IntakeStatus.WITHDRAWN
    with pytest.raises(BusinessRuleError):
        await reply(bot, revision=2)


@pytest.mark.asyncio
async def test_new_and_edit_have_no_free_text_executor(bot):
    row = await submit(bot)
    for modal in [IntakeModal(), IntakeModal(is_special=True), IntakeEditModal(bot, row)]:
        assert [i.label for i in modal.children] == ["标题", "原因", "动议", "方案"]
    async with UnitOfWork(bot.db_handler) as uow:
        view = ExecutorPicker(draft(), await uow.intake.departments(7))
        assert isinstance(view.user_picker, discord.ui.UserSelect)
        assert [o.value for o in view.role_picker.options] == ["30", "40"]
    assert {c.name for c in ExecutorConfig(bot).__cog_app_commands__} == {"添加", "移除", "列表"}
    assert IntakeReviewView(bot).is_persistent()
    assert all(x.custom_id for x in IntakeReviewView(bot, row).children)


@pytest.mark.asyncio
async def test_no_forged_roles_or_stale_signer(bot):
    for ids in ([], [999]):
        with pytest.raises(BusinessRuleError):
            await submit(bot, draft(user_ids=[], role_ids=ids))
    await submit(bot, draft(user_ids=[], role_ids=[30]))
    async with UnitOfWork(bot.db_handler) as uow:
        dep = (await uow.intake.departments(7))[0]
        dep.confirm_role_id = 32
    with pytest.raises(BusinessRuleError, match="配置已变更"):
        await reply(bot, 70, "role:30", roles=[31])
    await edit(bot, draft(user_ids=[], role_ids=[30]))
    assert (await reply(bot, 70, "role:30", roles=[32], revision=1)).status == (
        IntakeStatus.PENDING_REVIEW
    )


@pytest.mark.asyncio
async def test_concurrent_confirmations_and_full_queue(bot):
    await submit(bot)
    with pytest.raises(BusinessRuleError, match="已有"):
        await submit(bot, tid=12)
    results = await asyncio.gather(reply(bot), reply(bot, 70, "role:30", roles=[31]))
    assert {r.status for r in results} == {
        IntakeStatus.PENDING_EXECUTORS,
        IntakeStatus.PENDING_REVIEW,
    }
    for user in range(101, 105):
        await submit(bot, draft(author_id=user, user_ids=[user], role_ids=[]), tid=user)
    waiting = await submit(bot, draft(user_ids=[20], role_ids=[]), tid=15)
    with pytest.raises(BusinessRuleError, match="名额已满"):
        await reply(bot, intake_id=waiting.id, thread_id=15)
    async with UnitOfWork(bot.db_handler) as uow:
        last = await uow.intake.get_intake_by_id(waiting.id)
        assert ProposalIntakeDto.model_validate(last).executors[0].confirmed_by is None
        assert len(await uow.intake.get_all_pending_intakes()) == 5
    special = await submit(bot, draft(is_special=True, user_ids=[10], role_ids=[]), tid=30)
    assert special.status == IntakeStatus.PENDING_REVIEW


@pytest.mark.asyncio
async def test_failed_forum_does_not_consume_slot(bot):
    with pytest.raises(RuntimeError, match="论坛不可用"):
        await submit(bot, fail=True)
    assert (await submit(bot)).status == IntakeStatus.PENDING_EXECUTORS


@pytest.mark.asyncio
async def test_restarted_buttons_confirm_and_refresh_same_thread(bot):
    await submit(bot, draft(user_ids=[], role_ids=[30]))
    helper = IntakeDiscordHelper(bot)
    bot.get_cog = lambda name: SimpleNamespace(logic=SimpleNamespace(discord_helper=helper))
    panel = IntakeReviewView(bot)
    actor = MagicMock(spec=discord.Member)
    actor.id, actor.name, actor.display_name = 200, "worker", "代表"
    actor.roles = [SimpleNamespace(id=31)]
    role = SimpleNamespace(id=30, name="技术组")
    actor.guild.get_role.return_value = role
    interaction = SimpleNamespace(
        user=actor,
        channel_id=11,
        guild_id=7,
        response=AsyncMock(),
        followup=AsyncMock(),
        edit_original_response=AsyncMock(),
    )
    await panel.confirm(interaction)
    confirm = interaction.followup.send.await_args.kwargs["view"].children[0]
    assert "技术组" in confirm.label
    thread = MagicMock(spec=discord.Thread)
    thread.id = 11
    thread.name = "[待执行人确认] 添加检索功能"
    thread.parent = MagicMock(spec=discord.ForumChannel)
    thread.applied_tags = []
    thread.fetch_message = AsyncMock()
    message = thread.fetch_message.return_value
    message.created_at = discord.utils.utcnow()
    with patch.object(DiscordUtils, "fetch_thread", AsyncMock(return_value=thread)):
        await confirm.callback(interaction)
    thread.fetch_message.assert_awaited_once_with(11)
    assert thread.edit.await_args.kwargs["name"].startswith("[待审核]")
    updated = message.edit.await_args.kwargs
    assert "✅ 批准" in [b.label for b in updated["view"].children]
    assert "已确认 1/1" in updated["embed"].fields[-1].value
    assert "<@200>" in updated["embed"].fields[-1].value


@pytest.mark.asyncio
async def test_department_command_and_role_fallback(bot):
    config = ExecutorConfig(bot)
    interaction = SimpleNamespace(
        guild_id=7,
        user=SimpleNamespace(id=51, name="admin", display_name="管理"),
        response=AsyncMock(),
        followup=AsyncMock(),
    )
    role = MagicMock(id=61)
    role.guild.id = 7
    role.is_default.return_value = False
    await config.configure(interaction, role, "赛事组", role)
    async with UnitOfWork(bot.db_handler) as uow:
        entries = await uow.intake.departments(7)
        assert entries[-1].confirm_role_id == 61
        assert not await uow.intake.departments(8)
    signer = MagicMock(id=62)
    signer.guild.id = 7
    signer.is_default.return_value = False
    await config.configure(interaction, role, "赛事组", signer)
    await submit(bot, draft(user_ids=[], role_ids=[61]))
    with pytest.raises(BusinessRuleError):
        await reply(bot, 100, "role:61", roles=[61])
    result = await reply(bot, 100, "role:61", roles=[62])
    assert result.status == IntakeStatus.PENDING_REVIEW
    await config.configure(interaction, role, None, None)
    async with UnitOfWork(bot.db_handler) as uow:
        assert len(await uow.intake.departments(7)) == 2


@pytest.mark.asyncio
async def test_slow_display_update_cannot_overwrite_last_confirmation(bot):
    await submit(bot)
    await reply(bot)
    helper = IntakeDiscordHelper(bot)
    started = asyncio.Event()
    displayed = []

    async def delayed(dto, view):
        if dto.status == IntakeStatus.PENDING_EXECUTORS:
            started.set()
            await asyncio.sleep(0.1)
        displayed.append(dto.status)

    helper.update_review_thread_message = delayed
    helper.update_review_thread_tags = AsyncMock()
    first = asyncio.create_task(helper.refresh_executors(1))
    await asyncio.wait_for(started.wait(), timeout=5)
    await reply(bot, 70, "role:30", roles=[31])
    await asyncio.gather(first, helper.refresh_executors(1))
    assert displayed == [IntakeStatus.PENDING_EXECUTORS, IntakeStatus.PENDING_REVIEW]


@pytest.mark.asyncio
async def test_picker_routes_new_and_edit_to_different_events(bot):
    async with UnitOfWork(bot.db_handler) as uow:
        departments = await uow.intake.departments(7)
        new = ExecutorPicker(draft(category="活动和赛事"), departments)
        edit_view = ExecutorPicker(draft(category="活动和赛事"), departments, intake_id=99)
    for view, event in [(new, "intake_submitted"), (edit_view, "intake_edited")]:
        interaction = MagicMock(user=SimpleNamespace(id=10), guild_id=7)
        interaction.response = AsyncMock()
        assert await view.interaction_check(interaction)
        with patch("StellariaPact.share.auth.RoleGuard.RoleGuard.hasRoles", return_value=True):
            await view.submit.callback(interaction)
        sent = interaction.client.dispatch.call_args.args
        assert sent[0] == event and sent[-1] is view.dto
        assert sent[-1].user_ids == [10, 20] and sent[-1].role_ids == [30]
        assert not await view.interaction_check(interaction)


def test_preserve_old_intake_on_upgrade_and_downgrade(tmp_path):
    root = Path(__file__).resolve().parents[1]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    url = f"sqlite:///{(tmp_path / 'migration.db').as_posix()}"
    config.set_main_option("sqlalchemy.url", url)
    engine = create_engine(url)
    with engine.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE proposal_intake "
                "(id INTEGER PRIMARY KEY, executor TEXT, status INTEGER)"
            )
        )
        connection.execute(text("INSERT INTO proposal_intake VALUES (1, '旧执行人', 0)"))
    command.stamp(config, "b9c1e3f5a7d2")
    command.upgrade(config, "cae142f780ad")
    with engine.connect() as connection:
        assert connection.execute(
            text("SELECT executor, executors, executor_revision FROM proposal_intake")
        ).one() == ("旧执行人", None, 0)
        assert inspect(connection).has_table("intake_department")
    command.downgrade(config, "b9c1e3f5a7d2")
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT executor FROM proposal_intake")) == "旧执行人"
        assert not inspect(connection).has_table("intake_department")
    engine.dispose()
