# -*- coding: utf-8 -*-
import json
import logging
import os

import discord
from discord.ext import commands
from discord import app_commands


logger = logging.getLogger(__name__)
SETTINGS_FILE = os.getenv("ANTIBOT_SETTINGS_FILE", "antibot_settings.json")
WHITELIST_FILE = os.getenv("WHITELIST_FILE", "whitelist.json")


def has_administrator():
    """僅伺服器管理員可以使用"""
    async def predicate(interaction: discord.Interaction) -> bool:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            return False
        return interaction.user.guild_permissions.administrator
    return app_commands.check(predicate)


class ModAntiBot(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.antibot_enabled = self._load_settings()

    def _load_settings(self):
        if not os.path.exists(SETTINGS_FILE):
            return {}
        try:
            with open(SETTINGS_FILE, "r", encoding="utf-8") as settings_file:
                data = json.load(settings_file)
        except (OSError, json.JSONDecodeError) as error:
            logger.exception("Unable to read anti-bot settings file: %s", SETTINGS_FILE)
            raise RuntimeError(f"無法讀取防護設定檔 {SETTINGS_FILE}。") from error
        if not isinstance(data, dict):
            raise RuntimeError(f"防護設定檔 {SETTINGS_FILE} 格式錯誤。")
        settings = {}
        for guild_id, enabled in data.items():
            if not isinstance(enabled, bool):
                raise RuntimeError(f"防護設定檔 {SETTINGS_FILE} 包含無效設定。")
            try:
                settings[int(guild_id)] = enabled
            except (TypeError, ValueError) as error:
                raise RuntimeError(f"防護設定檔 {SETTINGS_FILE} 包含無效伺服器 ID。") from error
        return settings

    def is_enabled(self, guild_id):
        return self.antibot_enabled.get(guild_id, False)

    def _save_guild_setting(self, guild_id, enabled):
        updated = dict(self.antibot_enabled)
        updated[guild_id] = enabled
        with open(SETTINGS_FILE, "w", encoding="utf-8") as settings_file:
            json.dump({str(key): value for key, value in updated.items()}, settings_file, ensure_ascii=False, indent=2)
        self.antibot_enabled = updated

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        if not member.bot or not self.is_enabled(member.guild.id):
            return

        try:
            with open(WHITELIST_FILE, "r", encoding="utf-8") as whitelist_file:
                whitelist = json.load(whitelist_file)
        except FileNotFoundError:
            whitelist = {}
        except (OSError, json.JSONDecodeError):
            logger.exception("Unable to read whitelist; skipping automatic kick for guild_id=%s", member.guild.id)
            return

        if not isinstance(whitelist, dict):
            logger.error("Whitelist has invalid format; skipping automatic kick for guild_id=%s", member.guild.id)
            return
        guild_entries = whitelist.get(str(member.guild.id), {})
        if not isinstance(guild_entries, dict):
            logger.error("Guild whitelist has invalid format; skipping automatic kick for guild_id=%s", member.guild.id)
            return
        if str(member.id) in guild_entries:
            logger.info("Allowed whitelisted bot: guild_id=%s user_id=%s", member.guild.id, member.id)
            return

        try:
            await member.kick(reason="[反機器人系統] 自動偵測到未列入白名單的機器人")
            logger.warning("Kicked unallowlisted bot: guild_id=%s user_id=%s", member.guild.id, member.id)
        except discord.Forbidden:
            logger.exception("Missing permission to kick bot: guild_id=%s user_id=%s", member.guild.id, member.id)
        except discord.HTTPException:
            logger.exception("Discord API failed to kick bot: guild_id=%s user_id=%s", member.guild.id, member.id)

    async def set_antibot(self, interaction: discord.Interaction, enable: bool):
        try:
            self._save_guild_setting(interaction.guild.id, enable)
        except OSError:
            logger.exception("Unable to save anti-bot setting: guild_id=%s", interaction.guild.id)
            await interaction.response.send_message("❌ 無法儲存防護設定，請檢查伺服器檔案權限。", ephemeral=True)
            return

        status = "✅ 開啟" if enable else "🛑 關閉"
        msg = f"🛡️ **反機器人自動偵測：{status}**"
        if enable:
            msg += "\n未列入白名單的新加入機器人會被踢出；請先用 `/protection whitelist_add` 加入可信任機器人。"

        logger.info("Anti-bot setting changed: guild_id=%s enabled=%s actor_id=%s", interaction.guild.id, enable, interaction.user.id)
        await interaction.response.send_message(msg, ephemeral=True)


async def setup(bot):
    await bot.add_cog(ModAntiBot(bot))
