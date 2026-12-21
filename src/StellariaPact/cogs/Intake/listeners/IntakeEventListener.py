from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import discord
from discord.ext import commands

from StellariaPact.cogs.Intake.IntakeModal import IntakeModal
from StellariaPact.dto import ConfirmationSessionDto
from StellariaPact.share.auth.RoleGuard import RoleGuard
from StellariaPact.share.BusinessRuleError import BusinessRuleError
from StellariaPact.share.SafeDefer import safeDefer
from StellariaPact.share.UnitOfWork import UnitOfWork

if TYPE_CHECKING:
    from StellariaPact.share.StellariaPactBot import StellariaPactBot

    from ..Cog import IntakeCog
    from ..dto.IntakeSubmissionDto import IntakeSubmissionDto


logger = logging.getLogger(__name__)


class IntakeEventListenerCog(commands.Cog):
    """
    专门用于监听和处理与草案相关的事件的 Cog。
    """

    def __init__(self, bot: StellariaPactBot, intake_cog: IntakeCog):
        self.bot = bot
        self.intake_cog = intake_cog

    @commands.Cog.listener()
    async def on_intake_submission_requested(self, interaction: discord.Interaction):
        logger.info(f"接收到打开草案表单事件，请求人: {interaction.user.id}")

        if await self.intake_cog.logic.is_submission_restricted(interaction.user.id):
            await interaction.response.send_message(
                "你当前受到提案违规处罚，无法创建或提交提案草案。",
                ephemeral=True,
            )
            return
        allowed, message = await self.intake_cog.logic.check_submission_limit(
            interaction.guild_id or 0
        )
        if not allowed:
            await interaction.response.send_message(message, ephemeral=True)
            return

        draft = self.intake_cog.logic.get_draft(interaction.user.id)
        await interaction.response.send_modal(IntakeModal(draft))

    @commands.Cog.listener()
    async def on_intake_draft_updated(self, dto: IntakeSubmissionDto):
        """表单填完、还没选分类和执行人时先存草稿，第二步超时或取消也不丢内容。"""
        self.intake_cog.logic.save_draft(dto.author_id, dto)

    @commands.Cog.listener()
    async def on_intake_submitted(
        self,
        interaction: discord.Interaction,
        dto: IntakeSubmissionDto,
    ):
        await safeDefer(interaction, ephemeral=True)
        logger.info(f"接收到草案提交事件，提交人: {dto.author_id}")

        self.intake_cog.logic.save_draft(dto.author_id, dto)

        try:
            special_authorized = dto.is_special and RoleGuard.hasRoles(interaction, "stewards")
            intake_dto = await self.intake_cog.logic.process_submit_intake(
                dto,
                special_authorized=special_authorized,
                operator_name=interaction.user.name,
                operator_display_name=(
                    interaction.user.display_name or interaction.user.name
                ),
            )
            self.intake_cog.logic.clear_draft(dto.author_id)
            logger.info(
                f"✅ 议案草稿 (ID: {intake_dto.id}) by {dto.author_id} "
                "已成功提交至审核通道。"
            )
            await interaction.followup.send("✅ 草案已提交", ephemeral=True)
        except BusinessRuleError as error:
            logger.info("提交草案被业务规则拒绝: %s", error)
            await interaction.followup.send(f"❌ {error}", ephemeral=True)
        except Exception as e:
            logger.error(f"处理来自 {dto.author_id} 的草案提交时出错: {e}", exc_info=True)
            await interaction.followup.send(
                f"❌ 提交过程中发生未知错误。您的草稿已保留 30 分钟，请稍后重试。\n{e}",
                ephemeral=True,
            )

    @commands.Cog.listener()
    async def on_intake_approved(
        self,
        interaction: discord.Interaction,
        review_comment: str,
    ):
        logger.info(
            f"接收到草案批准事件，审核人: {interaction.user.id}, "
            f"审核意见: {review_comment[:50]}..."
        )
        await safeDefer(interaction, ephemeral=True)

        try:
            assert interaction.channel_id is not None
            intake_dto, is_fully_approved = await self.intake_cog.logic.approve_intake(
                interaction.channel_id,
                interaction.user.id,
                review_comment,
                operator_name=interaction.user.name,
                operator_display_name=(
                    interaction.user.display_name or interaction.user.name
                ),
            )
            if is_fully_approved:
                logger.info(
                    f"草案（帖子ID: {interaction.channel_id}）"
                    "3/3 管理已确认，已进入支持票收集阶段。"
                )
                await interaction.followup.send(
                    "✅ 3/3 管理已确认，已进入支持票收集阶段", ephemeral=True
                )
            else:
                logger.info(
                    f"草案（帖子ID: {interaction.channel_id}）"
                    f"{intake_dto.review_count}/3 管理已确认，等待其他管理确认。"
                )
                await interaction.followup.send(
                    f"✅ {intake_dto.review_count}/3 管理已确认，满 3 位后进入支持票收集阶段",
                    ephemeral=True
                )
        except Exception as e:
            logger.error(
                f"处理草案批准事件时出错 (帖子ID: {interaction.channel_id}): {e}",
                exc_info=True,
            )
            await interaction.followup.send(f"❌ 处理批准时出错: {str(e)}", ephemeral=True)

    @commands.Cog.listener()
    async def on_intake_rejected(
        self,
        interaction: discord.Interaction,
        review_comment: str,
    ):
        logger.info(
            f"接收到草案拒绝事件，审核人: {interaction.user.id}, "
            f"审核意见: {review_comment[:50]}..."
        )
        await safeDefer(interaction, ephemeral=True)

        try:
            assert interaction.channel_id is not None
            await self.intake_cog.logic.reject_intake(
                interaction.channel_id,
                interaction.user.id,
                review_comment,
                operator_name=interaction.user.name,
                operator_display_name=(
                    interaction.user.display_name or interaction.user.name
                ),
            )
            logger.info(f"草案（帖子ID: {interaction.channel_id}）已成功标记为“已拒绝”。")
            await interaction.followup.send("✅ 草案已拒绝，审核信息已记录", ephemeral=True)
        except Exception as e:
            logger.error(
                f"处理草案拒绝事件时出错 (帖子ID: {interaction.channel_id}): {e}",
                exc_info=True,
            )
            await interaction.followup.send(f"❌ 处理拒绝时出错: {str(e)}", ephemeral=True)

    @commands.Cog.listener()
    async def on_intake_modification_requested(
        self,
        interaction: discord.Interaction,
        review_comment: str,
    ):
        logger.info(
            f"接收到草案要求修改事件，审核人: {interaction.user.id}, "
            f"审核意见: {review_comment[:50]}..."
        )
        await safeDefer(interaction, ephemeral=True)

        try:
            assert interaction.channel_id is not None
            await self.intake_cog.logic.request_modification_intake(
                interaction.channel_id,
                interaction.user.id,
                review_comment,
                operator_name=interaction.user.name,
                operator_display_name=(
                    interaction.user.display_name or interaction.user.name
                ),
            )
            logger.info(f"草案（帖子ID: {interaction.channel_id}）已成功标记为“需要修改”。")
            await interaction.followup.send("✅ 已要求修改草案，审核信息已记录", ephemeral=True)
        except Exception as e:
            logger.error(
                f"处理草案要求修改事件时出错 (帖子ID: {interaction.channel_id}): {e}",
                exc_info=True,
            )
            await interaction.followup.send(f"❌ 处理要求修改时出错: {str(e)}", ephemeral=True)

    @commands.Cog.listener()
    async def on_intake_support_vote_added(self, interaction: discord.Interaction):
        await safeDefer(interaction, ephemeral=True)
        try:
            await self.intake_cog.logic.process_support_toggle(interaction)
        except Exception as e:
            logger.error(f"处理支持票切换时出错: {e}", exc_info=True)
            await interaction.followup.send(f"❌ 操作失败: {str(e)}", ephemeral=True)

    @commands.Cog.listener()
    async def on_intake_edited(
        self,
        interaction: discord.Interaction,
        intake_id: int,
        dto: IntakeSubmissionDto,
    ):
        logger.info(f"接收到草案修改事件，修改人: {interaction.user.id}, 草案ID: {intake_id}")
        await safeDefer(interaction, ephemeral=True)

        try:
            # 表单打开后身份组可能变化，提交时重新校验当前权限。
            async with UnitOfWork(self.bot.db_handler) as uow:
                intake = await uow.intake.get_intake_by_id(intake_id)
                if not intake:
                    raise BusinessRuleError("找不到相关草案。")
                if interaction.user.id != intake.author_id and not RoleGuard.hasRoles(
                    interaction, "stewards"
                ):
                    raise BusinessRuleError("只有提案人或管理组可以修改该草案。")

            await self.intake_cog.logic.edit_intake(
                intake_id,
                dto,
                operator_name=interaction.user.name,
                operator_display_name=(
                    interaction.user.display_name or interaction.user.name
                ),
            )
            logger.info(f"✅ 草案 (ID: {intake_id}) 已被成功修改并更新帖子内容。")
            await interaction.followup.send(
                "✅ 提案修改成功！审核帖子内容已更新。",
                ephemeral=True,
            )
        except BusinessRuleError as error:
            logger.info("修改草案被业务规则拒绝: %s", error)
            await interaction.followup.send(f"❌ {error}", ephemeral=True)
        except Exception as e:
            logger.error(f"处理草案修改事件时出错 (ID: {intake_id}): {e}", exc_info=True)
            await interaction.followup.send(f"❌ 修改提案时出错: {str(e)}", ephemeral=True)

    @commands.Cog.listener()
    async def on_confirmation_completed(self, session: ConfirmationSessionDto):
        """监听确认完成事件，处理 intake 相关上下文。"""
        if session.context != "intake_transition":
            return
        logger.info(f"接收到 Intake 转段确认完成事件，target_id: {session.target_id}")
        try:
            await self.intake_cog.logic.handle_intake_transition_confirmed(
                session.target_id
            )
            logger.info(f"Intake {session.target_id} 转段确认完成，讨论帖已建立。")
        except Exception as e:
            logger.error(
                f"处理 Intake 转段确认完成事件时出错 (intake_id={session.target_id}): {e}",
                exc_info=True,
            )
