import sqlite3
# -*- coding: utf-8 -*-
import discord
from discord import app_commands
from discord.ext import commands
from google import genai
import os
import traceback
import asyncio
import tempfile

import aiohttp
from google.genai import types


def _clean(k):
    return k.strip().strip(chr(34)).strip(chr(39))


def load_keys(env_name, legacy_prefix=None):
    """從環境變數讀取金鑰池（逗號分隔）。"""
    keys = [_clean(k) for k in os.getenv(env_name, "").split(",") if _clean(k)]
    if legacy_prefix:
        for i in range(2, 12):
            raw = os.getenv(f"{legacy_prefix}{i}", "")
            keys.extend(_clean(k) for k in raw.split(",") if _clean(k))
    seen, out = set(), []
    for k in keys:
        if k not in seen:
            seen.add(k)
            out.append(k)
    return out


def load_api_keys():
    """伺服器／頻道用金鑰池：GEMINI_KEYS（舊 GEMINI_API_KEY* 相容）。"""
    keys = load_keys("GEMINI_KEYS", "GEMINI_API_KEY")
    if not keys:
        keys = load_keys("GEMINI_API_KEY")
    return keys


def load_dm_keys():
    """私訊專用金鑰池：GEMINI_DM_KEYS。"""
    return load_keys("GEMINI_DM_KEYS")


class AIChat(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.client = None
        self.server_clients = []
        self.dm_clients = []

        server_keys = load_api_keys()
        dm_keys = load_dm_keys()

        if server_keys:
            print(f"[AI System] 伺服器用金鑰池：{len(server_keys)} 組（GEMINI_KEYS）", flush=True)
        else:
            print("[ERROR] [AI System] 找不到 GEMINI_KEYS 環境變數！", flush=True)
        if dm_keys:
            print(f"[AI System] 私訊專用金鑰池：{len(dm_keys)} 組（GEMINI_DM_KEYS）", flush=True)
        else:
            print("[WARNING] [AI System] 未設定 GEMINI_DM_KEYS，私訊 AI 暫不可用；不會改用伺服器金鑰", flush=True)

        if server_keys:
            try:
                self.server_clients = [genai.Client(api_key=k) for k in server_keys]
                self.client = self.server_clients[0]
                print("[OK] [AI System] Gemini Server Client 初始化成功", flush=True)
            except Exception as e:
                print(f"[ERROR] [AI System] Server 初始化失敗: {e}", flush=True)
                traceback.print_exc()

        if dm_keys:
            try:
                self.dm_clients = [genai.Client(api_key=k) for k in dm_keys]
                print("[OK] [AI System] Gemini DM Client 初始化成功", flush=True)
            except Exception as e:
                print(f"[ERROR] [AI System] DM 初始化失敗: {e}", flush=True)
                traceback.print_exc()

    def _is_ai_ok(self, gid, cid):
        if not gid: return True
        c = sqlite3.connect("/opt/shield_api/shield_dynamic.db")
        c.execute("CREATE TABLE IF NOT EXISTS ai_allowed_channels (guild_id TEXT, channel_id TEXT, PRIMARY KEY (guild_id, channel_id))")
        rows = [r[0] for r in c.execute("SELECT channel_id FROM ai_allowed_channels WHERE guild_id=?", (str(gid),)).fetchall()]
        c.close()
        return (not rows) or (str(cid) in rows)

    @app_commands.command(name="ai頻道設定", description="設定本伺服器允許使用 /ai 與 @機器人 對話的專屬頻道")
    @app_commands.describe(action="選擇操作", channel="指定文字頻道")
    @app_commands.choices(action=[
        app_commands.Choice(name="新增允許頻道", value="add"),
        app_commands.Choice(name="移除指定頻道", value="remove"),
        app_commands.Choice(name="清除所有限制（恢復全服可用）", value="clear"),
        app_commands.Choice(name="查看目前限定頻道", value="list"),
    ])
    @app_commands.checks.has_permissions(manage_guild=True)
    async def ai_channel_cfg(self, interaction: discord.Interaction, action: app_commands.Choice[str], channel: discord.TextChannel = None):
        gid = str(interaction.guild.id)
        c = sqlite3.connect("/opt/shield_api/shield_dynamic.db")
        c.execute("CREATE TABLE IF NOT EXISTS ai_allowed_channels (guild_id TEXT, channel_id TEXT, PRIMARY KEY (guild_id, channel_id))")
        act = action.value
        if act == "add" and channel:
            c.execute("INSERT OR IGNORE INTO ai_allowed_channels VALUES(?, ?)", (gid, str(channel.id)))
            c.commit(); c.close()
            return await interaction.response.send_message(f"✅ 已限定 {channel.mention} 為 AI 專屬頻道！", ephemeral=True)
        elif act == "remove" and channel:
            c.execute("DELETE FROM ai_allowed_channels WHERE guild_id=? AND channel_id=?", (gid, str(channel.id)))
            c.commit(); c.close()
            return await interaction.response.send_message(f"��️ 已移除 {channel.mention}。", ephemeral=True)
        elif act == "clear":
            c.execute("DELETE FROM ai_allowed_channels WHERE guild_id=?", (gid,))
            c.commit(); c.close()
            return await interaction.response.send_message("�� 已清除頻道限制，全服皆可使用 AI！", ephemeral=True)
        rows = [r[0] for r in c.execute("SELECT channel_id FROM ai_allowed_channels WHERE guild_id=?", (gid,)).fetchall()]
        c.close()
        msg = ("�� 限定頻道：" + "、".join(f"<#{x}>" for x in rows)) if rows else "�� 目前全服所有頻道皆可使用 AI。"
        await interaction.response.send_message(msg, ephemeral=True)

    @app_commands.command(name="ai", description="與 AI 進行對話（可附圖片）")
    @app_commands.describe(prompt="你想對 AI 說的話", image="可選：要分析的圖片")
    async def ai_chat(self, interaction: discord.Interaction, prompt: str, image: discord.Attachment = None):
        if interaction.guild and not self._is_ai_ok(interaction.guild.id, interaction.channel.id):
            return await interaction.response.send_message("�� 本伺服器已設定僅限指定 AI 頻道回覆！", ephemeral=True)
        await interaction.response.defer(thinking=True)

        draw_keywords = ("畫", "繪製", "產生圖片", "生成圖片", "draw", "generate image")
        if not image and any(keyword in prompt.lower() for keyword in draw_keywords):
            await self._draw_image(interaction, prompt)
            return

        is_dm = isinstance(interaction.channel, discord.DMChannel)
        clients = self.dm_clients if is_dm else self.server_clients
        if not clients:
            required = "GEMINI_DM_KEYS" if is_dm else "GEMINI_KEYS"
            await interaction.followup.send(f"❌ AI 尚未初始化：請管理員在伺服器上設定環境變數 {required}！")
            return

        last_error = None
        try:
            for client in clients:
                try:
                    contents = prompt
                    if image:
                        if not (image.content_type or "").startswith("image/"):
                            raise RuntimeError("附檔案不是圖片格式。")
                        async with aiohttp.ClientSession() as session:
                            async with session.get(image.url, timeout=aiohttp.ClientTimeout(total=30)) as response_http:
                                if response_http.status != 200:
                                    raise RuntimeError("無法下載 Discord 圖片附件。")
                                image_bytes = await response_http.read()
                        contents = [
                            prompt,
                            types.Part.from_bytes(data=image_bytes, mime_type=image.content_type or "image/png"),
                        ]
                    response = await asyncio.to_thread(
                        client.models.generate_content,
                        model='gemini-2.5-flash',
                        contents=contents
                    )
                    if response and response.text:
                        reply_text = response.text
                        break
                    last_error = RuntimeError("AI 目前沒有回應文字")
                except Exception as e:
                    last_error = e
                    print(f"[AI System] /ai 金鑰呼叫失敗，嘗試下一把：{e}", flush=True)
            else:
                raise last_error or RuntimeError("AI 呼叫失敗")

            if len(reply_text) > 1900:
                reply_text = reply_text[:1900] + "\n\n...(回覆過長，已自動截斷)"

            await interaction.followup.send(f"**問題：** {prompt}\n\n**回答：**\n{reply_text}")

        except Exception as e:
            print("❌ [AI System] 產生回覆時發生錯誤:", flush=True)
            traceback.print_exc()
            await interaction.followup.send(f"❌ 呼叫 AI 時發生錯誤：{e}")

    async def _draw_image(self, interaction: discord.Interaction, prompt: str):
        await interaction.response.defer(thinking=True)
        clients = self.server_clients
        if not clients:
            await interaction.followup.send("❌ 繪圖尚未初始化：請管理員設定 GEMINI_KEYS。", ephemeral=True)
            return

        model = os.getenv("GEMINI_IMAGE_MODEL", "gemini-2.5-flash-image-preview").strip()
        last_error = None
        for client in clients:
            try:
                response = await asyncio.wait_for(
                    asyncio.to_thread(client.models.generate_content, model=model, contents=prompt),
                    timeout=90,
                )
                candidates = getattr(response, "candidates", None) or []
                for candidate in candidates:
                    for part in getattr(getattr(candidate, "content", None), "parts", []) or []:
                        inline = getattr(part, "inline_data", None)
                        data = getattr(inline, "data", None) if inline else None
                        mime = getattr(inline, "mime_type", "image/png") if inline else "image/png"
                        if data:
                            with tempfile.NamedTemporaryFile(delete=False, suffix=".png") as temp_file:
                                temp_file.write(data if isinstance(data, bytes) else bytes(data))
                                temp_path = temp_file.name
                            try:
                                await interaction.followup.send(
                                    content=f"🎨 圖片提示：{prompt}",
                                    file=discord.File(temp_path, filename="ai-generated.png"),
                                )
                                return
                            finally:
                                try:
                                    os.unlink(temp_path)
                                except FileNotFoundError:
                                    pass
                last_error = RuntimeError("圖片模型沒有回傳可下載的圖片。")
            except Exception as error:
                last_error = error
                print(f"[AI System] /draw 金鑰呼叫失敗，嘗試下一把：{error}", flush=True)
        await interaction.followup.send(f"❌ 繪圖失敗：{last_error}", ephemeral=True)


async def setup(bot):
    await bot.add_cog(AIChat(bot))
