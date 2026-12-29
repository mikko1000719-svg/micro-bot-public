import discord
from discord.ext import commands
from discord import app_commands

class ModWarn(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="mod_warn", description="向成員發送警告私訊（管理員）")
    @app_commands.describe(member="要警告的成員", reason="警告原因")
    @app_commands.default_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    async def mod_warn(self, interaction: discord.Interaction, member: discord.Member, reason: str):
        try:
            embed = discord.Embed(title="⚠️ 伺服器警告", color=discord.Color.orange())
            embed.description = f"你在伺服器 **{interaction.guild.name}** 收到管理員警告"
            embed.add_field(name="警告原因", value=reason)
            await member.send(embed=embed)
            dm_status = "✅ 已私訊通知"
        except discord.Forbidden:
            dm_status = "⚠️ 無法私訊該成員（對方關閉了私訊）"

        await interaction.response.send_message(f"  {member.mention} Warning\n****{reason}\n{dm_status}")

    @mod_warn.error
    async def mod_warn_error(self, interaction: discord.Interaction, error):
        if isinstance(error, app_commands.errors.MissingPermissions):
            await interaction.response.send_message("❌ 你沒有權限使用此指令。", ephemeral=True)

async def setup(bot):
    await bot.add_cog(ModWarn(bot))
