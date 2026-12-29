import discord
from discord.ext import commands
from discord import app_commands

class ModVCMute(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="mod_vcmute", description="將語音頻道中的成員靜音或取消靜音（管理員）")
    @app_commands.describe(member="目標成員", mute="True 靜音，False 取消靜音")
    @app_commands.default_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    async def mod_vcmute(self, interaction: discord.Interaction, member: discord.Member, mute: bool):
        if not member.voice or not member.voice.channel:
            await interaction.response.send_message("❌ 該成員目前不在任何語音頻道中", ephemeral=True)
            return

        try:
            await member.edit(mute=mute, reason=f"{interaction.user} 設定語音靜音")
            action = "伺服器靜音" if mute else "取消伺服器靜音"
            await interaction.response.send_message(f"✅ 已對 {member.mention} 執行 **{action}**", ephemeral=True)
        except Exception as e:
            await interaction.response.send_message(f"❌ 設定失敗：{e}", ephemeral=True)

    @mod_vcmute.error
    async def mod_vcmute_error(self, interaction: discord.Interaction, error):
        if isinstance(error, app_commands.errors.MissingPermissions):
            await interaction.response.send_message("❌ 你沒有權限使用此指令。", ephemeral=True)

async def setup(bot):
    await bot.add_cog(ModVCMute(bot))
