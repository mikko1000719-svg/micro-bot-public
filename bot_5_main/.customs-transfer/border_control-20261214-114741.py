# -*- coding: utf-8 -*-
import json
import os
import time
from datetime import timedelta

import discord
from discord import app_commands
from discord.ext import commands

DATA_FILE = os.getenv("BORDER_CONTROL_FILE", "border_control.json")


class BorderControl(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.data = self._load()

    def _load(self):
        if not os.path.exists(DATA_FILE):
            return {"guilds": {}, "global_blacklist": {}}
        try:
            with open(DATA_FILE, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError) as error:
            raise RuntimeError("無法讀取海關資料檔。") from error
        data.setdefault("guilds", {})
        data.setdefault("global_blacklist", {})
        return data

    def _save(self):
        with open(DATA_FILE, "w", encoding="utf-8") as handle:
            json.dump(self.data, handle, ensure_ascii=False, indent=2)

    border = app_commands.Group(name="customs", description="海關入境、黑名單與申訴管理")

    @border.command(name="lobby", description="設定母伺服器入境大廳")
    @app_commands.checks.has_permissions(administrator=True)
    async def lobby(self, interaction: discord.Interaction, channel: discord.TextChannel):
        guild = str(interaction.guild.id)
        self.data["guilds"].setdefault(guild, {})["lobby_channel"] = channel.id
        self._save()
        await interaction.response.send_message(f"✅ 入境大廳已設定為 {channel.mention}", ephemeral=True)

    @border.command(name="blacklist_add", description="將成員加入此伺服器的海關黑名單")
    @app_commands.checks.has_permissions(administrator=True)
    @app_commands.describe(member="要加入黑名單的成員", reason="原因", days="黑名單有效天數，預設 5 天")
    async def blacklist_add(self, interaction: discord.Interaction, member: discord.Member, reason: str = "未通過入境審查", days: int = 5):
        if days < 1:
            await interaction.response.send_message("❌ 有效天數至少為 1 天。", ephemeral=True)
            return
        guild = str(interaction.guild.id)
        entries = self.data["guilds"].setdefault(guild, {}).setdefault("blacklist", {})
        entries[str(member.id)] = {
            "reason": reason,
            "added_by": str(interaction.user.id),
            "expires_at": int(time.time()) + days * 86400,
        }
        self._save()
        await interaction.response.send_message(f"✅ 已加入本伺服器海關黑名單：{member.mention}（{days} 天）", ephemeral=True)

    @border.command(name="blacklist_remove", description="移除此伺服器的海關黑名單成員")
    @app_commands.checks.has_permissions(administrator=True)
    async def blacklist_remove(self, interaction: discord.Interaction, member: discord.Member):
        guild = str(interaction.guild.id)
        entries = self.data["guilds"].setdefault(guild, {}).setdefault("blacklist", {})
        if str(member.id) not in entries:
            await interaction.response.send_message("❌ 該成員不在此伺服器黑名單。", ephemeral=True)
            return
        del entries[str(member.id)]
        self._save()
        await interaction.response.send_message(f"✅ 已移除本伺服器海關黑名單：{member.mention}", ephemeral=True)

    @border.command(name="global_blacklist_add", description="將成員加入跨伺服器全域海關黑名單")
    @app_commands.checks.has_permissions(administrator=True)
    @app_commands.describe(member="要加入全域黑名單的成員", reason="原因", days="有效天數，預設 5 天")
    async def global_blacklist_add(self, interaction: discord.Interaction, member: discord.Member, reason: str = "嚴重違反入境規則", days: int = 5):
        if days < 1:
            await interaction.response.send_message("❌ 有效天數至少為 1 天。", ephemeral=True)
            return
        self.data["global_blacklist"][str(member.id)] = {
            "reason": reason,
            "added_by": str(interaction.user.id),
            "expires_at": int(time.time()) + days * 86400,
        }
        self._save()
        await interaction.response.send_message(f"✅ 已加入全域海關黑名單：{member.mention}（{days} 天）", ephemeral=True)

    @border.command(name="blacklist_list", description="列出目前伺服器與全域海關黑名單")
    @app_commands.checks.has_permissions(administrator=True)
    async def blacklist_list(self, interaction: discord.Interaction):
        now = int(time.time())
        guild_entries = self.data["guilds"].get(str(interaction.guild.id), {}).get("blacklist", {})
        guild_entries = {key: value for key, value in guild_entries.items() if value.get("expires_at", now) > now}
        global_entries = {key: value for key, value in self.data["global_blacklist"].items() if value.get("expires_at", now) > now}
        embed = discord.Embed(title="🛂 海關黑名單", color=discord.Color.red())
        embed.add_field(name="本伺服器", value="\n".join(f"<@{uid}>：{item['reason']}" for uid, item in guild_entries.items()) or "無", inline=False)
        embed.add_field(name="全域", value="\n".join(f"<@{uid}>：{item['reason']}" for uid, item in global_entries.items()) or "無", inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    def _blocked(self, guild_id: int, user_id: int):
        now = int(time.time())
        global_entry = self.data["global_blacklist"].get(str(user_id))
        guild_entry = self.data["guilds"].get(str(guild_id), {}).get("blacklist", {}).get(str(user_id))
        for entry in (global_entry, guild_entry):
            if entry and entry.get("expires_at", now) > now:
                return entry
        return None

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        entry = self._blocked(member.guild.id, member.id)
        if not entry:
            return
        try:
            await member.kick(reason=f"海關黑名單：{entry.get('reason', '未通過審查')}")
        except discord.Forbidden:
            return

        lobby_id = self.data["guilds"].get(str(member.guild.id), {}).get("lobby_channel")
        lobby = member.guild.get_channel(lobby_id) if lobby_id else None
        if lobby:
            try:
                await lobby.send(f"🛂 <@{member.id}> 因海關黑名單已被移出伺服器：{entry.get('reason', '未通過審查')}")
            except discord.HTTPException:
                pass


async def setup(bot):
    await bot.add_cog(BorderControl(bot))
