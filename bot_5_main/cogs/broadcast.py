import discord
from discord.ext import commands
from discord import app_commands

class Broadcast(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        # Save ID 
        self.opt_out_users = set()

    @app_commands.command(name="optout", description="切換是否接收機器人的廣播私訊")
    async def optout(self, interaction: discord.Interaction):
        user_id = interaction.user.id
        if user_id in self.opt_out_users:
            self.opt_out_users.remove(user_id)
            await interaction.response.send_message("✅ You will now receive bot broadcasts", ephemeral=True)
        else:
            self.opt_out_users.add(user_id)
            await interaction.response.send_message("✅ You will no longer receive bot broadcasts", ephemeral=True)

    @app_commands.command(name="broadcast", description="向全伺服器成員發送廣播私訊（管理員）")
    @app_commands.describe(message="要廣播的訊息內容")
    @app_commands.checks.has_permissions(administrator=True)
    async def broadcast(self, interaction: discord.Interaction, message: str):
        await interaction.response.defer(ephemeral=True)
        
        guild = interaction.guild
        success_count = 0
        skip_count = 0

        embed = discord.Embed(
            title="📢 Bot 5.0",
            description=message,
            color=discord.Color.gold()
        )
        embed.set_footer(text=f"Server{guild.name}")

        for member in guild.members:
            if member.bot:
                continue
            if member.id in self.opt_out_users:
                skip_count += 1
                continue
            
            try:
                await member.send(embed=embed)
                success_count += 1
            except Exception:
                # Function
                skip_count += 1

        await interaction.followup.send(
            f"✅ 廣播已發送\n- 成功：**{success_count}**\n- 失敗／略過：**{skip_count}**",
            ephemeral=True
        )

    @broadcast.error
    async def broadcast_error(self, interaction: discord.Interaction, error):
        if isinstance(error, app_commands.errors.MissingPermissions):
            await interaction.response.send_message("❌ 你沒有權限使用此指令。", ephemeral=True)

async def setup(bot):
    await bot.add_cog(Broadcast(bot))