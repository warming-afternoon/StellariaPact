from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import discord
from discord.ui import Button, RoleSelect, UserSelect, View

from StellariaPact.cogs.Intake import ExecutorTargets
from StellariaPact.share.auth.RoleGuard import RoleGuard
from StellariaPact.share.enums import IntakeStatus, LogOperationType
from StellariaPact.share.UnitOfWork import UnitOfWork

if TYPE_CHECKING:
    from StellariaPact.share.StellariaPactBot import StellariaPactBot

logger = logging.getLogger(__name__)

# 面板只 @ 被点名的成员，不 @ 身份组（身份组可能有几百上千人）。
PANEL_MENTIONS = discord.AllowedMentions(users=True, roles=False, everyone=False)


class ExecutorConfirmView(View):
    """
    审核帖里的「执行人盖章」面板（持久视图）。
    执行人点确认 / 拒绝；提案人或管理组可以重新选择执行人。
    """

    def __init__(self, bot: "StellariaPactBot"):
        super().__init__(timeout=None)
        self.bot = bot

        confirm_btn = Button(
            label="✅ 确认承担",
            style=discord.ButtonStyle.success,
            custom_id="persistent:intake_executor_confirm",
        )
        confirm_btn.callback = self.confirm
        self.add_item(confirm_btn)

        reject_btn = Button(
            label="❌ 拒绝",
            style=discord.ButtonStyle.danger,
            custom_id="persistent:intake_executor_reject",
        )
        reject_btn.callback = self.reject
        self.add_item(reject_btn)

        edit_btn = Button(
            label="👥 修改执行人",
            style=discord.ButtonStyle.secondary,
            custom_id="persistent:intake_executor_edit",
        )
        edit_btn.callback = self.edit
        self.add_item(edit_btn)

    async def confirm(self, interaction: discord.Interaction):
        await self._respond(interaction, accept=True)

    async def reject(self, interaction: discord.Interaction):
        await self._respond(interaction, accept=False)

    async def _respond(self, interaction: discord.Interaction, *, accept: bool):
        if not interaction.channel_id:
            return await interaction.response.send_message(
                "❌ 无法获取帖子上下文。", ephemeral=True
            )
        role_ids = [r.id for r in getattr(interaction.user, "roles", [])]

        async with UnitOfWork(self.bot.db_handler) as uow:
            intake = await uow.intake.get_intake_by_review_thread_id(interaction.channel_id)
            if not intake:
                return await interaction.response.send_message(
                    "❌ 找不到相关草案。", ephemeral=True
                )
            if intake.status not in (
                IntakeStatus.PENDING_REVIEW,
                IntakeStatus.MODIFICATION_REQUIRED,
            ):
                return await interaction.response.send_message(
                    "❌ 草案已不在待审核阶段，执行人名单不能再改。", ephemeral=True
                )
            targets = ExecutorTargets.loads(intake.executor_targets)
            if targets is None:
                return await interaction.response.send_message(
                    "❌ 这份草案没有执行人盖章名单。", ephemeral=True
                )
            author_id = intake.author_id
            was_done = ExecutorTargets.all_confirmed(targets)
            changed = ExecutorTargets.respond(targets, interaction.user.id, role_ids, accept)
            if not changed:
                return await interaction.response.send_message(
                    "❌ 你不是这份草案列出的执行人（或执行身份组的成员）。", ephemeral=True
                )
            intake.executor_targets = ExecutorTargets.dumps(targets)
            await uow.intake.update_intake(intake)
            await uow.operation_log.log_operation(
                operator_id=interaction.user.id,
                operator_name=interaction.user.name,
                operator_display_name=interaction.user.display_name or interaction.user.name,
                op_type=LogOperationType.INTAKE,
                action="executor_confirm" if accept else "executor_reject",
                target_type="intake",
                target_id=intake.id,
                guild_id=intake.guild_id,
                detail="、".join(ExecutorTargets.mention(t) for t in changed),
            )
            await uow.commit()

        await interaction.response.edit_message(
            content=ExecutorTargets.panel_text(targets, author_id),
            view=self,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        channel = interaction.channel
        if not isinstance(channel, discord.Thread):
            return
        who = "、".join(ExecutorTargets.mention(t) for t in changed)
        try:
            if not accept:
                await channel.send(
                    f"❌ <@{interaction.user.id}> 代表 {who} 拒绝承担。"
                    f"<@{author_id}> 可以点「修改执行人」另找人，或修改方案。",
                    allowed_mentions=discord.AllowedMentions(users=[discord.Object(author_id)]),
                )
            elif ExecutorTargets.all_confirmed(targets) and not was_done:
                await channel.send(
                    "✅ 执行人已全部确认，等待管理组审核。",
                    allowed_mentions=discord.AllowedMentions.none(),
                )
        except discord.HTTPException as e:
            logger.warning(f"执行人盖章：在审核帖发提示失败: {e}")

    async def edit(self, interaction: discord.Interaction):
        if not interaction.channel_id:
            return await interaction.response.send_message(
                "❌ 无法获取帖子上下文。", ephemeral=True
            )
        async with UnitOfWork(self.bot.db_handler) as uow:
            intake = await uow.intake.get_intake_by_review_thread_id(interaction.channel_id)
        if not intake:
            return await interaction.response.send_message("❌ 找不到相关草案。", ephemeral=True)
        if interaction.user.id != intake.author_id and not RoleGuard.hasRoles(
            interaction, "stewards"
        ):
            return await interaction.response.send_message(
                "❌ 只有提案人或管理组可以修改执行人。", ephemeral=True
            )
        if intake.status not in (IntakeStatus.PENDING_REVIEW, IntakeStatus.MODIFICATION_REQUIRED):
            return await interaction.response.send_message(
                "❌ 草案已不在待审核阶段，执行人名单不能再改。", ephemeral=True
            )
        await interaction.response.send_message(
            "👥 重新选择执行人（会整份替换）。已经确认过、这次仍在名单里的保留确认，"
            "新加的和之前拒绝的需要重新确认。都不选＝由提案人本人执行。",
            view=ExecutorEditView(self.bot, intake.id, interaction.message),
            ephemeral=True,
        )


class ExecutorEditView(View):
    """提案人 / 管理组重新选执行人的临时视图。"""

    def __init__(self, bot: "StellariaPactBot", intake_id: int, panel: discord.Message | None):
        super().__init__(timeout=600)
        self.bot = bot
        self.intake_id = intake_id
        self.panel = panel
        self.user_ids: list[int] = []
        self.role_ids: list[int] = []

        self.user_select = UserSelect(
            placeholder="选择执行成员（可多选，可不选）",
            min_values=0,
            max_values=ExecutorTargets.MAX_USERS,
            row=0,
        )
        self.user_select.callback = self._on_users
        self.add_item(self.user_select)

        self.role_select = RoleSelect(
            placeholder="选择执行身份组（可多选，可不选）",
            min_values=0,
            max_values=ExecutorTargets.MAX_ROLES,
            row=1,
        )
        self.role_select.callback = self._on_roles
        self.add_item(self.role_select)

        save_btn = Button(label="💾 保存", style=discord.ButtonStyle.success, row=2)
        save_btn.callback = self._on_save
        self.add_item(save_btn)

    async def _on_users(self, interaction: discord.Interaction):
        self.user_ids = [u.id for u in self.user_select.values if not getattr(u, "bot", False)]
        await interaction.response.defer()

    async def _on_roles(self, interaction: discord.Interaction):
        self.role_ids = [
            r.id for r in self.role_select.values if not r.is_default() and not r.managed
        ]
        await interaction.response.defer()

    async def _on_save(self, interaction: discord.Interaction):
        async with UnitOfWork(self.bot.db_handler) as uow:
            intake = await uow.intake.get_intake_by_id(self.intake_id, for_update=True)
            if not intake or intake.status not in (
                IntakeStatus.PENDING_REVIEW,
                IntakeStatus.MODIFICATION_REQUIRED,
            ):
                return await interaction.response.edit_message(
                    content="❌ 草案已不在待审核阶段，没有保存。", view=None
                )
            author_id = intake.author_id
            targets = ExecutorTargets.replace_targets(
                ExecutorTargets.loads(intake.executor_targets),
                intake.author_id,
                self.user_ids,
                self.role_ids,
            )
            intake.executor_targets = ExecutorTargets.dumps(targets)
            await uow.intake.update_intake(intake)
            await uow.operation_log.log_operation(
                operator_id=interaction.user.id,
                operator_name=interaction.user.name,
                operator_display_name=interaction.user.display_name or interaction.user.name,
                op_type=LogOperationType.INTAKE,
                action="executor_edit",
                target_type="intake",
                target_id=intake.id,
                guild_id=intake.guild_id,
                detail="、".join(ExecutorTargets.mention(t) for t in targets),
            )
            await uow.commit()

        self.stop()
        await interaction.response.edit_message(content="✅ 执行人已更新。", view=None)
        if self.panel is not None:
            try:
                await self.panel.edit(
                    content=ExecutorTargets.panel_text(targets, author_id),
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            except discord.HTTPException as e:
                logger.warning(f"执行人盖章：更新面板失败: {e}")
        pending = [t for t in targets if t["status"] != ExecutorTargets.CONFIRMED]
        users = [t for t in pending if t["type"] == ExecutorTargets.TYPE_USER]
        channel = interaction.channel
        if pending and isinstance(channel, discord.Thread):
            try:
                await channel.send(
                    "👥 执行人已更新，请以下执行人在上方面板确认："
                    + "、".join(ExecutorTargets.mention(t) for t in pending),
                    allowed_mentions=discord.AllowedMentions(
                        users=[discord.Object(t["id"]) for t in users], roles=False
                    ),
                )
            except discord.HTTPException as e:
                logger.warning(f"执行人盖章：在审核帖发提示失败: {e}")
