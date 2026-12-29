import discord
from discord.ext import commands
from discord import app_commands

# 1.  5.0 
class WeiGuoSettingsSelect(discord.ui.Select):
    def __init__(self):
        options = [
            discord.SelectOption(label="頻道設定", description="設置功能", emoji="📢", value="wg_channel"),
            discord.SelectOption(label="防護機制", description="說明防護機制", emoji="[BOLT]", value="wg_mechanism"),
            discord.SelectOption(label="白名單", description="受信任的成員", emoji="🛡️", value="wg_whitelist"),
            discord.SelectOption(label="系統狀態", description="查看防護運作狀態", emoji="📊", value="wg_status")
        ]
        super().__init__(placeholder="請選擇要查看的設定類別…", min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        selected = self.values[0]
        
        if selected == "wg_channel":
            embed = discord.Embed(title="📢 微國機器人 5.0 - 頻道設定", description="請使用相關指令，指定警告訊息要發送到哪個頻道。", color=discord.Color.blue())
            await interaction.response.send_message(embed=embed, ephemeral=True)
        elif selected == "wg_mechanism":
            embed = discord.Embed(title="⚡ 微國機器人 5.0 - 防護機制", description="機器人會自動偵測並處理可疑行為。", color=discord.Color.orange())
            await interaction.response.send_message(embed=embed, ephemeral=True)
        elif selected == "wg_whitelist":
            embed = discord.Embed(title="🛡️ 微國機器人 5.0 - 白名單", description="白名單成員不受防護機制限制，由管理員管理。", color=discord.Color.green())
            await interaction.response.send_message(embed=embed, ephemeral=True)
        elif selected == "wg_status":
            embed = discord.Embed(title="📊 微國機器人 5.0 - 系統狀態", description="防護系統運作狀態：✅ 已啟動", color=discord.Color.purple())
            await interaction.response.send_message(embed=embed, ephemeral=True)

# 2. Interface View
class WeiGuoShieldView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=180)
        self.add_item(WeiGuoSettingsSelect())

# 3. Command
class WeiGuoShield(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="weiguosetup", description="開啟防護系統的設定面板（管理伺服器權限）")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def weiguosetup(self, interaction: discord.Interaction):
        embed = discord.Embed(
            title="🛡️ 微國機器人 5.0｜安全防護",
            description=(
                "**歡迎使用微國機器人 5.0 安全防護系統**\n"
                "1. 防護預設為 **關閉**\n"
                "2. 請先設定接收警告的頻道\n"
                "3. 可自動處理可疑的機器人\n"
                "4. 由微國機器人 5.0 執行防護\n\n"
                "請使用下方選單查看各項設定"
            ),
            color=discord.Color.from_rgb(47, 49, 54)
        )
        embed.set_footer(text=f"Bot 5.0 System • {interaction.user.display_name}", icon_url=interaction.user.display_avatar.url)
        
        view = WeiGuoShieldView()
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

    @weiguosetup.error
    async def weiguosetup_error(self, interaction: discord.Interaction, error):
        if isinstance(error, app_commands.errors.MissingPermissions):
            await interaction.response.send_message("❌ 你需要「管理伺服器」權限才能使用此指令。", ephemeral=True)

async def setup(bot):
    await bot.add_cog(WeiGuoShield(bot))