import discord
from discord.ext import commands
from discord import app_commands

class CmdClear(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="clear", description="刪除頻道中最近 1-100 則訊息")
    @app_commands.describe(amount="要刪除的訊息數量（1-100）")
    @app_commands.checks.has_permissions(manage_messages=True)
    async def clear(self, interaction: discord.Interaction, amount: int):
        if amount < 1 or amount > 100:
            await interaction.response.send_message("❌ 請輸入 1 到 100 之間的數字", ephemeral=True)
            return
            
        #  interaction
        await interaction.response.defer(ephemeral=True)
        
        # ExecuteDelete
        deleted = await interaction.channel.purge(limit=amount)
        
        await interaction.followup.send(f"🧹 已成功刪除 **{len(deleted)}** 則訊息", ephemeral=True)

    @clear.error
    async def clear_error(self, interaction: discord.Interaction, error):
        if isinstance(error, app_commands.errors.MissingPermissions):
            await interaction.response.send_message("❌ 你沒有權限使用此指令。", ephemeral=True)

async def setup(bot):
    await bot.add_cog(CmdClear(bot))