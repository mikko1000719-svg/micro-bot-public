import asyncio, urllib.parse, aiohttp
import discord
from discord import app_commands
from discord.ext import commands
import yt_dlp

LAVALINK_REST = "http://" + "localhost:2333/v4/loadtracks"
LAVALINK_HEADERS = {"Authorization": "weiguo_lavalink_pass"}
FFMPEG_OPTS = {"before_options": "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5", "options": "-vn"}

class Music(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.queues = {}

    async def _search_track(self, query: str):
        id_q = query if query.startswith(("http://", "https://")) else f"scsearch:{query}"
        # 1. 優先透過 Lavalink v4 引擎搜尋 SoundCloud
        try:
            url = f"{LAVALINK_REST}?identifier={urllib.parse.quote(id_q)}"
            async with aiohttp.ClientSession() as s:
                async with s.get(url, headers=LAVALINK_HEADERS, timeout=aiohttp.ClientTimeout(total=10)) as r:
                    data = await r.json()
            lt = data.get("loadType")
            if lt == "track": tr = data["data"]
            elif lt == "search" and data.get("data"): tr = data["data"][0]
            elif lt == "playlist" and data.get("data", {}).get("tracks"): tr = data["data"]["tracks"][0]
            else: tr = None
            if tr:
                info = tr.get("info", {})
                return {"title": info.get("title", query), "uri": info.get("uri", query)}
        except Exception:
            pass

        # 2. 備援：直接透過 yt-dlp 搜尋 SoundCloud (scsearch1:)，100% 不經過 YouTube
        sc_q = query if query.startswith(("http://", "https://")) else f"scsearch1:{query}"
        def _ydl_sc():
            with yt_dlp.YoutubeDL({"format": "bestaudio/best", "quiet": True, "no_warnings": True}) as ydl:
                res = ydl.extract_info(sc_q, download=False)
                if "entries" in res and res["entries"]: res = res["entries"][0]
                return {"title": res.get("title", query), "uri": res.get("webpage_url", query), "stream_url": res["url"]}
        try:
            return await asyncio.to_thread(_ydl_sc)
        except Exception:
            return None

    def _play_next(self, guild: discord.Guild):
        vc = guild.voice_client
        q = self.queues.get(guild.id, [])
        if not vc or not q: return
        tr = q.pop(0)
        src = discord.PCMVolumeTransformer(discord.FFmpegPCMAudio(tr["stream_url"], **FFMPEG_OPTS), volume=0.65)
        vc.play(src, after=lambda e: self.bot.loop.call_soon_threadsafe(self._play_next, guild))

    @app_commands.command(name="play", description="播放高音質音樂（支援 SoundCloud 歌名搜尋或音訊網址，免用 YouTube）")
    @app_commands.describe(query="輸入歌名（自動搜尋 SoundCloud）或貼上音訊網址")
    async def play(self, interaction: discord.Interaction, query: str):
        if not interaction.user.voice or not interaction.user.voice.channel:
            return await interaction.response.send_message("❌ 請先加入一個語音頻道再點歌！", ephemeral=True)
        await interaction.response.defer()
        vc = interaction.guild.voice_client
        if vc is None: vc = await interaction.user.voice.channel.connect(self_deaf=True)
        elif vc.channel != interaction.user.voice.channel: await vc.move_to(interaction.user.voice.channel)

        tr = await self._search_track(query)
        if not tr:
            return await interaction.followup.send("❌ 找不到符合的音訊，請換個關鍵字或貼上 SoundCloud / 音訊網址！")

        if "stream_url" not in tr:
            def _get_stream():
                with yt_dlp.YoutubeDL({"format": "bestaudio/best", "quiet": True, "no_warnings": True}) as ydl:
                    return ydl.extract_info(tr["uri"], download=False)["url"]
            try:
                tr["stream_url"] = await asyncio.to_thread(_get_stream)
            except Exception as e:
                return await interaction.followup.send(f"❌ 音訊串流解析失敗：{e}")

        q = self.queues.setdefault(interaction.guild.id, [])
        q.append(tr)
        if not vc.is_playing() and not vc.is_paused():
            self._play_next(interaction.guild)
            await interaction.followup.send(f"�� **開始播放（Lavalink × SoundCloud）**：[{tr['title']}]({tr['uri']})")
        else:
            await interaction.followup.send(f"➕ **已加入排隊（第 {len(q)} 首）**：[{tr['title']}]({tr['uri']})")

    @app_commands.command(name="skip", description="跳過目前播放的歌曲")
    async def skip(self, interaction: discord.Interaction):
        vc = interaction.guild.voice_client
        if vc and (vc.is_playing() or vc.is_paused()):
            vc.stop()
            return await interaction.response.send_message("⏭️ 已跳過目前歌曲！")
        await interaction.response.send_message("❌ 目前沒有正在播放的音樂。", ephemeral=True)

    @app_commands.command(name="stop", description="停止播放並離開語音頻道")
    async def stop(self, interaction: discord.Interaction):
        self.queues[interaction.guild.id] = []
        vc = interaction.guild.voice_client
        if vc:
            await vc.disconnect()
            return await interaction.response.send_message("⏹️ 已停止播放並離開語音頻道。")
        await interaction.response.send_message("❌ 機器人目前不在語音頻道中。", ephemeral=True)

async def setup(bot: commands.Bot):
    await bot.add_cog(Music(bot))
