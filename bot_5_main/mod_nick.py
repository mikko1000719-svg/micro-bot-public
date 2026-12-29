import discord
from discord.ext import commands
from discord import app_commands

class ModNick(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="mod_nick", description="變更成員的暱稱（管理員）")
    @app_commands.describe(member="要變更暱稱的成員", nickname="新暱稱（留空則重設）")
    @app_commands.default_permissions(administrator=True)
    @app_commands.checks.has_permissions(administrator=True)
    async def mod_nick(self, interaction: discord.Interaction, member: discord.Member, nickname: str = None):
        try:
            await member.edit(nick=nickname, reason=f" {interaction.user} Command")
            if nickname:
                await interaction.response.send_message(f" Success {member.mention}  **{nickname}**")
            else:
                await interaction.response.send_message(f"[SWITCH] Success {member.mention} ")
        except Exception as e:
            await interaction.response.send_message(f"❌ 修改暱稱失敗（可能是機器人權限不足）：{e}", ephemeral=True)

    @mod_nick.error
    async def mod_nick_error(self, interaction: discord.Interaction, error):
        if isinstance(error, app_commands.errors.MissingPermissions):
            await interaction.response.send_message("❌ 你沒有權限使用此指令。", ephemeral=True)

async def setup(bot):
    await bot.add_cog(ModNick(bot))
