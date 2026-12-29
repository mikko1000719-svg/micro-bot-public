import discord
from discord.ext import commands
from discord import app_commands
from datetime import timedelta

class ModManage(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="mute", description="禁言成員指定分鐘數（管理員）")
    @app_commands.describe(member="要禁言的成員", minutes="禁言時長（分鐘）", reason="禁言原因")
    @app_commands.default_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    async def mute(self, interaction: discord.Interaction, member: discord.Member, minutes: int, reason: str = ""):
        if member.top_role >= interaction.user.top_role:
            await interaction.response.send_message("❌ 你無法對身分組不低於自己的成員執行此操作", ephemeral=True)
            return

        await interaction.response.defer()
        try:
            duration = timedelta(minutes=minutes)
            await member.timeout(duration, reason=reason)
            embed = discord.Embed(
                title="🔇 已禁言",
                description=f"已禁言 {member.mention} **{minutes}** 分鐘\n原因：`{reason}`",
                color=discord.Color.orange()
            )
            await interaction.followup.send(embed=embed)
        except Exception as e:
            await interaction.followup.send(f"❌ 操作失敗：{e}", ephemeral=True)

    @app_commands.command(name="unmute", description="解除成員的禁言（管理員）")
    @app_commands.describe(member="要解除禁言的成員")
    @app_commands.default_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    async def unmute(self, interaction: discord.Interaction, member: discord.Member):
        try:
            await member.timeout(None, reason="解除禁言")
            embed = discord.Embed(
                title="🔊 已解除禁言",
                description=f"已解除 {member.mention} 的禁言",
                color=discord.Color.green()
            )
            await interaction.response.send_message(embed=embed)
        except Exception as e:
            await interaction.response.send_message(f"❌ 操作失敗：{e}", ephemeral=True)

    # ErrorProcess
    @mute.error
    @unmute.error
    async def mod_manage_error(self, interaction: discord.Interaction, error):
        if isinstance(error, app_commands.errors.MissingPermissions):
            await interaction.response.send_message("❌ 你沒有權限使用此指令。", ephemeral=True)

async def setup(bot):
    await bot.add_cog(ModManage(bot))
