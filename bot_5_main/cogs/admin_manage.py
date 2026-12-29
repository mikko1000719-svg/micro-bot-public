# -*- coding: utf-8 -*-
import os
import json
import discord
from discord import app_commands
from discord.ext import commands

# 管理員名單存放位置（請放在伺服器上、不要上傳到 GitHub，已加入 .gitignore）
ADMINS_FILE = os.getenv("ADMIN_IDS_FILE", "admins.json")
# 自動嘗試指派的身分組名稱（若伺服器有對應身分組就會發放）
ADMIN_ROLE_NAMES = ["管理員", "Admin", "admin", "Administrator"]


def _load_admins():
    """讀取管理員名單檔 admins.json（格式 {"admins": [id, ...]}）"""
    if os.path.exists(ADMINS_FILE):
        try:
            with open(ADMINS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            return {int(x) for x in data.get("admins", [])}
        except Exception as e:
            print(f"[admin_manage] 讀取管理員名單失敗: {e}")
    return set()


def _save_admins(admins):
    with open(ADMINS_FILE, "w", encoding="utf-8") as f:
        json.dump({"admins": sorted(admins)}, f, ensure_ascii=False, indent=4)


def get_bot_owner_id():
    """機器人擁有者：優先使用環境變數 BOT_OWNER_ID，否則讀取伺服器本機的 bot_owner.json"""
    env_id = (os.getenv("BOT_OWNER_ID") or "").strip()
    if env_id:
        try:
            return int(env_id)
        except ValueError:
            pass
    try:
        with open("bot_owner.json", "r", encoding="utf-8") as f:
            return int(json.load(f).get("owner_id"))
    except Exception:
        return None


def is_bot_admin():
    """只有機器人擁有者、管理員名單內成員或 ADMIN_USER_IDS 環境變數指定者可以使用"""
    async def predicate(interaction: discord.Interaction) -> bool:
        uid = interaction.user.id
        if get_bot_owner_id() == uid:
            return True
        if uid in _load_admins():
            return True
        env_list = os.getenv("ADMIN_USER_IDS", "")
        return str(uid) in [x.strip() for x in env_list.split(",") if x.strip()]
    return app_commands.check(predicate)


def _find_admin_role(guild):
    for role in guild.roles:
        if role.name in ADMIN_ROLE_NAMES and not role.is_default() and not role.managed:
            return role
    return None


class AdminManage(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    admin = app_commands.Group(name="admin", description="機器人管理員名單")

    @admin.command(name="add", description="新增機器人管理員")
    @app_commands.describe(member="要新增的成員")
    @is_bot_admin()
    async def add_admin(self, interaction: discord.Interaction, member: discord.Member):
        admins = _load_admins()

        if get_bot_owner_id() == member.id:
            await interaction.response.send_message("❌ 該成員是機器人擁有者，本來就擁有最高權限。", ephemeral=True)
            return

        if member.id in admins:
            await interaction.response.send_message(f"⚠️ {member.mention} 已經是管理員了。", ephemeral=True)
            return

        admins.add(member.id)
        _save_admins(admins)

        role_granted = None
        admin_role = _find_admin_role(interaction.guild)
        if admin_role:
            try:
                await member.add_roles(admin_role, reason=f"{interaction.user} 使用 /增加管理員 指令")
                role_granted = admin_role.name
            except discord.Forbidden:
                pass

        embed = discord.Embed(
            title="✅ 已新增管理員",
            description=f"{member.mention} 已加入機器人管理員名單。",
            color=discord.Color.green()
        )
        embed.add_field(name="📁 名單位置", value=f"「{ADMINS_FILE}」（伺服器本機檔案，已排除於 Git 之外）", inline=False)
        if role_granted:
            embed.add_field(name="🎭 身分組", value=f"已同時發送「{role_granted}」身分組", inline=False)
        else:
            embed.add_field(name="ℹ️ 身分組", value="伺服器中未找到「管理員」身分組（或無權發放），僅加入機器人管理員名單。", inline=False)
        await interaction.response.send_message(embed=embed)

    @admin.command(name="remove", description="移除機器人管理員")
    @app_commands.describe(member="要移除的成員")
    @is_bot_admin()
    async def remove_admin(self, interaction: discord.Interaction, member: discord.Member):
        admins = _load_admins()

        if get_bot_owner_id() == member.id:
            await interaction.response.send_message("❌ 無法移除機器人擁有者的權限。", ephemeral=True)
            return

        if member.id not in admins:
            await interaction.response.send_message(f"⚠️ {member.mention} 不在管理員名單中。", ephemeral=True)
            return

        admins.discard(member.id)
        _save_admins(admins)

        embed = discord.Embed(
            title="🗑️ 已移除管理員",
            description=f"{member.mention} 已從機器人管理員名單移除。",
            color=discord.Color.orange()
        )
        await interaction.response.send_message(embed=embed)


async def setup(bot):
    await bot.add_cog(AdminManage(bot))
