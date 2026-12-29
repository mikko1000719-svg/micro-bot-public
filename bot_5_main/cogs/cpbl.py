# -*- coding: utf-8 -*-
import discord
import random
import sqlite3
from discord import app_commands
from discord.ext import commands

DB_PATH = "baseball_sim.db"

# 模擬打席結果與機率（純娛樂用，非真實數據）
OUTCOMES = [
    ("全壘打 🏏", 0.10),
    ("安打 🔨", 0.25),
    ("保送 🚶", 0.10),
    ("三振 ⚾", 0.30),
    ("滾地球出局 🥲", 0.25),
]


def roll_outcome() -> str:
    import random as _r
    r = _r.random()
    acc = 0.0
    for name, weight in OUTCOMES:
        acc += weight
        if r <= acc:
            return name
    return OUTCOMES[-1][0]


class BaseballSim(commands.Cog):
    """棒球模擬小遊戲：預測模擬打席的結果。
    說明：即時中職／MLB 真實比分需要申請資料來源 API，
    本模組以「明確標示為模擬」的預測遊戲取代原本的假比分。"""

    def __init__(self, bot):
        self.bot = bot
        with sqlite3.connect(DB_PATH) as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS baseball_records ("
                "user_id INTEGER PRIMARY KEY, wins INTEGER DEFAULT 0, losses INTEGER DEFAULT 0)"
            )
            conn.commit()

    def _get_record(self, user_id: int):
        with sqlite3.connect(DB_PATH) as conn:
            row = conn.execute(
                "SELECT wins, losses FROM baseball_records WHERE user_id = ?", (user_id,)
            ).fetchone()
        return (row[0], row[1]) if row else (0, 0)

    def _add_record(self, user_id: int, win: bool):
        with sqlite3.connect(DB_PATH) as conn:
            conn.execute(
                "INSERT INTO baseball_records (user_id, wins, losses) VALUES (?, ?, ?) "
                "ON CONFLICT(user_id) DO UPDATE SET wins = wins + ?, losses = losses + ?",
                (user_id, 1 if win else 0, 0, 1 if win else 0, 1 if win else 0)
            )
            conn.commit()

    @app_commands.command(name="baseball", description="棒球模擬遊戲：預測下一個打席的結果（⚠️ 模擬數據，非真實比賽）")
    @app_commands.describe(prediction="你預測的打席結果")
    @app_commands.choices(prediction=[
        app_commands.Choice(name="全壘打 🏏", value="全壘打 🏏"),
        app_commands.Choice(name="安打 🔨", value="安打 🔨"),
        app_commands.Choice(name="保送 🚶", value="保送 🚶"),
        app_commands.Choice(name="三振 ⚾", value="三振 ⚾"),
        app_commands.Choice(name="滾地球出局 🥲", value="滾地球出局 🥲"),
    ])
    async def baseball(self, interaction: discord.Interaction, prediction: app_commands.Choice[str]):
        actual = roll_outcome()
        win = (prediction.value == actual)
        self._add_record(interaction.user.id, win)
        wins, losses = self._get_record(interaction.user.id)
        total = wins + losses

        embed = discord.Embed(
            title="⚾ 棒球模擬（非真實比賽）",
            description="這是隨機模擬的打席結果遊戲，**不是真實球賽比分**。",
            color=discord.Color.green() if win else discord.Color.red()
        )
        embed.add_field(name="🔮 你的預測", value=prediction.value, inline=True)
        embed.add_field(name="🎲 模擬結果", value=actual, inline=True)
        if total:
            embed.add_field(name="📊 你的戰績", value=f"{wins} 勝 {losses} 敗（勝率 {wins / total * 100:.0f}%）", inline=False)
        else:
            embed.add_field(name="📊 你的戰績", value="0 勝 0 敗", inline=False)
        if win:
            embed.set_footer(text="🎉 猜對了！模擬遊戲僅供娛樂。")
        else:
            embed.set_footer(text="再接再厲！模擬遊戲僅供娛樂。")
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="baseball_record", description="查看你的棒球模擬遊戲戰績")
    async def baseball_record(self, interaction: discord.Interaction):
        wins, losses = self._get_record(interaction.user.id)
        total = wins + losses
        embed = discord.Embed(
            title="⚾ 棒球模擬戰績",
            description=f"{interaction.user.mention} 的模擬預測戰績（⚠️ 模擬遊戲，非真實數據）",
            color=discord.Color.blue()
        )
        embed.add_field(name="勝", value=str(wins), inline=True)
        embed.add_field(name="敗", value=str(losses), inline=True)
        embed.add_field(name="勝率", value=f"{wins / total * 100:.0f}%" if total else "—", inline=True)
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="cpbl", description="中職比分說明與官方連結")
    async def cpbl_info(self, interaction: discord.Interaction):
        embed = discord.Embed(
            title="🏟️ 中職比分",
            description=(
                "即時中職／棒球比分需要申請資料來源 API，本機器人目前不提供真實比分。\n\n"
                "📣 想玩棒球的話，試試 **/baseball** 棒球模擬預測遊戲（會清楚標示為模擬）！"
            ),
            color=discord.Color.blue()
        )
        embed.add_field(
            name="🔗 官方比分來源",
            value="[中華職棒官網](https://www.cpbl.com.tw/)・[PTT 棒球版](https://www.ptt.cc/bbs/Baseball/)",
            inline=False
        )
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="ptt", description="PTT棒球版連結")
    async def ptt_slash(self, interaction: discord.Interaction):
        embed = discord.Embed(
            title="🏟️ PTT 棒球版",
            description="點擊下方連結前往 PTT 棒球版",
            color=discord.Color.blue(),
            url="https://www.ptt.cc/bbs/Baseball/"
        )
        embed.add_field(name="🔗 連結", value="[PTT 棒球版](https://www.ptt.cc/bbs/Baseball/)", inline=False)
        embed.set_footer(text="點擊標題直接前往")
        await interaction.response.send_message(embed=embed)


async def setup(bot):
    await bot.add_cog(BaseballSim(bot))
