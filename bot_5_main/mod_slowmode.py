import discord
from discord.ext import commands
from discord import app_commands

class ModSlowmode(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="mod_slowmode", description="設定目前頻道緩速模式（管理員，0-21600 秒）")
    @app_commands.describe(seconds="緩速秒數（0 為關閉，最大 21600）")
    @app_commands.default_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    async def mod_slowmode(self, interaction: discord.Interaction, seconds: int):
        if seconds < 0 or seconds > 21600:
            await interaction.response.send_message("❌ 請輸入 0 到 21600 之間的秒數", ephemeral=True)
            return

        try:
            await interaction.channel.edit(slowmode_delay=seconds, reason=f"{interaction.user} 設定慢速模式")
            if seconds == 0:
                await interaction.response.send_message("⏱ 已關閉本頻道的慢速模式")
            else:
                await interaction.response.send_message(f"⏱ 已將本頻道慢速模式設為 **{seconds}** 秒")
        except Exception as e:
            await interaction.response.send_message(f"❌ 設定失敗：{e}", ephemeral=True)

    @mod_slowmode.error
    async def mod_slowmode_error(self, interaction: discord.Interaction, error):
        if isinstance(error, app_commands.errors.MissingPermissions):
            await interaction.response.send_message("❌ 你沒有權限使用此指令。", ephemeral=True)

async def setup(bot):
    await bot.add_cog(ModSlowmode(bot))
