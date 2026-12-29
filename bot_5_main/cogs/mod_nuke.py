# -*- coding: utf-8 -*-
import discord
from discord.ext import commands
from discord import app_commands


def is_guild_admin():
    """伺服器管理員（administrator 或 manage_guild）才能使用"""
    async def predicate(interaction: discord.Interaction) -> bool:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            return False
        perms = interaction.user.guild_permissions
        return perms.administrator or perms.manage_guild
    return app_commands.check(predicate)


class NukeConfirmView(discord.ui.View):
    """mod_nuke 二次確認視窗：只有指令使用者本人可以操作"""
    def __init__(self, author):
        super().__init__(timeout=30)
        self.author = author
        self.confirmed = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user != self.author:
            await interaction.response.send_message("❌ 只有指令使用者本人才能操作此確認視窗。", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="✅ 確認重建頻道", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.confirmed = True
        self.stop()
        await interaction.response.defer()

    @discord.ui.button(label="❌ 取消", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.confirmed = False
        self.stop()
        await interaction.response.defer()


class ModNuke(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="mod_nuke", description="重建目前頻道（複製後刪除原頻道，需伺服器管理員權限並二次確認）")
    @app_commands.default_permissions(administrator=True)
    @is_guild_admin()
    async def mod_nuke(self, interaction: discord.Interaction):
        channel = interaction.channel
        if not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message("❌ 此指令僅能在文字頻道使用。", ephemeral=True)
            return

        # [安全] 執行前二次確認，避免誤觸
        view = NukeConfirmView(interaction.user)
        await interaction.response.send_message(
            f"⚠️ **確定要重建（Nuke）頻道 {channel.mention} 嗎？**\n\n"
            "此操作會複製頻道後刪除原頻道，**原頻道的所有訊息將被清除且無法復原**。\n\n"
            "請在 30 秒內按下確認或取消。",
            ephemeral=True,
            view=view,
        )
        await view.wait()

        if view.confirmed is not True:
            await interaction.followup.send("✅ 已取消，頻道未做任何變動。", ephemeral=True)
            return

        try:
            new_channel = await channel.clone(reason=f"{interaction.user} 使用 mod_nuke 指令重建頻道")
            await new_channel.edit(position=channel.position)
            await channel.delete(reason="mod_nuke 指令：刪除原頻道")
            try:
                await new_channel.send(f"💥 頻道已由 {interaction.user.mention} 重建完成。")
            except Exception:
                pass
        except Exception as e:
            print(f"[mod_nuke] 重建頻道失敗: {e}")
            try:
                await interaction.followup.send(f"❌ 重建頻道失敗：{e}", ephemeral=True)
            except Exception:
                pass

    @mod_nuke.error
    async def mod_nuke_error(self, interaction: discord.Interaction, error):
        if isinstance(error, app_commands.errors.CheckFailure):
            msg = "❌ 你需要伺服器「管理員」或「管理伺服器」權限才能使用此指令。"
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)


async def setup(bot):
    await bot.add_cog(ModNuke(bot))
