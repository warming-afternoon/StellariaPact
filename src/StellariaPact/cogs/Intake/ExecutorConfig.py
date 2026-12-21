import discord
from discord import app_commands
from discord.ext import commands
from sqlalchemy.exc import IntegrityError

from StellariaPact.models import IntakeDepartment
from StellariaPact.share.auth.RoleGuard import RoleGuard
from StellariaPact.share.enums import LogOperationType
from StellariaPact.share.UnitOfWork import UnitOfWork


class ExecutorConfig(commands.GroupCog, group_name="执行人", group_description="管理执行部门"):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="添加", description="配置执行部门。重复选择同一身份组会更新配置")
    @app_commands.guild_only()
    @app_commands.rename(name="名称", role="执行身份组", signer="确认身份组")
    @app_commands.describe(signer="留空则由执行身份组成员本人确认")
    @RoleGuard.requireRoles("stewards")
    async def add(
        self,
        interaction: discord.Interaction,
        name: app_commands.Range[str, 1, 40],
        role: discord.Role,
        signer: discord.Role | None = None,
    ):
        name = name.strip()
        if not name or any(c in name for c in "\n\r"):
            await interaction.response.send_message("请填写单行部门名称。", ephemeral=True)
            return
        await self.configure(interaction, role, name, signer or role)

    @app_commands.command(name="移除", description="取消该身份组的执行部门配置")
    @app_commands.guild_only()
    @app_commands.rename(role="执行身份组")
    @RoleGuard.requireRoles("stewards")
    async def remove(self, interaction: discord.Interaction, role: discord.Role):
        await self.configure(interaction, role, None, None)

    async def configure(self, interaction, role, name, signer):
        if any(r.guild.id != interaction.guild_id or r.is_default() for r in (role, signer) if r):
            await interaction.response.send_message("请选择本服非全员身份组。", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        try:
            async with UnitOfWork(self.bot.db_handler) as uow:
                entries = await uow.intake.departments(interaction.guild_id)
                entry = next((x for x in entries if x.role_id == role.id), None)
                if signer:
                    if not entry and len(entries) >= 25:
                        await interaction.followup.send(
                            "部门选择菜单最多支持 25 项。", ephemeral=True
                        )
                        return
                    entry = entry or IntakeDepartment(
                        guild_id=interaction.guild_id, role_id=role.id
                    )
                    entry.name = name
                    entry.confirm_role_id = signer.id
                    uow.session.add(entry)
                    result = f"已设置 {name}，执行 {role.mention}，确认 {signer.mention}。"
                elif entry:
                    await uow.session.delete(entry)
                    result = f"已移除 {entry.name}（{role.mention}）。"
                else:
                    await interaction.followup.send("该身份组尚未配置。", ephemeral=True)
                    return
                await uow.operation_log.log_operation(
                    operator_id=interaction.user.id,
                    operator_name=interaction.user.name,
                    operator_display_name=interaction.user.display_name,
                    op_type=LogOperationType.INTAKE,
                    action="set_department" if signer else "remove_department",
                    target_type="intake_department",
                    target_id=role.id,
                    guild_id=interaction.guild_id,
                    detail=result,
                )
        except IntegrityError:
            result = "部门名称或身份组已被使用，请检查配置后重试。"
        await interaction.followup.send(
            result, ephemeral=True, allowed_mentions=discord.AllowedMentions.none()
        )

    @app_commands.command(name="列表", description="查看本服执行部门及确认身份组")
    @app_commands.guild_only()
    @RoleGuard.requireRoles("stewards")
    async def list_departments(self, interaction: discord.Interaction):
        async with UnitOfWork(self.bot.db_handler) as uow:
            entries = await uow.intake.departments(interaction.guild_id)
            lines = [f"{d.name} · <@&{d.role_id}> → <@&{d.confirm_role_id}>" for d in entries]
        await interaction.response.send_message(
            embed=discord.Embed(
                title="执行部门 · 执行身份组 → 确认身份组",
                description="\n".join(lines) or "尚未配置部门。",
            ),
            ephemeral=True,
        )
