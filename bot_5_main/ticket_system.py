import asyncio
import discord
from discord import app_commands
from discord.ext import commands

class TicketSystem(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def notify_owner(self, guild: discord.Guild, user: discord.User, reason: str, channel: discord.TextChannel):
        """ Ticket """
        owner_cog = self.bot.get_cog("OwnerDM")
        if owner_cog and owner_cog.owner_id:
            try:
                owner = await self.bot.fetch_user(owner_cog.owner_id)
                if owner:
                    embed = discord.Embed(
                        title="🎫 新的客服單",
                        description=f"**伺服器：**{guild.name}\n**開單者：**{user.mention} (`{user.id}`)\n**原因：**{reason}\n**頻道：**{channel.mention}",
                        color=discord.Color.gold()
                    )
                    await owner.send(embed=embed)
            except Exception as e:
                print(f"[TicketSystem]  Owner Failed: {e}")

    @app_commands.command(name="report", description="建立私密客服頻道並通知管理員")
    async def report(self, interaction: discord.Interaction, reason: str):
        guild = interaction.guild
        user = interaction.user

        # SettingsChannelPermissionDefaultBot
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(read_messages=False),
            user: discord.PermissionOverwrite(read_messages=True, send_messages=True),
            guild.me: discord.PermissionOverwrite(read_messages=True, send_messages=True, manage_channels=True)
        }

        # ManageManage
        for role in guild.roles:
            if role.permissions.administrator:
                overwrites[role] = discord.PermissionOverwrite(read_messages=True, send_messages=True)

        channel_name = f"ticket-{user.name}"
        ticket_channel = await guild.create_text_channel(name=channel_name, overwrites=overwrites)

        embed = discord.Embed(
            title=" Error",
            description=f"**開單者：**{user.mention}\n**原因：**{reason}\n\n問題處理完成後，請使用 `/close_ticket` 關閉此頻道",
            color=discord.Color.orange()
        )
        await ticket_channel.send(embed=embed)
        await interaction.response.send_message(f"✅ 客服頻道已建立：{ticket_channel.mention}", ephemeral=True)

        # 
        await self.notify_owner(guild, user, reason, ticket_channel)

    @app_commands.command(name="close_ticket", description="關閉並刪除目前的客服頻道")
    async def close_ticket(self, interaction: discord.Interaction):
        if "ticket-" in interaction.channel.name:
            await interaction.response.send_message("🔒 Channel 5 Delete...")
            await asyncio.sleep(5)
            await interaction.channel.delete()
        else:
            await interaction.response.send_message("❌ Command Ticket Channel", ephemeral=True)

async def setup(bot):
    await bot.add_cog(TicketSystem(bot))
