from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING

import discord

from StellariaPact.cogs.Intake.services.IntakeExecutors import (
    assign_executors,
    check_capacity,
    executor_text,
    intake_status,
)
from StellariaPact.cogs.Intake.views.IntakeEmbedBuilder import IntakeEmbedBuilder
from StellariaPact.cogs.Intake.views.IntakeReviewView import IntakeReviewView
from StellariaPact.dto.ProposalIntakeDto import ProposalIntakeDto
from StellariaPact.models.ProposalIntake import ProposalIntake
from StellariaPact.share import BusinessRuleError, DiscordUtils, StringUtils
from StellariaPact.share.enums import IntakeStatus
from StellariaPact.share.enums.LogOperationType import LogOperationType
from StellariaPact.share.UnitOfWork import UnitOfWork

if TYPE_CHECKING:
    from StellariaPact.cogs.Intake.dto.IntakeSubmissionDto import IntakeSubmissionDto
    from StellariaPact.cogs.Intake.services.IntakeDiscordHelper import IntakeDiscordHelper
    from StellariaPact.share.StellariaPactBot import StellariaPactBot

logger = logging.getLogger(__name__)


class IntakeDraftService:
    """负责草稿缓存、提交上限检查、草案初始创建。"""

    def __init__(self, bot: "StellariaPactBot"):
        self.bot = bot
        self._draft_cache: dict[int, tuple[float, "IntakeSubmissionDto"]] = {}

    # -------------------------
    # 草稿缓存管理
    # -------------------------

    def save_draft(self, user_id: int, dto: "IntakeSubmissionDto"):
        """保存用户草稿，记录当前时间戳。"""
        self._draft_cache[user_id] = (time.time(), dto)

    def get_draft(self, user_id: int) -> "IntakeSubmissionDto | None":
        """获取用户草稿，超过 30 分钟则自动清除。"""
        if user_id not in self._draft_cache:
            return None

        timestamp, dto = self._draft_cache[user_id]
        if time.time() - timestamp <= 1800:
            return dto

        del self._draft_cache[user_id]
        return None

    def clear_draft(self, user_id: int):
        """成功提交后清除草稿。"""
        self._draft_cache.pop(user_id, None)

    # -------------------------
    # 草案提交流程
    # -------------------------

    async def process_submit_intake(
        self,
        dto: "IntakeSubmissionDto",
        discord_helper: "IntakeDiscordHelper",
        operator_name: str = "",
        operator_display_name: str = "",
        *,
        special_authorized: bool = False,
    ) -> ProposalIntakeDto:
        """草案提交"""
        if dto.is_special and not special_authorized:
            raise BusinessRuleError("你没有权限提交特殊提案草案。")
        StringUtils.validate_proposal_title(dto.title)

        async with UnitOfWork(self.bot.db_handler) as uow:
            if await uow.global_proposal_punishment.is_proposal_violation_restricted(
                dto.author_id
            ):
                raise BusinessRuleError("你当前受到提案违规处罚，无法创建或提交提案草案。")

        max_retries = 3
        retry_delay = 0.8

        # 创建草案
        created_intake: ProposalIntake | None = None
        intake_dto: ProposalIntakeDto | None = None
        for attempt in range(max_retries):
            try:
                async with UnitOfWork(self.bot.db_handler) as uow:
                    targets = await assign_executors(uow, dto)
                    new_intake = ProposalIntake(
                        guild_id=dto.guild_id,
                        author_id=dto.author_id,
                        title=dto.title,
                        reason=dto.reason,
                        motion=dto.motion,
                        implementation=dto.implementation,
                        category=dto.category,
                        executor=executor_text(targets),
                        executors=[x.model_dump() for x in targets],
                        is_special=dto.is_special,
                        status=intake_status(targets),
                        required_votes=20,
                    )
                    created = await uow.intake.create_intake(new_intake)
                    await check_capacity(uow, created)
                    intake_dto = ProposalIntakeDto.model_validate(created)
                    created_intake = created

                    # 写入操作日志
                    await uow.operation_log.log_operation(
                        operator_id=dto.author_id,
                        operator_name=operator_name,
                        operator_display_name=operator_display_name,
                        op_type=LogOperationType.INTAKE,
                        action="submit",
                        target_type="intake",
                        target_id=intake_dto.id,
                        guild_id=dto.guild_id,
                        detail=(
                            f"{'特殊提案草案；' if dto.is_special else ''}标题: {dto.title[:50]}"
                        ),
                    )

                    await uow.commit()
                    break
            except Exception as e:
                if "database is locked" in str(e).lower() and attempt < max_retries - 1:
                    logger.warning(f"草案提交遇到数据库锁，正在重试 ({attempt + 1}/{max_retries})")
                    await asyncio.sleep(retry_delay)
                    continue
                raise

        if created_intake is None or intake_dto is None:
            raise RuntimeError("草案提交失败：未能创建草案记录。")

        try:
            # 创建审核帖
            channels_config = self.bot.config.get("channels", {})
            review_forum_id = channels_config.get("intake_review")
            if not review_forum_id:
                logger.error("配置中未找到 'intake_review' 频道ID。")
                raise ValueError("审核频道未配置。")

            review_forum = await DiscordUtils.fetch_channel(self.bot, review_forum_id)
            if not isinstance(review_forum, discord.ForumChannel):
                logger.error(f"ID为 {review_forum_id} 的频道不是论坛频道。")
                raise TypeError("审核频道类型不正确。")

            content = IntakeEmbedBuilder.build_review_content(intake_dto)
            tag_key = discord_helper.get_tag_name_for_status(intake_dto.status)
            pending_tag = discord_helper.resolve_forum_tag(
                forum=review_forum,
                raw_tag_id=self.bot.config.get("intake_tags", {}).get(tag_key),
                tag_key=tag_key,
            )
            applied_tags = [pending_tag] if pending_tag else []
            if review_forum.flags.require_tag and not applied_tags:
                raise BusinessRuleError(
                    f"预审论坛要求标签，请管理组先配置 intake_tags.{tag_key}。"
                )
            title_prefix = discord_helper.get_title_prefix_for_status(intake_dto.status)
            thread_name = f"{title_prefix or ''} {intake_dto.title}".strip()

            # 正文超过 Discord 消息上限时，使用审核 Embed 保留完整表单。
            review_message = (
                {"content": content}
                if len(content) <= 2000
                else {"embed": IntakeEmbedBuilder.build_review_embed(intake_dto)}
            )
            thread_with_message = await review_forum.create_thread(
                name=thread_name[:100],
                **review_message,
                view=IntakeReviewView(self.bot, intake_dto),
                applied_tags=applied_tags,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except Exception as error:
            # 创建失败不能永久占用待确认名额。
            async with UnitOfWork(self.bot.db_handler) as uow:
                orphan = await uow.intake.get_intake_by_id(intake_dto.id, for_update=True)
                if orphan and not orphan.review_thread_id:
                    orphan.status = IntakeStatus.WITHDRAWN
                    orphan.review_comment = "创建审核帖失败，未进入预审。"
                    await uow.intake.update_intake(orphan)
            if isinstance(error, discord.HTTPException) and error.code == 160006:
                raise BusinessRuleError("论坛活跃帖子已达上限，请联系管理组。") from error
            raise

        # 回写 review_thread_id
        assert intake_dto.id is not None
        for attempt in range(max_retries):
            try:
                async with UnitOfWork(self.bot.db_handler) as uow:
                    intake = await uow.intake.get_intake_by_id(intake_dto.id, for_update=True)
                    if not intake:
                        raise ValueError(f"草案不存在，ID={intake_dto.id}")
                    intake.review_thread_id = thread_with_message.thread.id
                    await uow.intake.update_intake(intake)
                    intake_dto = ProposalIntakeDto.model_validate(intake)
                    await uow.commit()
                    return intake_dto
            except Exception as e:
                if "database is locked" in str(e).lower() and attempt < max_retries - 1:
                    logger.warning(
                        f"回写审核帖ID遇到数据库锁，正在重试 "
                        f"({attempt + 1}/{max_retries})"
                    )
                    await asyncio.sleep(retry_delay)
                    continue
                raise

        raise RuntimeError("草案提交失败：未能回写审核帖子ID。")
