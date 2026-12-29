import discord
from discord.ext import commands
from discord import app_commands

class ToolAvatar(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="avatar", description="查看成員頭像與圖片連結")
    @app_commands.describe(member="要查看頭像的成員（預設為自己）")
    async def avatar(self, interaction: discord.Interaction, member: discord.Member = None):
        target = member or interaction.user
        avatar_url = target.display_avatar.url
        embed = discord.Embed(title=target.display_name, color=target.color)
        embed.description = f"[開啟頭像圖片]({avatar_url})"
        embed.set_image(url=avatar_url)
        await interaction.response.send_message(embed=embed)

async def setup(bot):
    await bot.add_cog(ToolAvatar(bot))