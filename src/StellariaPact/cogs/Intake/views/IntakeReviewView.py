from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import discord
from discord.ui import Button, View

from StellariaPact.cogs.Intake.services.IntakeExecutors import answer_executor
from StellariaPact.cogs.Intake.views.IntakeEditModal import IntakeEditModal
from StellariaPact.cogs.Intake.views.IntakeReviewModal import IntakeReviewModal
from StellariaPact.dto.ProposalIntakeDto import ProposalIntakeDto
from StellariaPact.share.auth.RoleGuard import RoleGuard
from StellariaPact.share.BusinessRuleError import BusinessRuleError
from StellariaPact.share.enums import IntakeStatus
from StellariaPact.share.UnitOfWork import UnitOfWork

if TYPE_CHECKING:
    from StellariaPact.share.StellariaPactBot import StellariaPactBot


class IntakeReviewView(View):
    """
    一个用于审核草案和提供提案人修改入口的视图。
    """

    def __init__(self, bot: "StellariaPactBot", intakeDto: "ProposalIntakeDto | None" = None):
        super().__init__(timeout=None)
        self.bot = bot

        # 启动时注册所有持久化按钮，发帖时仅显示当前状态的操作。
        status = intakeDto.status if intakeDto else None
        pending = IntakeStatus.PENDING_EXECUTORS
        review = IntakeStatus.PENDING_REVIEW
        modify = IntakeStatus.MODIFICATION_REQUIRED
        for states, label, key, style, callback in (
            (
                (pending,),
                "确认执行",
                "confirm_executor",
                discord.ButtonStyle.success,
                self.confirm,
            ),
            ((pending,), "拒绝执行", "decline_executor", discord.ButtonStyle.danger, self.decline),
            ((review,), "✅ 批准", "approve", discord.ButtonStyle.success, self.approve),
            ((review, modify), "❌ 拒绝", "reject", discord.ButtonStyle.danger, self.reject),
            ((review,), "📝 要求修改", "modify", discord.ButtonStyle.secondary, self.modify),
            (
                (pending, review, modify),
                "✏️ 修改提案",
                "edit",
                discord.ButtonStyle.primary,
                self.edit_proposal,
            ),
            (
                (pending, modify),
                "撤回提案",
                "withdraw",
                discord.ButtonStyle.secondary,
                self.withdraw,
            ),
        ):
            if status is None or status in states:
                button = Button(
                    label=label,
                    style=style,
                    custom_id=f"persistent:intake_{key}",
                    row=1 if key in {"edit", "withdraw"} else 0,
                )
                button.callback = callback
                self.add_item(button)

    async def confirm(self, interaction: discord.Interaction):
        await self._ask_executor(interaction, "confirm")

    async def decline(self, interaction: discord.Interaction):
        await self._ask_executor(interaction, "decline")

    async def withdraw(self, interaction: discord.Interaction):
        await self._ask_executor(interaction, "withdraw")

    async def _ask_executor(self, interaction: discord.Interaction, action: str):
        if not interaction.channel_id or not isinstance(interaction.user, discord.Member):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        async with UnitOfWork(self.bot.db_handler) as uow:
            intake = await uow.intake.get_intake_by_review_thread_id(interaction.channel_id)
            current = ProposalIntakeDto.model_validate(intake) if intake else None
        if not current or current.guild_id != interaction.guild_id:
            await interaction.followup.send("未找到本服预审帖。", ephemeral=True)
            return
        roles = {r.id for r in interaction.user.roles}
        choices = {}
        if action == "withdraw":
            if current.author_id == interaction.user.id and current.status in (
                IntakeStatus.PENDING_EXECUTORS,
                IntakeStatus.MODIFICATION_REQUIRED,
            ):
                choices["withdraw"] = "确认撤回"
        elif current.status == IntakeStatus.PENDING_EXECUTORS:
            for item in current.executors or []:
                if not item.can_answer(interaction.user.id, roles):
                    continue
                label = "我本人"
                if item.kind == "role":
                    role = interaction.user.guild.get_role(item.target_id)
                    if role is None:
                        continue
                    label = f"代表 {role.name[:50]}（{role.id}）"
                choices[item.key] = label
        if not choices:
            await interaction.followup.send(
                "没有可由你处理的项目，或草案状态已改变。", ephemeral=True
            )
            return
        verb = {"confirm": "确认执行", "decline": "拒绝执行", "withdraw": "撤回提案"}[action]
        view = discord.ui.View(timeout=300)
        for key, label in choices.items():
            button = Button(
                label=label[:80],
                style=discord.ButtonStyle.success
                if action == "confirm"
                else discord.ButtonStyle.danger,
            )

            async def respond(click: discord.Interaction, target=key):
                if click.user.id != interaction.user.id:
                    await click.response.send_message("请在原帖操作。", ephemeral=True)
                    return
                await self._answer(click, current, target, action == "confirm")
                view.stop()

            button.callback = respond
            view.add_item(button)
        preview = discord.Embed(title=f"{verb} · {current.title}", description=current.motion)
        preview.add_field(name="执行方案", value=current.implementation, inline=False)
        preview.add_field(name="执行人", value=current.executor_progress, inline=False)
        preview.set_footer(text=f"请核对本次操作和代表身份 · 版本 {current.executor_revision}")
        await interaction.followup.send(embed=preview, view=view, ephemeral=True)

    async def _answer(self, interaction, current, key, accept):
        await interaction.response.defer()
        user = interaction.user
        try:
            async with UnitOfWork(self.bot.db_handler) as uow:
                dto = await answer_executor(
                    uow,
                    intake_id=current.id,
                    guild_id=interaction.guild_id,
                    thread_id=interaction.channel_id,
                    revision=current.executor_revision,
                    actor_id=user.id,
                    roles={r.id for r in user.roles},
                    key=key,
                    accept=accept,
                    operator_name=user.name,
                    operator_display_name=user.display_name,
                )
        except BusinessRuleError as error:
            await interaction.edit_original_response(content=str(error), embed=None, view=None)
            return

        try:
            helper = self.bot.get_cog("IntakeCog").logic.discord_helper
            dto = await helper.refresh_executors(dto.id)
            result = f"已记录。当前状态：{helper.get_review_result_text(dto.status)}"
        except Exception:
            logging.getLogger(__name__).exception("草案 %s 已保存，更新审核帖失败", dto.id)
            result = "已保存。原帖显示更新失败，请在原帖使用 /草案 刷新显示。"
        await interaction.edit_original_response(content=result, embed=None, view=None)

    async def _check_permissions(self, interaction: discord.Interaction) -> bool:
        """检查用户是否有审核权限（stewards身份组）"""
        if not RoleGuard.hasRoles(interaction, "stewards"):
            await interaction.response.send_message(
                "❌ 您没有权限执行此操作，需要 管理组 身份组。", ephemeral=True
            )
            return False
        return True

    async def _handle_review_action(self, interaction: discord.Interaction, action: str):
        """处理审核动作的通用方法"""
        if not await self._check_permissions(interaction):
            return

        if interaction.channel_id:
            async with UnitOfWork(self.bot.db_handler) as uow:
                intake = await uow.intake.get_intake_by_review_thread_id(interaction.channel_id)
                if not intake:
                    await interaction.response.send_message(
                        "❌ 找不到相关草案记录，无法执行操作。", ephemeral=True
                    )
                    return

                # 首审填写意见，后续管理直接确认
                if action == "approved":
                    if intake.status != IntakeStatus.PENDING_REVIEW:
                        await interaction.response.send_message(
                            "❌ 草案已不处于待审核状态。", ephemeral=True
                        )
                        return
                    if interaction.user.id in (
                        intake.reviewer_id,
                        intake.reviewer_id_2,
                        intake.reviewer_id_3,
                    ):
                        await interaction.response.send_message(
                            "❌ 您已审核过此草案，请等待其他管理确认。", ephemeral=True
                        )
                        return
                    if intake.reviewer_id is not None:
                        # 后续管理审核：展示第一位管理意见作为参考，不要求填写审核意见
                        await interaction.response.defer(ephemeral=True)
                        comment_preview = (
                            intake.review_comment if intake.review_comment else "（无）"
                        )
                        await interaction.followup.send(
                            f"📋 **第一位管理 <@{intake.reviewer_id}> 的审核意见（只读参考）：**\n"
                            f">>> {comment_preview}\n\n"
                            f"✅ 正在处理批准...",
                            ephemeral=True,
                        )
                        self.bot.dispatch("intake_approved", interaction, "")
                        return

        modal = IntakeReviewModal(self.bot, action)
        await interaction.response.send_modal(modal)

    async def approve(self, interaction: discord.Interaction):
        await self._handle_review_action(interaction, "approved")

    async def reject(self, interaction: discord.Interaction):
        await self._handle_review_action(interaction, "rejected")

    async def modify(self, interaction: discord.Interaction):
        await self._handle_review_action(interaction, "modification_requested")

    async def edit_proposal(self, interaction: discord.Interaction):
        """处理提案人或管理组点击"修改提案"的事件"""
        async with UnitOfWork(self.bot.db_handler) as uow:
            if not interaction.channel_id:
                return await interaction.response.send_message(
                    "❌ 无法获取帖子上下文。", ephemeral=True
                )

            intake = await uow.intake.get_intake_by_review_thread_id(interaction.channel_id)
            if not intake:
                return await interaction.response.send_message(
                    "❌ 找不到相关草案。", ephemeral=True
                )

            intake_dto = ProposalIntakeDto.model_validate(intake)
            # 身份校验
            if interaction.user.id != intake.author_id and not RoleGuard.hasRoles(
                interaction, "stewards"
            ):
                return await interaction.response.send_message(
                    "❌ 只有提案人或管理组可以修改该草案。", ephemeral=True
                )

            # 状态校验
            if intake.status not in (
                IntakeStatus.PENDING_EXECUTORS,
                IntakeStatus.PENDING_REVIEW,
                IntakeStatus.MODIFICATION_REQUIRED,
            ):
                return await interaction.response.send_message(
                    "❌ 提案已进入其他阶段，无法继续修改。", ephemeral=True
                )

            modal = IntakeEditModal(self.bot, intake_dto)
            await interaction.response.send_modal(modal)
