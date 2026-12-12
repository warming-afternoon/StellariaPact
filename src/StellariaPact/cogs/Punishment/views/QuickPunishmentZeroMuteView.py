from typing import TYPE_CHECKING

import discord

from ..qo import SubmitQuickPunishmentQo

if TYPE_CHECKING:
    from ..PunishmentCog import PunishmentCog


class QuickPunishmentZeroMuteView(discord.ui.View):
    """累计处罚改成 0 分钟时要求再次确认。"""

    def __init__(self, cog: "PunishmentCog", qo: SubmitQuickPunishmentQo):
        """保存待执行的处罚参数，确认后原样提交。"""
        super().__init__(timeout=120)
        self.cog = cog
        self.qo = qo
        self._handled = False

    def _mark_handled(self) -> bool:
        """标记本次确认已处理，重复点击时返回 False。"""
        if self._handled:
            return False
        self._handled = True
        return True

    @discord.ui.button(label="确认不禁言", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        """确认后执行不禁言的累计处罚。"""
        if not self._mark_handled():
            if not interaction.response.is_done():
                await interaction.response.send_message(
                    "该确认已处理，请勿重复点击。", ephemeral=True
                )
            return
        # 单次编辑同时完成 ACK 与移除按钮，避免二次点击无人应答
        await interaction.response.edit_message(
            content="已确认，正在执行不禁言累计处罚…", view=None
        )
        self.stop()
        await self.cog.execute_quick_punishment(interaction, self.qo)

    @discord.ui.button(label="取消", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        """取消本次处罚，不写任何记录。"""
        if not self._mark_handled():
            if not interaction.response.is_done():
                await interaction.response.send_message(
                    "该确认已处理，请勿重复点击。", ephemeral=True
                )
            return
        await interaction.response.edit_message(content="已取消本次处罚。", view=None)
