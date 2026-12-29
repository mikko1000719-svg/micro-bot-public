import discord
import random
from discord.ext import commands
from discord import app_commands

class ToolChoose(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="choose", description="從多個選項中隨機選一個")
    @app_commands.describe(options="選項，用逗號或空格分隔")
    async def choose(self, interaction: discord.Interaction, options: str):
        raw_list = options.replace("，", ",").replace("、", ",").replace(" ", ",")
        choices = [item.strip() for item in raw_list.split(",") if item.strip()]
        if len(choices) < 2:
            await interaction.response.send_message("❌ 請至少輸入兩個選項（用逗號或空格分隔）", ephemeral=True)
            return
        selected = random.choice(choices)
        embed = discord.Embed(title="🎲 隨機選擇", color=discord.Color.purple())
        embed.add_field(name="選項", value="、".join(choices), inline=False)
        embed.add_field(name="選擇結果", value=f"🎯 **{selected}**", inline=False)
        await interaction.response.send_message(embed=embed)

async def setup(bot):
    await bot.add_cog(ToolChoose(bot))