import discord
from discord.ext import commands
from discord import app_commands

class ModCheck(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="mod_check", description="查看成員在目前頻道的關鍵權限")
    @app_commands.describe(member="要檢查權限的成員")
    @app_commands.default_permissions(manage_roles=True)
    @app_commands.checks.has_permissions(manage_roles=True)
    async def mod_check(self, interaction: discord.Interaction, member: discord.Member):
        channel = interaction.channel
        permissions = channel.permissions_for(member)
        
        embed = discord.Embed(title=f"🛡️ 權限檢查：{member.display_name}", color=discord.Color.blue())
        embed.add_field(name="發送訊息", value="✅ 可以" if permissions.send_messages else "❌ 不行", inline=True)
        embed.add_field(name="嵌入連結", value="✅ 可以" if permissions.embed_links else "❌ 不行", inline=True)
        embed.add_field(name="上傳檔案", value="✅ 可以" if permissions.attach_files else "❌ 不行", inline=True)
        embed.add_field(name="新增反應", value="✅ 可以" if permissions.add_reactions else "❌ 不行", inline=True)
        
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @mod_check.error
    async def mod_check_error(self, interaction: discord.Interaction, error):
        if isinstance(error, app_commands.errors.MissingPermissions):
            await interaction.response.send_message("❌ 你沒有權限使用此指令。", ephemeral=True)

async def setup(bot):
    await bot.add_cog(ModCheck(bot))