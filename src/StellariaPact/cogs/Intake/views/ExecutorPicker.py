from __future__ import annotations

import discord

from StellariaPact.cogs.Intake.dto.IntakeSubmissionDto import IntakeSubmissionDto
from StellariaPact.cogs.Intake.IntakeCategories import (
    DEFAULT_CATEGORIES,
    categories_from_config,
)
from StellariaPact.share.auth.RoleGuard import RoleGuard
from StellariaPact.share.UnitOfWork import UnitOfWork


class ExecutorPicker(discord.ui.View):
    """提交前的私有选择面板。文本表单和执行目标一起提交，避免产生空白预审帖。"""

    def __init__(
        self,
        dto: IntakeSubmissionDto,
        departments,
        intake_id: int | None = None,
        categories: list[str] | None = None,
    ):
        super().__init__(timeout=900)
        self.dto = dto
        categories = categories or list(DEFAULT_CATEGORIES)
        if dto.category not in categories:
            dto.category = None
        self.intake_id = intake_id
        self.sent = False
        self.user_picker = discord.ui.UserSelect(
            placeholder="选择执行成员（可选自己）",
            min_values=0,
            max_values=25,
            row=0,
            default_values=[discord.Object(id=uid) for uid in dto.user_ids],
        )
        self.user_picker.callback = self.pick_users
        self.add_item(self.user_picker)
        # 跨交互只保留值。面板点击时，构建菜单的数据库会话已关闭。
        self.signers = {d.role_id: d.confirm_role_id for d in departments}
        self.missing = set(dto.role_ids) - self.signers.keys()
        dto.role_ids = [rid for rid in dto.role_ids if rid in self.signers]
        if departments:
            self.role_picker = discord.ui.Select(
                placeholder="选择执行部门",
                min_values=0,
                max_values=len(departments),
                row=1,
                options=[
                    discord.SelectOption(
                        label=d.name, value=str(d.role_id), default=d.role_id in dto.role_ids
                    )
                    for d in departments
                ],
            )
            self.role_picker.callback = self.pick_roles
            self.add_item(self.role_picker)
        self.category_picker = discord.ui.Select(
            placeholder="选择提案分类（必选）",
            min_values=1,
            max_values=1,
            row=2,
            options=[
                discord.SelectOption(label=c, value=c, default=c == dto.category)
                for c in categories
            ],
        )
        self.category_picker.callback = self.pick_category
        self.add_item(self.category_picker)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if (
            interaction.user.id == self.dto.author_id
            and interaction.guild_id == self.dto.guild_id
            and not self.sent
        ):
            return True
        await interaction.response.send_message("该面板不可用，请重新发起。", ephemeral=True)
        return False

    async def pick_users(self, interaction: discord.Interaction):
        if any(u.bot for u in self.user_picker.values):
            self.dto.user_ids = []
            await interaction.response.send_message(
                "执行成员不能是机器人，请重新选择。", ephemeral=True
            )
            return
        self.dto.user_ids = [u.id for u in self.user_picker.values]
        await interaction.response.defer()

    async def pick_roles(self, interaction: discord.Interaction):
        self.dto.role_ids = [int(v) for v in self.role_picker.values]
        await interaction.response.defer()

    async def pick_category(self, interaction: discord.Interaction):
        self.dto.category = self.category_picker.values[0] if self.category_picker.values else None
        await interaction.response.defer()

    @discord.ui.button(label="确认提交", style=discord.ButtonStyle.primary, row=3)
    async def submit(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.dto.category:
            await interaction.response.send_message("请选择提案分类。", ephemeral=True)
            return
        if not self.dto.user_ids and not self.dto.role_ids:
            await interaction.response.send_message(
                "请至少选择一名成员或一个部门。", ephemeral=True
            )
            return
        text = "、".join(
            [f"<@{uid}>" for uid in self.dto.user_ids]
            + [f"<@&{rid}>" for rid in self.dto.role_ids]
        )
        if len(text) > 100:
            await interaction.response.send_message(
                "执行人标记合计超过 100 字，请减少人数或选择执行部门。", ephemeral=True
            )
            return
        if self.intake_id is None and not RoleGuard.hasRoles(
            interaction, "stewards" if self.dto.is_special else "communityBuilder"
        ):
            await interaction.response.send_message("你当前没有提交权限。", ephemeral=True)
            return
        for rid in self.dto.role_ids:
            signer_id = self.signers.get(rid)
            if (
                not signer_id
                or not interaction.guild
                or not all(interaction.guild.get_role(r) for r in (rid, signer_id))
            ):
                await interaction.response.send_message(
                    "有身份组已失效，请重新选择部门。", ephemeral=True
                )
                return
        if self.sent:
            return
        self.sent = True
        await interaction.response.edit_message(content="已提交处理，请查看返回结果。", view=None)
        self.stop()
        if self.intake_id is None:
            interaction.client.dispatch("intake_submitted", interaction, self.dto)
        else:
            interaction.client.dispatch("intake_edited", interaction, self.intake_id, self.dto)

    @discord.ui.button(label="取消", row=3)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.sent = True
        self.stop()
        await interaction.response.edit_message(content="已取消，未提交更改。", view=None)


async def show_executor_picker(
    interaction: discord.Interaction, dto: IntakeSubmissionDto, intake_id: int | None = None
):
    await interaction.response.defer(ephemeral=True, thinking=True)
    async with UnitOfWork(interaction.client.db_handler) as uow:
        departments = await uow.intake.departments(dto.guild_id)
        valid = [
            d
            for d in departments
            if interaction.guild
            and interaction.guild.get_role(d.role_id)
            and interaction.guild.get_role(d.confirm_role_id)
        ]
        view = ExecutorPicker(
            dto,
            valid,
            intake_id,
            categories_from_config(getattr(interaction.client, "config", None)),
        )
    warning = "有原执行部门已失效，请核对分工后重新选择。\n" if view.missing else ""
    await interaction.followup.send(
        f"{warning}请选择提案分类，以及成员或部门（可同时选择）。"
        "提案人选择本人即确认个人分工。"
        "部门须由有权代表该部门的人另行确认。",
        view=view,
        ephemeral=True,
    )
