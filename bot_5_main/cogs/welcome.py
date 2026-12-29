import os
import json
import discord
from discord import app_commands
from discord.ext import commands

DATA_FILE = "welcome.json"

class Welcome(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.channels = self.load_data()

    def load_data(self):
        if os.path.exists(DATA_FILE):
            with open(DATA_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        return {}

    def save_data(self):
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(self.channels, f, indent=4)

    greeting = app_commands.Group(name="greeting", description="歡迎與告別訊息設定")

    @greeting.command(name="welcome", description="設定歡迎訊息頻道")
    @app_commands.checks.has_permissions(administrator=True)
    async def set_welcome(self, interaction: discord.Interaction, channel: discord.TextChannel):
        guild_id = str(interaction.guild.id)
        self.channels[guild_id] = channel.id
        self.save_data()
        await interaction.response.send_message(f"✅ AutoChannelSuccessSettings {channel.mention}", ephemeral=True)

    @greeting.command(name="farewell", description="設定告別訊息頻道")
    @app_commands.checks.has_permissions(administrator=True)
    async def set_farewell_combined(self, interaction: discord.Interaction, channel: discord.TextChannel):
        farewell_file = os.getenv("FAREWELL_FILE", "farewell.json")
        channels = {}
        if os.path.exists(farewell_file):
            with open(farewell_file, "r", encoding="utf-8") as handle:
                channels = json.load(handle)
        channels[str(interaction.guild.id)] = channel.id
        with open(farewell_file, "w", encoding="utf-8") as handle:
            json.dump(channels, handle, ensure_ascii=False, indent=4)
        await interaction.response.send_message(f"✅ 告別頻道已設定為 {channel.mention}", ephemeral=True)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        guild_id = str(member.guild.id)
        if guild_id in self.channels:
            channel = self.bot.get_channel(self.channels[guild_id])
            if channel:
                embed = discord.Embed(
                    title="🎉 ",
                    description=f" {member.mention}  **{member.guild.name}**",
                    color=discord.Color.green()
                )
                embed.set_thumbnail(url=member.display_avatar.url)
                await channel.send(embed=embed)

async def setup(bot):
    await bot.add_cog(Welcome(bot))