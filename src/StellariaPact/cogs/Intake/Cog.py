from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import discord
from discord import Interaction, app_commands
from discord.ext import commands

from StellariaPact.cogs.Intake.listeners.IntakeEventListener import IntakeEventListenerCog
from StellariaPact.cogs.Intake.views.ExecutorConfirmView import ExecutorConfirmView
from StellariaPact.cogs.Intake.views.IntakeEditReviewModal import IntakeEditReviewModal
from StellariaPact.cogs.Intake.views.IntakeReviewModal import IntakeReviewModal
from StellariaPact.cogs.Intake.views.IntakeReviewView import IntakeReviewView
from StellariaPact.cogs.Intake.views.IntakeSubmissionView import IntakeSubmissionView
from StellariaPact.cogs.Intake.views.IntakeSupportView import IntakeSupportView
from StellariaPact.dto.ProposalIntakeDto import ProposalIntakeDto
from StellariaPact.share.auth.RoleGuard import RoleGuard
from StellariaPact.share.enums import IntakeStatus
from StellariaPact.share.UnitOfWork import UnitOfWork

from .IntakeCloser import IntakeCloser
from .IntakeLogic import IntakeLogic
from .IntakeModal import IntakeModal

if TYPE_CHECKING:
    from StellariaPact.share.StellariaPactBot import StellariaPactBot

logger = logging.getLogger(__name__)


class IntakeCog(
    commands.GroupCog,
    group_name="草案",
    group_description="提案草案提交与审核管理",
):
    """处理所有与提案预审（Intake）相关的交互和命令"""

    def __init__(self, bot: StellariaPactBot):
        self.bot = bot
        self.logic = IntakeLogic(bot)
        self.closer = IntakeCloser(self)  # 启动清理器
        # 在 bot 启动时注册持久化视图
        bot.add_view(IntakeSubmissionView())
        bot.add_view(IntakeReviewView(bot))
        bot.add_view(IntakeSupportView(bot))
        bot.add_view(ExecutorConfirmView(bot))

    def cog_unload(self):
        """当 Cog 被卸载时停止定时任务"""
        self.closer.stop()

    @app_commands.command(name="提交", description="提交一份新的提案草案")
    @RoleGuard.requireRoles("communityBuilder")
    async def submit_intake_draft(self, interaction: Interaction):
        """
        使用指令直接弹出提案提交流程的表单。
        """
        if await self.logic.is_submission_restricted(interaction.user.id):
            await interaction.response.send_message(
                "你当前受到提案违规处罚，无法创建或提交提案草案。",
                ephemeral=True,
            )
            return
        allowed, message = await self.logic.check_submission_limit(interaction.guild_id or 0)
        if not allowed:
            await interaction.response.send_message(message, ephemeral=True)
            return

        draft = self.logic.get_draft(interaction.user.id)
        modal = IntakeModal(draft)
        await interaction.response.send_modal(modal)

    @app_commands.command(name="设置提交入口", description="[管理组]设置提案提交面板")
    @RoleGuard.requireRoles("stewards")
    async def setup_intake_button(self, interaction: Interaction):
        """
        发送一个带有“提交草案”按钮的消息，用户可以点击该按钮来开启提交流程。
        """
        if not interaction.channel or not isinstance(
            interaction.channel, (discord.TextChannel, discord.Thread)
        ):
            await interaction.response.send_message(
                "此命令只能在文本频道或论坛帖子中使用。", ephemeral=True
            )
            return

        embed = discord.Embed(
            title="📝 议案预审核提交入口",
            description="请点击下方的按钮，并按照议案表格的格式填写内容。",
            color=discord.Color.blue(),
        )
        embed.add_field(
            name="表单包含以下字段",
            value=(
                "• **议案标题**: 简洁明了，不超过30字\n"
                "• **提案原因**: 说明提出此动议的原因\n"
                "• **议案动议**: 详细说明您的议案内容\n"
                "• **执行方案**: 说明如何落实此动议\n"
                "• **议案执行人**: 指定负责执行此议案的人员或部门"
            ),
            inline=False,
        )
        embed.add_field(
            name="审核流程",
            value=(
                "1. 提交后议案将在预审核论坛创建审核帖\n"
                "2. 管理员审核通过后发送到投票频道\n"
                "3. 需要获得 **20** 个支持才能进入讨论阶段"
            ),
            inline=False,
        )

        view = IntakeSubmissionView()
        await interaction.channel.send(embed=embed, view=view)
        await interaction.response.send_message("设置成功！", ephemeral=True)

    @app_commands.command(name="拒绝", description="[管理组] 拒绝当前预审帖中的提案草案")
    @RoleGuard.requireRoles("stewards")
    async def reject_intake_command(self, interaction: Interaction):
        """
        使用指令直接拒绝草案，弹出填写拒绝理由的表单。
        """
        # 检查是否在帖子内执行
        if not interaction.channel or not isinstance(interaction.channel, discord.Thread):
            await interaction.response.send_message(
                "❌ 此命令只能在提案的预审帖子中使用。", ephemeral=True
            )
            return

        # 校验当前帖子是否关联了待处理的草案
        async with UnitOfWork(self.bot.db_handler) as uow:
            intake = await uow.intake.get_intake_by_review_thread_id(interaction.channel.id)

            if not intake:
                await interaction.response.send_message(
                    "❌ 找不到与此帖子关联的草案记录。", ephemeral=True
                )
                return

            if intake.status not in (
                IntakeStatus.PENDING_REVIEW,
                IntakeStatus.MODIFICATION_REQUIRED,
            ):
                await interaction.response.send_message(
                    "❌ 该草案当前不在可被拒绝的状态（可能已通过或已关闭）。", ephemeral=True
                )
                return

        # 校验通过，弹出 Modal
        modal = IntakeReviewModal(self.bot, "rejected")
        await interaction.response.send_modal(modal)

    @app_commands.command(name="修改审核意见", description="[管理组] 修改当前草案的审核意见")
    @RoleGuard.requireRoles("stewards")
    async def edit_review_comment(self, interaction: Interaction):
        """
        使用指令直接修改当前草案的审核意见，弹出预填充的修改表单。
        """
        # 检查是否在帖子内执行
        if not interaction.channel or not isinstance(interaction.channel, discord.Thread):
            await interaction.response.send_message(
                "❌ 此命令只能在提案的预审帖子中使用。", ephemeral=True
            )
            return

        # 校验当前帖子是否关联了待处理的草案
        async with UnitOfWork(self.bot.db_handler) as uow:
            intake = await uow.intake.get_intake_by_review_thread_id(interaction.channel.id)

            if not intake:
                await interaction.response.send_message(
                    "❌ 找不到与此帖子关联的草案记录。", ephemeral=True
                )
                return

            if intake.status not in (
                IntakeStatus.PENDING_REVIEW,
                IntakeStatus.MODIFICATION_REQUIRED,
            ):
                await interaction.response.send_message(
                    "❌ 该草案当前不在可修改审核意见的状态。", ephemeral=True
                )
                return

            intake_dto = ProposalIntakeDto.model_validate(intake)

        # 校验通过，弹出 Modal
        modal = IntakeEditReviewModal(self.bot, intake_dto)
        await interaction.response.send_modal(modal)

    @app_commands.command(
        name="刷新显示",
        description="根据数据库刷新审核帖和支持票面板",
    )
    async def refresh_intake_display(self, interaction: Interaction, intake_id: int | None = None):
        """刷新草案审核帖和公示频道支持票面板的显示。"""
        await interaction.response.defer(ephemeral=True)

        async with UnitOfWork(self.bot.db_handler) as uow:
            if intake_id is not None:
                intake = await uow.intake.get_intake_by_id(intake_id)
            elif interaction.channel and isinstance(interaction.channel, discord.Thread):
                intake = await uow.intake.get_intake_by_review_thread_id(interaction.channel.id)
            else:
                await interaction.followup.send(
                    "❌ 请提供草案 ID，或在审核帖内执行此命令。", ephemeral=True
                )
                return

            if not intake:
                await interaction.followup.send(
                    "❌ 找不到对应的草案记录。", ephemeral=True
                )
                return

            intake_dto = ProposalIntakeDto.model_validate(intake)

        # 根据状态决定是否显示审核按钮
        if intake_dto.status in (IntakeStatus.PENDING_REVIEW, IntakeStatus.MODIFICATION_REQUIRED):
            view = IntakeReviewView(self.bot, intake_dto)
        else:
            view = None

        await self.logic.discord_helper.update_review_thread_message(intake_dto, view=view)
        await self.logic.discord_helper.update_review_thread_tags(intake_dto)
        support_refreshed = await self.logic.refresh_support_message(intake_dto.id)
        support_result = (
            "支持票面板已同步。"
            if support_refreshed
            else "该草案没有可刷新的支持票面板，或面板更新失败，请检查 Bot 日志。"
        )
        await interaction.followup.send(
            f"✅ 草案显示已刷新；{support_result}", ephemeral=True
        )


async def setup(bot: StellariaPactBot):
    intake_cog = IntakeCog(bot)
    await bot.add_cog(intake_cog)
    await bot.add_cog(IntakeEventListenerCog(bot, intake_cog))
