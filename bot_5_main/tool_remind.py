import discord
import asyncio
from discord.ext import commands
from discord import app_commands

class ToolRemind(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="remind", description="在指定分鐘數後提醒你（1-1440）")
    @app_commands.describe(minutes="幾分鐘後提醒（1-1440）", content="提醒的內容")
    async def remind(self, interaction: discord.Interaction, minutes: int, content: str):
        if minutes < 1 or minutes > 1440:
            await interaction.response.send_message("❌ 請輸入 1 到 1440 分鐘之間的數字（最多 24 小時）", ephemeral=True)
            return

        await interaction.response.send_message(f"⏰ 好的，**{minutes}** 分鐘後會提醒你：`{content}`", ephemeral=True)

        # Sync
        await asyncio.sleep(minutes * 60)

        try:
            embed = discord.Embed(title="⏰ ", description=content, color=discord.Color.gold())
            await interaction.user.send(embed=embed)
        except Exception:
            # Channel
            try:
                await interaction.channel.send(f"{interaction.user.mention} ⏰ {content}")
            except Exception:
                pass

async def setup(bot):
    await bot.add_cog(ToolRemind(bot))