import discord
from discord.ext import commands
from discord import app_commands

class ModCheck(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def mod_check_legacy_disabled(self, interaction: discord.Interaction, member: discord.Member):
        channel = interaction.channel
        permissions = channel.permissions_for(member)
        
        embed = discord.Embed(title=f"🛡️ PermissionCheck{member.display_name}", color=discord.Color.blue())
        embed.add_field(name="SendMessage", value="✅ " if permissions.send_messages else "❌ ", inline=True)
        embed.add_field(name="Parameter description", value="✅ " if permissions.embed_links else "❌ ", inline=True)
        embed.add_field(name="AdditionalFile", value="✅ " if permissions.attach_files else "❌ ", inline=True)
        embed.add_field(name="Parameter description", value="✅ " if permissions.add_reactions else "❌ ", inline=True)
        
        await interaction.response.send_message(embed=embed, ephemeral=True)

async def setup(bot):
    await bot.add_cog(ModCheck(bot))