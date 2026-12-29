# -*- coding: utf-8 -*-
"""地震模組：使用 ExpTech 公開 REST API（免金鑰）。

- 查詢：GET https://api.core-tnn1.exptech.dev/api/v1/eq/report（失敗時改用 tyo1 節點）
  （舊網域 api.exptech.com.tw 已停用，無 DNS A 記錄，故改用現行區域節點）
- /earthquake：顯示最近 5 筆地震
- /earthquake_settings：設定地震自動廣播頻道（存 earthquake.db 的 eq_channels）
- 每 60 秒輪詢一次；有新地震（timestamp 較新）時自動廣播到設定頻道
- 啟動後第一次輪詢只記錄最新 timestamp，不會廣播舊地震
"""
import asyncio
import sqlite3
import traceback
from datetime import datetime, timedelta, timezone

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

# 現行可用節點（原 api.exptech.com.tw 已停用，無 DNS 記錄）
REPORT_URLS = [
    "https://api.core-tnn1.exptech.dev/api/v1/eq/report",
    "https://api.core-tyo1.exptech.dev/api/v1/eq/report",
]
REQUEST_HEADERS = {"Accept-Encoding": "identity"}  # 避開部分環境缺少 br 解碼套件的問題
DB_PATH = "earthquake.db"
POLL_INTERVAL = 60  # 秒
TAIWAN_TZ = timezone(timedelta(hours=8))


def _to_float(v, default=None):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _mag_color(mag):
    m = _to_float(mag, 0.0)
    if m >= 7:
        return discord.Color.red()
    if m >= 5:
        return discord.Color.orange()
    if m >= 3:
        return discord.Color.gold()
    return discord.Color.green()


def _max_intensity(item):
    """回傳 (縣市名, 最大震度)；相容 ExpTech 新舊報告格式。"""
    best_name, best_val = None, None
    areas = item.get("list") or {}
    if isinstance(areas, dict) and areas:
        candidates = ((name, info.get("int")) for name, info in areas.items() if isinstance(info, dict))
    else:
        area_data = item.get("data") or []
        candidates = (
            (area.get("areaName"), area.get("areaIntensity"))
            for area in area_data if isinstance(area, dict)
        )

    for name, raw_value in candidates:
        val = _to_float(raw_value)
        if val is not None and (best_val is None or val > best_val):
            best_name, best_val = name, val
    if best_val is None:
        return (None, None)
    return (best_name, int(best_val) if best_val == int(best_val) else best_val)


def _format_time(value):
    if isinstance(value, str):
        for fmt in ("%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S%z"):
            try:
                dt = datetime.strptime(value, fmt)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=TAIWAN_TZ)
                return dt.astimezone(TAIWAN_TZ).strftime("%Y/%m/%d %H:%M:%S")
            except ValueError:
                continue
        return "—"
    try:
        dt = datetime.fromtimestamp(int(value) / 1000, tz=TAIWAN_TZ)
        return dt.strftime("%Y/%m/%d %H:%M:%S")
    except (TypeError, ValueError, OSError, OverflowError):
        return "—"


def _earthquake_no_label(item):
    earthquake_no = item.get("earthquakeNo")
    if earthquake_no is not None:
        no = str(earthquake_no)
        label = "小區域有感地震" if int(earthquake_no) % 1000 == 0 else "顯著有感地震"
    else:
        no = str(item.get("no") or "—")
        area_count = len(item.get("list") or {})
        label = "小區域有感地震" if area_count <= 1 else "顯著有感地震"
    return no, label


def build_embed(item):
    """依 ExpTech 地震報告格式組訊息，兼容欄位名稱差異。"""
    mag = item.get("mag", item.get("magnitudeValue", "—"))
    location = item.get("loc") or item.get("location") or "—"
    depth = item.get("depth", "—")
    origin_time = _format_time(item.get("time", item.get("originTime")))
    no, label = _earthquake_no_label(item)
    max_name, max_val = _max_intensity(item)

    embed = discord.Embed(
        title=f"M{mag} 地震｜{location}",
        color=_mag_color(mag)
    )
    embed.add_field(name="💪 規模", value=f"M {mag}", inline=True)
    embed.add_field(name="📏 深度", value=f"{depth} km", inline=True)
    embed.add_field(name="⏰ 發震時間", value=str(origin_time), inline=True)
    if max_name:
        embed.add_field(name="⚡ 最大震度", value=f"{max_name} {max_val} 級", inline=True)
    else:
        embed.add_field(name="⚡ 最大震度", value="—", inline=True)
    embed.add_field(name="#️⃣ 地震編號", value=f"{no}（{label}）", inline=True)
    identifier = item.get("id") or item.get("identifier") or ""
    embed.set_footer(text=f"{identifier}｜資料來源：ExpTech")
    return embed


class Earthquake(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.poll_task = None
        self._init_db()
        print("[OK] [地震模組] 使用 ExpTech 公開 REST API（免金鑰，現行區域節點）", flush=True)

    def _init_db(self):
        with sqlite3.connect(DB_PATH) as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS eq_channels (channel_id INTEGER PRIMARY KEY)")
            conn.execute("CREATE TABLE IF NOT EXISTS eq_state (key TEXT PRIMARY KEY, value TEXT)")
            conn.commit()

    # ---------- 廣播頻道設定 ----------
    def get_channels(self):
        with sqlite3.connect(DB_PATH) as conn:
            return [r[0] for r in conn.execute("SELECT channel_id FROM eq_channels").fetchall()]

    def set_channel(self, channel_id, enable):
        with sqlite3.connect(DB_PATH) as conn:
            if enable:
                conn.execute("INSERT OR IGNORE INTO eq_channels (channel_id) VALUES (?)", (channel_id,))
            else:
                conn.execute("DELETE FROM eq_channels WHERE channel_id = ?", (channel_id,))
            conn.commit()

    def get_last_ts(self):
        with sqlite3.connect(DB_PATH) as conn:
            row = conn.execute("SELECT value FROM eq_state WHERE key = 'last_ts'").fetchone()
        return int(row[0]) if row else None

    def set_last_ts(self, ts):
        with sqlite3.connect(DB_PATH) as conn:
            conn.execute("INSERT OR REPLACE INTO eq_state (key, value) VALUES ('last_ts', ?)", (str(ts),))
            conn.commit()

    # ---------- 輪詢與自動廣播 ----------
    async def cog_load(self):
        self.poll_task = asyncio.create_task(self._poll_loop())

    async def cog_unload(self):
        if self.poll_task:
            self.poll_task.cancel()

    async def _fetch_quakes(self, limit=5):
        """取得地震列表（最新在前）；依序嘗試各節點，全部失敗回傳 None。"""
        async with aiohttp.ClientSession() as session:
            for base_url in REPORT_URLS:
                url = f"{base_url}?limit={limit}"
                try:
                    async with session.get(url, headers=REQUEST_HEADERS, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                        if resp.status != 200:
                            print(f"[WARNING] [地震模組] {base_url} 回應 HTTP {resp.status}", flush=True)
                            continue
                        data = await resp.json(content_type=None)
                    if isinstance(data, list):
                        return data
                except asyncio.TimeoutError:
                    print(f"[WARNING] [地震模組] {base_url} 逾時（10 秒）", flush=True)
                except Exception as e:
                    print(f"[WARNING] [地震模組] {base_url} 查詢失敗：{e}", flush=True)
        return None

    async def _broadcast(self, item):
        embed = build_embed(item)
        for cid in self.get_channels():
            ch = self.bot.get_channel(cid)
            if ch is None:
                continue
            try:
                await ch.send(embed=embed)
            except Exception:
                pass

    async def _poll_loop(self):
        await asyncio.sleep(5)  # 等 bot 連線完成
        backoff = POLL_INTERVAL
        while True:
            try:
                quakes = await self._fetch_quakes(limit=10)
                if quakes:
                    latest_ts = 0
                    for q in quakes:
                        ts = _to_float(q.get("time"), 0) or 0
                        if ts > latest_ts:
                            latest_ts = int(ts)
                    last_ts = self.get_last_ts()
                    if last_ts is None:
                        # 啟動後第一次：只記錄最新 timestamp，不廣播舊地震
                        self.set_last_ts(latest_ts)
                    elif latest_ts > last_ts:
                        # 有新地震：把所有比 last_ts 新的（舊到新）逐一廣播
                        new_items = [
                            q for q in quakes
                            if (_to_float(q.get("time"), 0) or 0) > last_ts
                        ]
                        new_items.sort(key=lambda q: _to_float(q.get("time"), 0) or 0)
                        for q in new_items:
                            await self._broadcast(q)
                        self.set_last_ts(latest_ts)
                    backoff = POLL_INTERVAL
                else:
                    backoff = min(backoff * 2, 300)
            except asyncio.CancelledError:
                return
            except Exception:
                traceback.print_exc()
            await asyncio.sleep(backoff)

    # ---------- 指令 ----------
    @app_commands.command(name="earthquake", description="顯示最近 5 筆地震（ExpTech，免金鑰）")
    async def earthquake_list(self, interaction: discord.Interaction):
        try:
            await interaction.response.defer(thinking=True)
        except discord.errors.NotFound:
            return

        quakes = await self._fetch_quakes(limit=5)
        if quakes is None:
            await interaction.followup.send("❌ 查詢地震資料失敗，請稍後再試。")
            return
        if not quakes:
            await interaction.followup.send("ℹ️ 目前查無地震資料。")
            return

        embeds = [build_embed(q) for q in quakes[:5]]
        try:
            await interaction.followup.send(embeds=embeds[:10])
        except Exception:
            # 一次送多張嵌入失敗時，退回逐張發送
            for e in embeds:
                try:
                    await interaction.followup.send(embed=e)
                except Exception:
                    break

    @app_commands.command(name="earthquake_settings", description="設定／取消本頻道為地震自動廣播頻道")
    @app_commands.describe(enable="True 設定本頻道，False 取消")
    @app_commands.default_permissions(manage_guild=True)
    async def eq_channel_settings(self, interaction: discord.Interaction, enable: bool):
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("❌ 此指令僅能在伺服器頻道使用。", ephemeral=True)
            return
        perms = interaction.user.guild_permissions
        if not (perms.manage_guild or perms.administrator):
            await interaction.response.send_message("❌ 你需要「管理伺服器」或「管理員」權限才能設定地震廣播頻道。", ephemeral=True)
            return

        self.set_channel(interaction.channel.id, enable)
        if enable:
            await interaction.response.send_message(
                f"✅ 已將 {interaction.channel.mention} 設為地震自動廣播頻道。之後偵測到新地震會自動發布到這裡（每 60 秒檢查一次）。"
            )
        else:
            await interaction.response.send_message(f"🗑️ 已取消 {interaction.channel.mention} 的地震自動廣播。")


async def setup(bot: commands.Bot):
    await bot.add_cog(Earthquake(bot))
