import asyncio, logging, sqlite3, time, urllib.parse, uuid
import aiohttp
import discord
from discord import app_commands
from discord.ext import commands
import yt_dlp

logger = logging.getLogger(__name__)


def _format_duration(duration_ms):
    if not isinstance(duration_ms, (int, float)) or duration_ms < 0:
        return "直播／未知"
    total_seconds = int(duration_ms // 1000)
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


class TrackSelect(discord.ui.Select):
    def __init__(self, cog, requester_id, tracks):
        self.cog = cog
        self.requester_id = requester_id
        self.tracks = tracks
        options = []
        for index, track in enumerate(tracks):
            artist = track.get("author") or "未知歌手"
            description = f"{artist} · {_format_duration(track.get('duration_ms'))}"[:100]
            options.append(discord.SelectOption(
                label=track.get("title", "未知歌曲")[:100],
                description=description,
                value=str(index),
            ))
        super().__init__(placeholder="選擇要播放的歌曲", options=options, min_values=1, max_values=1)

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.requester_id:
            return await interaction.response.send_message("這份選歌清單只限發起者使用。", ephemeral=True)
        selected = self.tracks[int(self.values[0])]
        self.view.stop()
        await interaction.response.defer()
        await self.cog._queue_track(interaction, selected, edit_original=True)


class SearchResultsView(discord.ui.View):
    def __init__(self, cog, requester_id, tracks):
        super().__init__(timeout=120)
        self.add_item(TrackSelect(cog, requester_id, tracks))


class MusicPlayerView(discord.ui.View):
    def __init__(self, cog, guild_id, channel_id):
        super().__init__(timeout=3600)
        self.cog = cog
        self.guild_id = guild_id
        self.channel_id = channel_id
        self.message = None

    async def interaction_check(self, interaction: discord.Interaction):
        guild = interaction.guild
        member_voice = getattr(interaction.user, "voice", None)
        voice_client = guild.voice_client if guild else None
        if guild is None or guild.id != self.guild_id:
            await interaction.response.send_message("這個播放器不屬於目前的伺服器。", ephemeral=True)
            return False
        if not voice_client or not member_voice or not member_voice.channel or member_voice.channel.id != voice_client.channel.id:
            await interaction.response.send_message("請先加入 Bot 所在的語音頻道，再使用播放器控制。", ephemeral=True)
            return False
        if guild.id in self.cog.suspended_for_ai:
            await interaction.response.send_message("此伺服器正在使用 AI 語音，音樂控制暫時停用。", ephemeral=True)
            return False
        return True

    async def _refresh_after_change(self, interaction):
        await asyncio.sleep(0.4)
        try:
            await interaction.edit_original_response(
                embed=self.cog._player_embed(interaction.guild),
                view=self,
            )
        except discord.HTTPException:
            logger.warning("Could not refresh music player card: guild_id=%s", self.guild_id)

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True
        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                logger.warning("Could not disable expired music player controls: guild_id=%s", self.guild_id)

    @discord.ui.button(label="上一首", emoji="⏮️", style=discord.ButtonStyle.secondary, row=0)
    async def previous(self, interaction: discord.Interaction, button: discord.ui.Button):
        history = self.cog.history.get(self.guild_id, [])
        if not history:
            return await interaction.response.send_message("目前沒有上一首歌曲紀錄。", ephemeral=True)
        voice_client = interaction.guild.voice_client
        track = history.pop()
        self.cog.queues.setdefault(self.guild_id, []).insert(0, track)
        if voice_client.is_playing() or voice_client.is_paused():
            voice_client.stop()
        await interaction.response.defer()
        await self._refresh_after_change(interaction)

    @discord.ui.button(label="暫停", emoji="⏸️", style=discord.ButtonStyle.secondary, row=0)
    async def pause_resume(self, interaction: discord.Interaction, button: discord.ui.Button):
        voice_client = interaction.guild.voice_client
        if voice_client.is_playing():
            voice_client.pause()
            button.label, button.emoji = "繼續", "▶️"
        elif voice_client.is_paused():
            voice_client.resume()
            button.label, button.emoji = "暫停", "⏸️"
        else:
            return await interaction.response.send_message("目前沒有正在播放的歌曲。", ephemeral=True)
        await interaction.response.edit_message(
            embed=self.cog._player_embed(interaction.guild),
            view=self,
        )

    @discord.ui.button(label="下一首", emoji="⏭️", style=discord.ButtonStyle.secondary, row=0)
    async def skip(self, interaction: discord.Interaction, button: discord.ui.Button):
        voice_client = interaction.guild.voice_client
        if not voice_client.is_playing() and not voice_client.is_paused():
            return await interaction.response.send_message("目前沒有可跳過的歌曲。", ephemeral=True)
        voice_client.stop()
        await interaction.response.defer()
        await self._refresh_after_change(interaction)

    @discord.ui.button(label="待播清單", emoji="🎼", style=discord.ButtonStyle.secondary, row=1)
    async def show_queue(self, interaction: discord.Interaction, button: discord.ui.Button):
        tracks = self.cog.queues.get(self.guild_id, [])
        if not tracks:
            return await interaction.response.send_message("待播清單目前是空的。", ephemeral=True)
        lines = [f"`{index}.` {track.get('title', '未知歌曲')} · {_format_duration(track.get('duration_ms'))}"
                 for index, track in enumerate(tracks[:10], start=1)]
        if len(tracks) > 10:
            lines.append(f"…還有 {len(tracks) - 10} 首")
        await interaction.response.send_message("\n".join(lines), ephemeral=True)

    @discord.ui.button(label="不重複", emoji="🔁", style=discord.ButtonStyle.secondary, row=1)
    async def toggle_repeat(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.guild_id in self.cog.loop_enabled:
            self.cog.loop_enabled.remove(self.guild_id)
            button.label = "不重複"
        else:
            self.cog.loop_enabled.add(self.guild_id)
            button.label = "單曲循環"
        await interaction.response.edit_message(
            embed=self.cog._player_embed(interaction.guild),
            view=self,
        )

    @discord.ui.button(label="音量 65%", emoji="🔊", style=discord.ButtonStyle.secondary, row=1)
    async def change_volume(self, interaction: discord.Interaction, button: discord.ui.Button):
        levels = (0.35, 0.65, 1.0)
        current = self.cog.volumes.get(self.guild_id, 0.65)
        try:
            next_level = levels[(levels.index(current) + 1) % len(levels)]
        except ValueError:
            next_level = levels[0]
        self.cog.volumes[self.guild_id] = next_level
        source = getattr(interaction.guild.voice_client, "source", None)
        if isinstance(source, discord.PCMVolumeTransformer):
            source.volume = next_level
        button.label = f"音量 {int(next_level * 100)}%"
        await interaction.response.edit_message(
            embed=self.cog._player_embed(interaction.guild),
            view=self,
        )

    @discord.ui.button(label="停止播放", emoji="⏹️", style=discord.ButtonStyle.danger, row=1)
    async def stop_playback(self, interaction: discord.Interaction, button: discord.ui.Button):
        guild = interaction.guild
        self.cog.queues[guild.id] = []
        self.cog.current.pop(guild.id, None)
        voice_client = guild.voice_client
        if voice_client and (voice_client.is_playing() or voice_client.is_paused()):
            voice_client.stop()
        if voice_client and self.cog._saved_channel_id(guild.id) is None:
            await voice_client.disconnect(force=True)
        await interaction.response.edit_message(
            embed=self.cog._player_embed(guild, status_note="播放已停止。"),
            view=None,
        )
        self.stop()


LAVALINK_REST = "http://" + "localhost:2333/v4/loadtracks"
LAVALINK_HEADERS = {"Authorization": "weiguo_lavalink_pass"}
FFMPEG_OPTS = {"before_options": "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5", "options": "-vn"}

class Music(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.queues = {}
        self.current = {}
        self.history = {}
        self.loop_enabled = set()
        self.volumes = {}
        self.autocomplete_results = {}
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

    async def _search_tracks(self, query: str):
        identifier = query if query.startswith(("http://", "https://")) else f"scsearch:{query}"
        try:
            url = f"{LAVALINK_REST}?identifier={urllib.parse.quote(identifier)}"
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    url,
                    headers=LAVALINK_HEADERS,
                    timeout=aiohttp.ClientTimeout(total=10),
                ) as response:
                    response.raise_for_status()
                    data = await response.json()
            load_type = data.get("loadType")
            if load_type == "track":
                raw_tracks = [data.get("data")]
            elif load_type == "search":
                raw_tracks = data.get("data") or []
            elif load_type == "playlist":
                raw_tracks = (data.get("data") or {}).get("tracks") or []
            else:
                raw_tracks = []
            tracks = []
            for raw_track in raw_tracks:
                if not isinstance(raw_track, dict):
                    continue
                info = raw_track.get("info") or {}
                uri = info.get("uri")
                if not uri:
                    continue
                tracks.append({
                    "title": info.get("title") or "未知歌曲",
                    "uri": uri,
                    "author": info.get("author") or "未知歌手",
                    "duration_ms": info.get("length"),
                    "artwork_url": info.get("artworkUrl"),
                })
            if tracks:
                return tracks[:10]
        except Exception:
            logger.warning("Lavalink track search failed; trying yt-dlp fallback", exc_info=True)

        search_query = query if query.startswith(("http://", "https://")) else f"scsearch10:{query}"
        def search_soundcloud():
            with yt_dlp.YoutubeDL({"format": "bestaudio/best", "quiet": True, "no_warnings": True}) as ydl:
                result = ydl.extract_info(search_query, download=False)
            entries = result.get("entries") if isinstance(result, dict) else None
            raw_tracks = [track for track in (entries or [result]) if isinstance(track, dict)]
            tracks = []
            for raw_track in raw_tracks[:10]:
                uri = raw_track.get("webpage_url") or raw_track.get("original_url")
                stream_url = raw_track.get("url")
                if not uri or not stream_url:
                    continue
                duration = raw_track.get("duration")
                tracks.append({
                    "title": raw_track.get("title") or "未知歌曲",
                    "uri": uri,
                    "author": raw_track.get("uploader") or raw_track.get("artist") or "未知歌手",
                    "duration_ms": int(duration * 1000) if isinstance(duration, (int, float)) else None,
                    "artwork_url": raw_track.get("thumbnail"),
                    "stream_url": stream_url,
                })
            return tracks

        try:
            return await asyncio.to_thread(search_soundcloud)
        except Exception:
            logger.warning("SoundCloud search failed: query=%r", query, exc_info=True)
            return []

    async def _search_track(self, query: str):
        tracks = await self._search_tracks(query)
        return tracks[0] if tracks else None

    def _take_autocomplete_track(self, interaction: discord.Interaction, value: str):
        cached = self.autocomplete_results.pop(value, None)
        if not cached or cached["expires_at"] <= time.monotonic():
            return None
        if cached["user_id"] != interaction.user.id or cached["guild_id"] != interaction.guild_id:
            return None
        return cached["track"]

    def _player_embed(self, guild: discord.Guild, status_note=None, queued_track=None):
        track = self.current.get(guild.id)
        if track:
            embed = discord.Embed(
                title="🎵 正在播放",
                description=f"[{track.get('title', '未知歌曲')}]({track.get('uri', '')})",
                color=0x22C55E,
            )
            embed.add_field(name="歌手", value=track.get("author") or "未知歌手", inline=True)
            embed.add_field(name="歌曲長度", value=_format_duration(track.get("duration_ms")), inline=True)
            if track.get("requester"):
                embed.add_field(name="點播者", value=track["requester"], inline=True)
            artwork = track.get("artwork_url")
            if isinstance(artwork, str) and artwork.startswith(("http://", "https://")):
                embed.set_thumbnail(url=artwork)
        else:
            embed = discord.Embed(title="🎵 音樂播放器", description=status_note or "目前沒有正在播放的歌曲。", color=0x64748B)
        queue = self.queues.get(guild.id, [])
        embed.add_field(name="待播清單", value=f"{len(queue)} 首", inline=True)
        embed.add_field(name="音量", value=f"{int(self.volumes.get(guild.id, 0.65) * 100)}%", inline=True)
        embed.add_field(name="循環", value="單曲循環" if guild.id in self.loop_enabled else "關閉", inline=True)
        if queued_track:
            embed.add_field(
                name="已加入待播",
                value=f"{queued_track.get('title', '未知歌曲')} · {_format_duration(queued_track.get('duration_ms'))}",
                inline=False,
            )
        if status_note and track:
            embed.set_footer(text=status_note)
        return embed

    async def _queue_track(self, interaction: discord.Interaction, track: dict, edit_original=False):
        guild = interaction.guild
        if not guild or guild.id in self.suspended_for_ai:
            message = "❌ 此伺服器目前無法播放音樂。"
            if edit_original:
                return await interaction.edit_original_response(content=message, embed=None, view=None)
            return await interaction.followup.send(message, ephemeral=True)
        voice_state = getattr(interaction.user, "voice", None)
        voice_channel = getattr(voice_state, "channel", None)
        if not voice_channel:
            message = "❌ 請先加入語音頻道再點歌。"
            if edit_original:
                return await interaction.edit_original_response(content=message, embed=None, view=None)
            return await interaction.followup.send(message, ephemeral=True)
        saved_channel_id = self._saved_channel_id(guild.id)
        voice_client = guild.voice_client
        if saved_channel_id and voice_channel.id != saved_channel_id:
            message = "❌ Bot 已設定常駐在另一個語音頻道，請先切換到該頻道或取消常駐。"
            if edit_original:
                return await interaction.edit_original_response(content=message, embed=None, view=None)
            return await interaction.followup.send(message, ephemeral=True)
        try:
            track = await self._ensure_stream(track)
            if voice_client is None:
                voice_client = await voice_channel.connect(self_deaf=True)
            elif voice_client.channel != voice_channel:
                await voice_client.move_to(voice_channel)
        except Exception as error:
            logger.exception("Could not prepare music playback: guild_id=%s", guild.id)
            message = f"❌ 音樂準備失敗：{error}"
            if edit_original:
                return await interaction.edit_original_response(content=message, embed=None, view=None)
            return await interaction.followup.send(message, ephemeral=True)

        track["requester"] = getattr(interaction.user, "display_name", interaction.user.name)
        self._save_voice_channel(guild.id, voice_channel.id)
        queue = self.queues.setdefault(guild.id, [])
        start_now = not voice_client.is_playing() and not voice_client.is_paused()
        queue.append(track)
        if start_now:
            self._play_next(guild)
        embed = self._player_embed(guild, queued_track=None if start_now else track)
        view = MusicPlayerView(self, guild.id, voice_channel.id)
        if edit_original:
            message = await interaction.edit_original_response(content=None, embed=embed, view=view)
        else:
            message = await interaction.followup.send(embed=embed, view=view, wait=True)
        view.message = message
        return message

    def _play_next(self, guild: discord.Guild):
        if guild.id in self.suspended_for_ai:
            return
        vc = guild.voice_client
        queue = self.queues.get(guild.id, [])
        if not vc or not queue:
            return
        track = queue.pop(0)
        self.current[guild.id] = track
        source = discord.PCMVolumeTransformer(
            discord.FFmpegPCMAudio(track["stream_url"], **FFMPEG_OPTS),
            volume=self.volumes.get(guild.id, 0.65),
        )

        def after_play(error):
            if error:
                logger.error("Music playback failed: guild_id=%s error=%r", guild.id, error)

            def advance():
                if guild.id in self.suspended_for_ai:
                    return
                finished = self.current.pop(guild.id, None)
                if finished and not error:
                    if guild.id in self.loop_enabled:
                        self.queues.setdefault(guild.id, []).insert(0, finished)
                    else:
                        history = self.history.setdefault(guild.id, [])
                        history.append(finished)
                        del history[:-20]
                self._play_next(guild)

            self.bot.loop.call_soon_threadsafe(advance)

        vc.play(source, after=after_play)

    @app_commands.command(name="play", description="搜尋歌曲並使用播放控制卡片")
    @app_commands.describe(query="輸入歌名選擇候選歌曲，或貼上 SoundCloud 音訊網址")
    async def play(self, interaction: discord.Interaction, query: str):
        if not interaction.guild:
            return await interaction.response.send_message("❌ 請在伺服器中使用此指令。", ephemeral=True)
        if interaction.guild.id in self.suspended_for_ai:
            return await interaction.response.send_message("❌ 此伺服器正在使用 AI 語音，請等對話結束後再播放音樂。", ephemeral=True)
        voice_state = getattr(interaction.user, "voice", None)
        if not voice_state or not voice_state.channel:
            return await interaction.response.send_message("❌ 請先加入一個語音頻道再點歌！", ephemeral=True)
        await interaction.response.defer()

        track = self._take_autocomplete_track(interaction, query)
        if query.startswith("m-") and track is None:
            return await interaction.followup.send("❌ 選歌項目已過期，請重新輸入歌名後選擇歌曲。", ephemeral=True)
        if track:
            return await self._queue_track(interaction, track)

        tracks = await self._search_tracks(query)
        if not tracks:
            return await interaction.followup.send("❌ 找不到符合的 SoundCloud 音訊，請換個關鍵字或網址。", ephemeral=True)
        if len(tracks) == 1:
            return await self._queue_track(interaction, tracks[0])
        return await interaction.followup.send(
            "🎵 找到多首符合歌曲，請依歌手與長度選擇：",
            view=SearchResultsView(self, interaction.user.id, tracks),
            ephemeral=True,
        )

    @play.autocomplete("query")
    async def play_autocomplete(self, interaction: discord.Interaction, current: str):
        query = current.strip()
        if len(query) < 2:
            return []
        now = time.monotonic()
        self.autocomplete_results = {
            token: cached for token, cached in self.autocomplete_results.items()
            if cached["expires_at"] > now
        }
        tracks = await self._search_tracks(query)
        choices = []
        for track in tracks[:25]:
            token = f"m-{uuid.uuid4().hex[:20]}"
            self.autocomplete_results[token] = {
                "user_id": interaction.user.id,
                "guild_id": interaction.guild_id,
                "expires_at": now + 180,
                "track": track,
            }
            title = track.get("title", "未知歌曲")
            artist = track.get("author") or "未知歌手"
            label = f"{title} — {artist} · {_format_duration(track.get('duration_ms'))}"[:100]
            choices.append(app_commands.Choice(name=label, value=token))
        return choices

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
