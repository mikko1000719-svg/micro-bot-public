import asyncio, urllib.parse, aiohttp, logging, sqlite3
import discord
from discord import app_commands
from discord.ext import commands
import yt_dlp

logger = logging.getLogger(__name__)

LAVALINK_REST = "http://" + "localhost:2333/v4/loadtracks"
LAVALINK_HEADERS = {"Authorization": "weiguo_lavalink_pass"}
FFMPEG_OPTS = {"before_options": "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5", "options": "-vn"}

class Music(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.queues = {}
        self.current = {}
        self.suspended_for_ai = {}
        self.state_db = "music_state.db"
        with sqlite3.connect(self.state_db) as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS music_voice_channels "
                "(guild_id TEXT PRIMARY KEY, channel_id TEXT NOT NULL)"
            )

    def _save_voice_channel(self, guild_id: int, channel_id: int):
        with sqlite3.connect(self.state_db) as connection:
            connection.execute(
                "INSERT OR REPLACE INTO music_voice_channels (guild_id, channel_id) VALUES (?, ?)",
                (str(guild_id), str(channel_id)),
            )

    def _forget_voice_channel(self, guild_id: int):
        with sqlite3.connect(self.state_db) as connection:
            connection.execute(
                "DELETE FROM music_voice_channels WHERE guild_id=?", (str(guild_id),)
            )

    def _saved_channel_id(self, guild_id: int):
        with sqlite3.connect(self.state_db) as connection:
            row = connection.execute(
                "SELECT channel_id FROM music_voice_channels WHERE guild_id=?",
                (str(guild_id),),
            ).fetchone()
        return int(row[0]) if row else None

    @commands.Cog.listener()
    async def on_ready(self):
        with sqlite3.connect(self.state_db) as connection:
            saved_channels = connection.execute(
                "SELECT guild_id, channel_id FROM music_voice_channels"
            ).fetchall()
        for guild_id, channel_id in saved_channels:
            guild = self.bot.get_guild(int(guild_id))
            if not guild or guild.voice_client:
                continue
            channel = guild.get_channel(int(channel_id))
            if not isinstance(channel, discord.VoiceChannel):
                logger.error("Saved music voice channel is unavailable: guild_id=%s channel_id=%s", guild_id, channel_id)
                continue
            try:
                await channel.connect(self_deaf=True)
                logger.info("Music voice connection restored: guild_id=%s channel_id=%s", guild_id, channel_id)
            except Exception:
                logger.exception("Failed to restore music voice connection: guild_id=%s channel_id=%s", guild_id, channel_id)

    async def suspend_for_ai(self, guild_id: int):
        if guild_id in self.suspended_for_ai:
            raise RuntimeError("此伺服器的音樂已為語音 AI 暫停。")
        guild = self.bot.get_guild(guild_id)
        voice_client = guild.voice_client if guild else None
        saved_channel_id = self._saved_channel_id(guild_id)
        channel_id = voice_client.channel.id if voice_client else saved_channel_id
        if channel_id is None:
            return False
        state = {
            "channel_id": channel_id,
            "persistent": saved_channel_id is not None,
            "track": self.current.get(guild_id),
            "was_playing": bool(voice_client and voice_client.is_playing()),
            "was_paused": bool(voice_client and voice_client.is_paused()),
        }
        self.suspended_for_ai[guild_id] = state
        try:
            if voice_client:
                if voice_client.is_playing() or voice_client.is_paused():
                    voice_client.stop()
                await voice_client.disconnect(force=True)
        except Exception:
            self.suspended_for_ai.pop(guild_id, None)
            raise
        return True

    async def resume_after_ai(self, guild_id: int):
        state = self.suspended_for_ai.get(guild_id)
        if not state:
            return
        guild = self.bot.get_guild(guild_id)
        channel = guild.get_channel(state["channel_id"]) if guild else None
        if not isinstance(channel, discord.VoiceChannel):
            self.suspended_for_ai.pop(guild_id, None)
            raise RuntimeError("找不到 AI 語音開始前的音樂頻道，請重新使用 /music247 或 /play。")

        track = state["track"]
        try:
            voice_client = guild.voice_client
            if voice_client:
                if voice_client.channel != channel:
                    await voice_client.move_to(channel)
            else:
                voice_client = await channel.connect(self_deaf=True)
            if track and state["was_playing"]:
                refreshed_track = await self._search_track(track["uri"])
                if not refreshed_track:
                    raise RuntimeError("無法重新解析 AI 對話前的歌曲串流。")
                track = await self._ensure_stream(refreshed_track)
                self.queues.setdefault(guild_id, []).insert(0, track)
            elif track:
                self.queues.setdefault(guild_id, []).insert(0, track)
            self.current.pop(guild_id, None)
            if state["persistent"]:
                self._save_voice_channel(guild_id, channel.id)
            self.suspended_for_ai.pop(guild_id, None)
            if state["was_playing"]:
                self._play_next(guild)
        except Exception:
            self.suspended_for_ai.pop(guild_id, None)
            if track:
                self.queues.setdefault(guild_id, []).insert(0, track)
            raise

    async def _ensure_stream(self, track: dict):
        if not track.get("stream_url"):
            def _get_stream():
                with yt_dlp.YoutubeDL({"format": "bestaudio/best", "quiet": True, "no_warnings": True}) as ydl:
                    return ydl.extract_info(track["uri"], download=False)["url"]
            track["stream_url"] = await asyncio.to_thread(_get_stream)
        return track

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
        if guild.id in self.suspended_for_ai:
            return
        vc = guild.voice_client
        q = self.queues.get(guild.id, [])
        self.current.pop(guild.id, None)
        if not vc or not q:
            return
        tr = q.pop(0)
        self.current[guild.id] = tr
        src = discord.PCMVolumeTransformer(discord.FFmpegPCMAudio(tr["stream_url"], **FFMPEG_OPTS), volume=0.65)
        vc.play(src, after=lambda e: self.bot.loop.call_soon_threadsafe(self._play_next, guild))

    @app_commands.command(name="play", description="播放高音質音樂（支援 SoundCloud 歌名搜尋或音訊網址，免用 YouTube）")
    @app_commands.describe(query="輸入歌名（自動搜尋 SoundCloud）或貼上音訊網址")
    async def play(self, interaction: discord.Interaction, query: str):
        if not interaction.guild:
            return await interaction.response.send_message("❌ 請在伺服器中使用此指令。", ephemeral=True)
        if interaction.guild.id in self.suspended_for_ai:
            return await interaction.response.send_message("❌ 此伺服器正在使用 AI 語音，請等對話結束後再播放音樂。", ephemeral=True)
        if not interaction.user.voice or not interaction.user.voice.channel:
            return await interaction.response.send_message("❌ 請先加入一個語音頻道再點歌！", ephemeral=True)
        vc = interaction.guild.voice_client
        saved_channel_id = self._saved_channel_id(interaction.guild.id)
        if vc and saved_channel_id and vc.channel != interaction.user.voice.channel:
            return await interaction.response.send_message(
                f"❌ Bot 已設定 24/7 常駐於 {vc.channel.mention}，請先取消常駐再切換頻道。",
                ephemeral=True,
            )
        await interaction.response.defer()
        if vc is None: vc = await interaction.user.voice.channel.connect(self_deaf=True)
        elif vc.channel != interaction.user.voice.channel: await vc.move_to(interaction.user.voice.channel)

        tr = await self._search_track(query)
        if not tr:
            return await interaction.followup.send("❌ 找不到符合的音訊，請換個關鍵字或貼上 SoundCloud / 音訊網址！")

        try:
            tr = await self._ensure_stream(tr)
        except Exception as e:
            return await interaction.followup.send(f"❌ 音訊串流解析失敗：{e}")

        q = self.queues.setdefault(interaction.guild.id, [])
        q.append(tr)
        if not vc.is_playing() and not vc.is_paused():
            self._play_next(interaction.guild)
            await interaction.followup.send(f"�� **開始播放（Lavalink × SoundCloud）**：[{tr['title']}]({tr['uri']})")
        else:
            await interaction.followup.send(f"➕ **已加入排隊（第 {len(q)} 首）**：[{tr['title']}]({tr['uri']})")

    @app_commands.command(name="music247", description="讓機器人在語音頻道 24/7 常駐，並於重啟後重新加入")
    @app_commands.choices(action=[
        app_commands.Choice(name="啟用常駐", value="join"),
        app_commands.Choice(name="停止常駐", value="leave"),
    ])
    async def music_247(self, interaction: discord.Interaction, action: app_commands.Choice[str]):
        if not interaction.guild:
            return await interaction.response.send_message("❌ 請在伺服器中使用此指令。", ephemeral=True)
        if interaction.guild.id in self.suspended_for_ai:
            return await interaction.response.send_message("❌ 此伺服器正在使用 AI 語音，請等對話結束後再變更音樂常駐。", ephemeral=True)
        voice_cog = self.bot.get_cog("CustomVoice")
        if voice_cog and interaction.guild.id in voice_cog.sessions:
            return await interaction.response.send_message("❌ 此伺服器正在使用 AI 語音，請等對話結束後再變更音樂常駐。", ephemeral=True)

        voice_client = interaction.guild.voice_client
        if action.value == "join":
            member_voice = getattr(interaction.user, "voice", None)
            if not member_voice or not member_voice.channel:
                return await interaction.response.send_message("❌ 請先加入你希望 Bot 常駐的語音頻道。", ephemeral=True)
            channel = member_voice.channel
            if voice_client and voice_client.channel != channel:
                return await interaction.response.send_message(
                    f"❌ Bot 目前已在 {voice_client.channel.mention}。請先停止常駐，再重新啟用。",
                    ephemeral=True,
                )
            if not voice_client:
                await channel.connect(self_deaf=True)
            self._save_voice_channel(interaction.guild.id, channel.id)
            return await interaction.response.send_message(
                f"✅ 已啟用 24/7 常駐，Bot 會留在 {channel.mention}；重啟後會嘗試重新加入。這不會自動播放音樂。",
                ephemeral=True,
            )

        member = interaction.user if isinstance(interaction.user, discord.Member) else None
        if not member or not (member.guild_permissions.manage_guild or member.guild_permissions.administrator):
            return await interaction.response.send_message("❌ 停止伺服器常駐需要管理伺服器權限。", ephemeral=True)
        self._forget_voice_channel(interaction.guild.id)
        self.queues[interaction.guild.id] = []
        self.current.pop(interaction.guild.id, None)
        if voice_client:
            if voice_client.is_playing() or voice_client.is_paused():
                voice_client.stop()
            await voice_client.disconnect(force=True)
        return await interaction.response.send_message("✅ 已取消 24/7 常駐設定，Bot 已離開語音頻道。", ephemeral=True)

    @app_commands.command(name="skip", description="跳過目前播放的歌曲")
    async def skip(self, interaction: discord.Interaction):
        if interaction.guild and interaction.guild.id in self.suspended_for_ai:
            return await interaction.response.send_message("❌ 此伺服器正在使用 AI 語音。", ephemeral=True)
        vc = interaction.guild.voice_client if interaction.guild else None
        if vc and (vc.is_playing() or vc.is_paused()):
            vc.stop()
            return await interaction.response.send_message("⏭️ 已跳過目前歌曲！")
        await interaction.response.send_message("❌ 目前沒有正在播放的音樂。", ephemeral=True)

    @app_commands.command(name="stop", description="停止播放；未啟用 24/7 時會離開語音頻道")
    async def stop(self, interaction: discord.Interaction):
        if not interaction.guild:
            return await interaction.response.send_message("❌ 請在伺服器中使用此指令。", ephemeral=True)
        if interaction.guild.id in self.suspended_for_ai:
            return await interaction.response.send_message("❌ 此伺服器正在使用 AI 語音。", ephemeral=True)
        guild_id = interaction.guild.id
        self.queues[guild_id] = []
        self.current.pop(guild_id, None)
        vc = interaction.guild.voice_client
        if vc:
            if vc.is_playing() or vc.is_paused():
                vc.stop()
            if self._saved_channel_id(guild_id) is not None:
                return await interaction.response.send_message("⏹️ 已停止播放；24/7 常駐仍保持連線。")
            await vc.disconnect()
            return await interaction.response.send_message("⏹️ 已停止播放並離開語音頻道。")
        await interaction.response.send_message("❌ 機器人目前不在語音頻道中。", ephemeral=True)

async def setup(bot: commands.Bot):
    await bot.add_cog(Music(bot))
