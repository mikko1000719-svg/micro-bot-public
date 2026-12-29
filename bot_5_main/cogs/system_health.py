# -*- coding: utf-8 -*-
import os
import shutil

import discord
from discord import app_commands
from discord.ext import commands


class SystemHealth(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    health = app_commands.Group(name="health", description="機器人健康與環境狀態")

    @health.command(name="ping", description="查看延遲與基本執行狀態")
    async def ping(self, interaction: discord.Interaction):
        latency = round(self.bot.latency * 1000)
        await interaction.response.send_message(f"🏓 延遲：{latency} ms", ephemeral=True)

    @health.command(name="env", description="檢查必要環境變數與本機工具")
    @app_commands.checks.has_permissions(administrator=True)
    async def env_check(self, interaction: discord.Interaction):
        required = {
            "DISCORD_TOKEN": bool(os.getenv("DISCORD_TOKEN")),
            "GEMINI_KEYS": bool(os.getenv("GEMINI_KEYS") or os.getenv("GEMINI_API_KEY")),
            "GEMINI_DM_KEYS": bool(os.getenv("GEMINI_DM_KEYS")),
        }
        ffmpeg = shutil.which("ffmpeg") is not None
        embed = discord.Embed(title="🩺 機器人健康檔案", color=discord.Color.green())
        for name, configured in required.items():
            embed.add_field(name=name, value="✅ 已設定" if configured else "❌ 未設定", inline=True)
        embed.add_field(name="FFmpeg", value="✅ 已安裝" if ffmpeg else "❌ 未安裝", inline=True)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @health.command(name="permission", description="檢查指定成員在目前頻道的關鍵權限")
    @app_commands.checks.has_permissions(administrator=True)
    async def permission_check(self, interaction: discord.Interaction, member: discord.Member):
        channel = interaction.channel
        permissions = channel.permissions_for(member)
        embed = discord.Embed(title=f"🛡️ 權限檢查：{member.display_name}", color=discord.Color.blue())
        embed.add_field(name="傳送訊息", value="✅" if permissions.send_messages else "❌", inline=True)
        embed.add_field(name="嵌入連結", value="✅" if permissions.embed_links else "❌", inline=True)
        embed.add_field(name="附加檔案", value="✅" if permissions.attach_files else "❌", inline=True)
        embed.add_field(name="新增反應", value="✅" if permissions.add_reactions else "❌", inline=True)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @health.command(name="keepalive", description="確認 Bot 與語音／音樂模組執行狀態")
    @app_commands.checks.has_permissions(administrator=True)
    async def keepalive(self, interaction: discord.Interaction):
        custom_voice = self.bot.get_cog("CustomVoice") is not None
        music = self.bot.get_cog("Music") is not None
        ai_chat = self.bot.get_cog("AIChat") is not None
        embed = discord.Embed(title="💓 Keepalive", color=discord.Color.green())
        embed.add_field(name="Gateway", value="✅ 已連線" if self.bot.is_ready() else "❌ 未就緒", inline=True)
        embed.add_field(name="AI", value="✅ 已載入" if ai_chat else "❌ 未載入", inline=True)
        embed.add_field(name="語音 AI", value="✅ 已載入" if custom_voice else "❌ 未載入", inline=True)
        embed.add_field(name="音樂", value="✅ 已載入" if music else "❌ 未載入", inline=True)
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot):
    await bot.add_cog(SystemHealth(bot))
