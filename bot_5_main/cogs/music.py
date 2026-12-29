import asyncio
import ctypes.util
import logging

import discord
import yt_dlp
from discord import app_commands
from discord.ext import commands

logger = logging.getLogger(__name__)

# 強制載入系統 libopus 編碼庫
if not discord.opus.is_loaded():
    discord.opus.load_opus(ctypes.util.find_library("opus") or "/usr/lib64/libopus.so.0")


class TrackSelect(discord.ui.Select):
    def __init__(self, cog, uid, items):
        self.cog, self.uid, self.items = cog, uid, items
        opts = [
            discord.SelectOption(label=x["title"][:95], value=str(i))
            for i, x in enumerate(items)
        ]
        super().__init__(placeholder="挑選 SoundCloud 曲目", options=opts)

    async def callback(self, itx: discord.Interaction):
        if itx.user.id != self.uid:
            return await itx.response.send_message("僅限發起者選歌。", ephemeral=True)
        await itx.response.defer()
        await self.cog.add_song(itx, self.items[int(self.values[0])], True)


class SearchView(discord.ui.View):
    def __init__(self, cog, uid, items):
        super().__init__(timeout=120)
        self.add_item(TrackSelect(cog, uid, items))


class Music(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.queues = {}
        self.current = {}

    def search_sc(self, q: str):
        query = q if q.startswith(("http://", "https://")) else f"scsearch5:{q}"
        with yt_dlp.YoutubeDL({"quiet": True, "extract_flat": True}) as ydl:
            data = ydl.extract_info(query, download=False)
        out = []
        for e in (data.get("entries") or [data]):
            u = e.get("webpage_url") or e.get("url") if e else None
            if isinstance(u, str) and u.startswith("http"):
                out.append({"title": e.get("title", "未知曲目"), "url": u})
        return out[:5]

    def resolve_audio(self, link: str):
        ydl_opts = {
            "format": "bestaudio[protocol^=http]/bestaudio/best",
            "quiet": True,
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(link, download=False)
            return info.get("url"), info.get("protocol", "")

    async def next_song(self, gid: int, ch=None):
        q = self.queues.get(gid, [])
        g = self.bot.get_guild(gid)
        vc = g.voice_client if g else None
        if not q or not vc or not vc.is_connected():
            self.current.pop(gid, None)
            return
        item = q.pop(0)
        self.current[gid] = item
        try:
            src_url, proto = await asyncio.to_thread(self.resolve_audio, item["url"])
            is_hls = "m3u8" in proto or ".m3u8" in (src_url or "")
            if is_hls:
                before_opts = "-protocol_whitelist file,http,https,tcp,tls,crypto -loglevel warning"
            else:
                before_opts = (
                    "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5 "
                    "-protocol_whitelist file,http,https,tcp,tls,crypto -loglevel warning"
                )

            audio = discord.FFmpegPCMAudio(
                src_url,
                before_options=before_opts,
                options="-vn"
            )

            def after_play(err):
                if err:
                    logger.error("播放器回報錯誤 (%s): %s", item["title"], err)
                asyncio.run_coroutine_threadsafe(self.next_song(gid, ch), self.bot.loop)

            vc.play(audio, after=after_play)
        except Exception as err:
            logger.exception("播放失敗: %s", item["title"])
            self.current.pop(gid, None)
            if ch and "DRM" in str(err):
                await ch.send(f"⚠️ **{item['title']}** 受版權 DRM 保護無法播放，已自動跳過。")
            await self.next_song(gid, ch)

    async def add_song(self, itx: discord.Interaction, item, edit=False):
        vs = getattr(itx.user, "voice", None)
        if not vs or not vs.channel:
            msg = "❌ 請先進入語音頻道。"
            return await (
                itx.edit_original_response(content=msg, view=None)
                if edit
                else itx.followup.send(msg, ephemeral=True)
            )
        vc = itx.guild.voice_client or await vs.channel.connect()
        if vc.channel != vs.channel:
            await vc.move_to(vs.channel)
        self.queues.setdefault(itx.guild.id, []).append(item)
        if not vc.is_playing() and not vc.is_paused():
            await self.next_song(itx.guild.id, itx.channel)
        msg = f"�� 已排入播放：**{item['title']}**"
        await (
            itx.edit_original_response(content=msg, view=None)
            if edit
            else itx.followup.send(msg, ephemeral=True)
        )

    @app_commands.command(name="play", description="搜尋並播放 SoundCloud 音樂")
    async def play(self, itx: discord.Interaction, query: str):
        await itx.response.defer(ephemeral=True)
        if not itx.guild or not getattr(itx.user, "voice", None):
            return await itx.followup.send("❌ 請先加入伺服器語音頻道。", ephemeral=True)
        items = await asyncio.to_thread(self.search_sc, query)
        if not items:
            return await itx.followup.send("❌ 找不到符合的 SoundCloud 歌曲。", ephemeral=True)
        await itx.edit_original_response(
            content="�� 請選擇要播放的曲目：",
            view=SearchView(self, itx.user.id, items)
        )

    @app_commands.command(name="pause", description="暫停目前播放的音樂")
    async def pause(self, itx: discord.Interaction):
        vc = itx.guild.voice_client if itx.guild else None
        if vc and vc.is_playing():
            vc.pause()
            await itx.response.send_message("⏸️ 已暫停播放。")
        else:
            await itx.response.send_message("❌ 目前沒有正在播放的音樂。", ephemeral=True)

    @app_commands.command(name="resume", description="繼續播放已暫停的音樂")
    async def resume(self, itx: discord.Interaction):
        vc = itx.guild.voice_client if itx.guild else None
        if vc and vc.is_paused():
            vc.resume()
            await itx.response.send_message("▶️ 已繼續播放。")
        else:
            await itx.response.send_message("❌ 目前沒有已暫停的音樂。", ephemeral=True)

    @app_commands.command(name="skip", description="跳過目前歌曲並播放下一首")
    async def skip(self, itx: discord.Interaction):
        vc = itx.guild.voice_client if itx.guild else None
        if vc and (vc.is_playing() or vc.is_paused()):
            vc.stop()
            await itx.response.send_message("⏭️ 已跳過目前歌曲。")
        else:
            await itx.response.send_message("❌ 目前沒有可跳過的歌曲。", ephemeral=True)

    @app_commands.command(name="queue", description="查看目前的待播音樂清單")
    async def queue_list(self, itx: discord.Interaction):
        now = self.current.get(itx.guild.id) if itx.guild else None
        q = self.queues.get(itx.guild.id, []) if itx.guild else []
        if not now and not q:
            return await itx.response.send_message("�� 目前播放佇列是空的。", ephemeral=True)
        lines = []
        if now:
            lines.append(f"▶️ **正在播放**：{now['title']}")
        for idx, track in enumerate(q[:10], start=1):
            lines.append(f"`{idx}.` {track['title']}")
        await itx.response.send_message("\n".join(lines), ephemeral=True)

    @app_commands.command(name="leave", description="清空佇列並讓機器人離開語音頻道")
    async def leave(self, itx: discord.Interaction):
        vc = itx.guild.voice_client if itx.guild else None
        if vc:
            self.queues.pop(itx.guild.id, None)
            self.current.pop(itx.guild.id, None)
            await vc.disconnect()
            await itx.response.send_message("�� 已清空播放佇列並離開語音頻道。")
        else:
            await itx.response.send_message("❌ 機器人目前不在語音頻道中。", ephemeral=True)


async def setup(bot):
    await bot.add_cog(Music(bot))
