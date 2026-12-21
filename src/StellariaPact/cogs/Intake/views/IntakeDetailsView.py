from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import discord
from discord.ui import Button, RoleSelect, Select, UserSelect, View

from StellariaPact.cogs.Intake import ExecutorTargets

if TYPE_CHECKING:
    from StellariaPact.cogs.Intake.dto.IntakeSubmissionDto import IntakeSubmissionDto

logger = logging.getLogger(__name__)


DETAILS_PROMPT = (
    "📋 **还差一步：选分类和执行人**\n"
    "- 分类必选。\n"
    "- 执行人：选出提案通过后负责落实的成员或身份组（例如管理组、bot 组）。"
    "成员只能由本人确认，身份组由组里任意一人代表确认。都不选＝由你本人执行。\n"
    "- 提交后，审核帖里会出现「执行人盖章」面板，**全部执行人确认后管理组才能批准**。\n"
    "表单内容已为你保留 30 分钟。"
)


class IntakeDetailsView(View):
    """
    提交表单之后的第二步（Discord 一个弹窗最多 5 个输入框，表单已经满了）：
    选择提案分类、执行人（成员 / 身份组），然后正式提交。
    """

    def __init__(self, dto: "IntakeSubmissionDto", categories: list[str]):
        super().__init__(timeout=900)
        self.dto = dto
        self.category: str | None = dto.category if dto.category in categories else None
        self.user_ids: list[int] = []
        self.role_ids: list[int] = []

        self.category_select = Select(
            placeholder="选择提案分类（必选）",
            min_values=1,
            max_values=1,
            options=[
                discord.SelectOption(label=c[:100], value=c[:100], default=(c == self.category))
                for c in categories
            ],
            row=0,
        )
        self.category_select.callback = self._on_category
        self.add_item(self.category_select)

        self.user_select = UserSelect(
            placeholder="选择执行成员（可多选，可不选）",
            min_values=0,
            max_values=ExecutorTargets.MAX_USERS,
            row=1,
        )
        self.user_select.callback = self._on_users
        self.add_item(self.user_select)

        self.role_select = RoleSelect(
            placeholder="选择执行身份组（可多选，可不选）",
            min_values=0,
            max_values=ExecutorTargets.MAX_ROLES,
            row=2,
        )
        self.role_select.callback = self._on_roles
        self.add_item(self.role_select)

        submit_btn = Button(label="✅ 提交草案", style=discord.ButtonStyle.success, row=3)
        submit_btn.callback = self._on_submit
        self.add_item(submit_btn)

        cancel_btn = Button(label="取消", style=discord.ButtonStyle.secondary, row=3)
        cancel_btn.callback = self._on_cancel
        self.add_item(cancel_btn)

    async def _on_category(self, interaction: discord.Interaction):
        self.category = self.category_select.values[0] if self.category_select.values else None
        await interaction.response.defer()

    async def _on_users(self, interaction: discord.Interaction):
        self.user_ids = [u.id for u in self.user_select.values if not getattr(u, "bot", False)]
        await interaction.response.defer()

    async def _on_roles(self, interaction: discord.Interaction):
        self.role_ids = [
            r.id for r in self.role_select.values if not r.is_default() and not r.managed
        ]
        await interaction.response.defer()

    async def _on_cancel(self, interaction: discord.Interaction):
        self.stop()
        await interaction.response.edit_message(
            content="已取消。表单内容已为你保留 30 分钟，重新点「填写表单」即可继续。", view=None
        )

    async def _on_submit(self, interaction: discord.Interaction):
        if interaction.user.id != self.dto.author_id:
            await interaction.response.send_message("❌ 这不是你的草案。", ephemeral=True)
            return
        if not self.category:
            await interaction.response.send_message("❌ 请先选择提案分类。", ephemeral=True)
            return

        targets = ExecutorTargets.build_targets(self.dto.author_id, self.user_ids, self.role_ids)
        self.dto.category = self.category
        self.dto.executor_targets = ExecutorTargets.dumps(targets)
        self.stop()
        await interaction.response.edit_message(content="⏳ 正在提交草案……", view=None)
        interaction.client.dispatch("intake_submitted", interaction, self.dto)
