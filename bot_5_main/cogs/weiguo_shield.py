import discord
from discord.ext import commands
from discord import app_commands

# 1.  5.0 
class WeiGuoSettingsSelect(discord.ui.Select):
    def __init__(self, bot):
        self.bot = bot
        options = [
            discord.SelectOption(label="頻道設定", description="查看管理頻道設定說明", emoji="📢", value="wg_channel"),
            discord.SelectOption(label="防護機制", description="查看反機器人防護狀態", emoji="⚡", value="wg_mechanism"),
            discord.SelectOption(label="白名單", description="查看受信任成員", emoji="🛡️", value="wg_whitelist"),
            discord.SelectOption(label="系統狀態", description="查看防護模組狀態", emoji="📊", value="wg_status")
        ]
        super().__init__(placeholder="請選擇要查看的設定類別…", min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message("此面板只能在伺服器中使用。", ephemeral=True)
            return

        selected = self.values[0]
        antibot = self.bot.get_cog("ModAntiBot")
        enabled = antibot.is_enabled(guild.id) if antibot else False
        state = "✅ 已開啟" if enabled else "⏸️ 已關閉"

        if selected == "wg_channel":
            title = "📢 頻道設定"
            description = "反機器人功能目前不會發送告警訊息；請在管理員可見的頻道使用防護指令。"
            color = discord.Color.blue()
        elif selected == "wg_mechanism":
            title = "⚡ 反機器人防護"
            description = f"目前狀態：{state}\n使用 `/mod_antibot` 開啟或關閉。開啟後，新加入的機器人會被踢出；白名單中的機器人不會被踢。"
            color = discord.Color.orange()
        elif selected == "wg_whitelist":
            whitelist = self.bot.get_cog("ModWhitelist")
            try:
                entries = whitelist.get_guild_entries(guild.id) if whitelist else {}
            except (OSError, ValueError, RuntimeError):
                await interaction.response.send_message("❌ 無法讀取白名單檔案，請管理員檢查機器人日誌。", ephemeral=True)
                return
            members = [f"<@{user_id}>" for user_id in entries]
            title = "🛡️ 白名單"
            description = "\n".join(members) if members else "目前沒有白名單成員。"
            description += "\n使用 `/whitelist_add`、`/whitelist_remove` 管理。"
            color = discord.Color.green()
        else:
            title = "📊 防護系統狀態"
            description = f"反機器人模組：{'✅ 已載入' if antibot else '❌ 未載入'}\n反機器人防護：{state}"
            color = discord.Color.purple()

        embed = discord.Embed(title=title, description=description, color=color)
        await interaction.response.send_message(embed=embed, ephemeral=True)

# 2. Interface View
class WeiGuoShieldView(discord.ui.View):
    def __init__(self, bot):
        super().__init__(timeout=180)
        self.add_item(WeiGuoSettingsSelect(bot))

# 3. Command
class WeiGuoShield(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="weiguosetup", description="開啟防護系統的設定面板（管理伺服器權限）")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def weiguosetup(self, interaction: discord.Interaction):
        embed = discord.Embed(
            title="🛡️ Bot 5.0 | SecurityDefense",
            description=(
                "微國機器人防護面板（反機器人功能預設關閉）。\n"
                "使用下方選單查看目前狀態與白名單；透過 `/mod_antibot` 開關防護，"
                "並使用 `/whitelist_add`、`/whitelist_remove` 管理信任成員。"
            ),
            color=discord.Color.from_rgb(47, 49, 54)
        )
        embed.set_footer(text=f"Bot 5.0 System • {interaction.user.display_name}", icon_url=interaction.user.display_avatar.url)
        
        view = WeiGuoShieldView(self.bot)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

    @weiguosetup.error
    async def weiguosetup_error(self, interaction: discord.Interaction, error):
        if isinstance(error, app_commands.errors.MissingPermissions):
            await interaction.response.send_message("❌ 你需要「管理伺服器」權限才能使用防護面板。", ephemeral=True)

async def setup(bot):
    await bot.add_cog(WeiGuoShield(bot))