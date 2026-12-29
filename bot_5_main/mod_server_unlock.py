import discord
from discord.ext import commands
from discord import app_commands

class ModServerUnlock(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="mod_server_unlock", description="解除全伺服器頻道的鎖定（管理員）")
    @app_commands.default_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    async def mod_server_unlock(self, interaction: discord.Interaction):
        await interaction.response.send_message("🔓 **開始解鎖伺服器…**", ephemeral=True)
        
        unlocked_count = 0
        for channel in interaction.guild.text_channels:
            overwrite = channel.overwrites_for(interaction.guild.default_role)
            if overwrite.send_messages is False:
                overwrite.send_messages = None
                try:
                    await channel.set_permissions(interaction.guild.default_role, overwrite=overwrite, reason="ManageServer")
                    unlocked_count += 1
                except discord.Forbidden:
                    continue

        await interaction.followup.send(f"✅ 伺服器解鎖完成，共解鎖 **{unlocked_count}** 個頻道")

    @mod_server_unlock.error
    async def mod_server_unlock_error(self, interaction: discord.Interaction, error):
        if isinstance(error, app_commands.errors.MissingPermissions):
            await interaction.response.send_message("❌ 你沒有權限使用此指令。", ephemeral=True)

async def setup(bot):
    await bot.add_cog(ModServerUnlock(bot))
