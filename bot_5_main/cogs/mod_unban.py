import discord
from discord.ext import commands
from discord import app_commands

class ModUnban(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="mod_unban", description="以使用者 ID 解除封禁（管理員）")
    @app_commands.describe(user_id="要解除封禁的使用者 ID（純數字）", reason="解除封禁的原因")
    @app_commands.default_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    async def mod_unban(self, interaction: discord.Interaction, user_id: str, reason: str = "Manage"):
        try:
            user_obj = await self.bot.fetch_user(int(user_id))
            await interaction.guild.unban(user_obj, reason=reason)
            await interaction.response.send_message(f"✅ Success `{user_obj.name}` ")
        except ValueError:
            await interaction.response.send_message("❌ Number User ID", ephemeral=True)
        except Exception as e:
            await interaction.response.send_message(f"❌ 解除封鎖失敗（請確認使用者 ID 是否正確）：{e}", ephemeral=True)

    @mod_unban.error
    async def mod_unban_error(self, interaction: discord.Interaction, error):
        if isinstance(error, app_commands.errors.MissingPermissions):
            await interaction.response.send_message("❌ 你沒有權限使用此指令。", ephemeral=True)

async def setup(bot):
    await bot.add_cog(ModUnban(bot))
