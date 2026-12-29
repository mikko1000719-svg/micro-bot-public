# -*- coding: utf-8 -*-
import os
import json
import discord
from discord.ext import commands
from discord import app_commands

DATA_FILE = "jose_nicks.json"


class PermanentNick(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.locked_nicks = self.load_data()

    def load_data(self):
        if os.path.exists(DATA_FILE):
            try:
                with open(DATA_FILE, "r", encoding="utf-8") as f:
                    raw_data = json.load(f)
                    data = {}
                    for g_id, users in raw_data.items():
                        data[int(g_id)] = {int(u_id): nick for u_id, nick in users.items()}
                    return data
            except Exception as e:
                print(f"[jOSeSystem] 讀取失敗: {e}")
        return {}

    def save_data(self):
        try:
            with open(DATA_FILE, "w", encoding="utf-8") as f:
                json.dump(self.locked_nicks, f, ensure_ascii=False, indent=4)
        except Exception as e:
            print(f"[jOSeSystem] 儲存失敗: {e}")

    @app_commands.command(name="setpermanentnick", description="設定永久暱稱並自動鎖定（一般成員可設定自己，管理員可設定任何人）")
    @app_commands.describe(member="要鎖定暱稱的成員", nickname="永久固定的暱稱")
    async def setpermanentnick(self, interaction: discord.Interaction, member: discord.Member, nickname: str):
        guild_id = interaction.guild.id

        # 權限：一般成員只能設定「自己」的永久暱稱；設定他人需要「管理成員」權限
        if member.id != interaction.user.id:
            if not isinstance(interaction.user, discord.Member) or not interaction.user.guild_permissions.moderate_members:
                await interaction.response.send_message("❌ 設定他人的永久暱稱需要「管理成員（Timeout Members）」權限；一般成員只能設定自己的暱稱。", ephemeral=True)
                return

        if guild_id not in self.locked_nicks:
            self.locked_nicks[guild_id] = {}

        self.locked_nicks[guild_id][member.id] = nickname
        self.save_data()

        try:
            await member.edit(nick=nickname, reason=f"{interaction.user} 使用 setpermanentnick 指令")

            embed = discord.Embed(
                title="🔒 永久暱稱系統",
                description=f"已成功設定 **{member.mention}** 的永久暱稱為「{nickname}」。\n\n"
                "*✅ 已寫入永久暱稱資料庫，若成員自行更改將自動改回*",
                color=discord.Color.red()
            )
            await interaction.response.send_message(embed=embed)
        except discord.Forbidden:
            await interaction.response.send_message("❌ 我沒有權限管理該成員的暱稱（他的地位可能比我高）。", ephemeral=True)
        except Exception as e:
            await interaction.response.send_message(f"❌ 發生錯誤：{e}", ephemeral=True)

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member):
        guild_id = after.guild.id

        if guild_id not in self.locked_nicks:
            return

        if after.id not in self.locked_nicks[guild_id]:
            return

        target_nick = self.locked_nicks[guild_id][after.id]

        if after.display_name != target_nick:
            try:
                await after.edit(nick=target_nick, reason="[jOSeSystem] 永久暱稱自動修正")
            except Exception:
                pass


async def setup(bot):
    await bot.add_cog(PermanentNick(bot))
