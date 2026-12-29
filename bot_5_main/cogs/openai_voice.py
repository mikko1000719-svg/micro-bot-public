# -*- coding: utf-8 -*-
"""Opt-in, ten-minute Discord voice conversations using OpenAI GPT-Live."""
import asyncio
import array
import base64
import json
import logging
import os
import queue
import time

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, voice_recv


logger = logging.getLogger(__name__)
LIVE_URL = "wss://api.openai.com/v1/live/sessions"
SESSION_LIMIT_SECONDS = 10 * 60
INPUT_QUEUE_LIMIT = 100
OUTPUT_QUEUE_LIMIT = 100
OUTPUT_FRAME_BYTES = 3840  # 20 ms of 48 kHz, stereo, signed 16-bit PCM


def _discord_pcm_to_live_pcm(pcm):
    """Convert Discord 48 kHz stereo PCM to 24 kHz mono PCM."""
    samples = array.array("h")
    usable = len(pcm) - (len(pcm) % 4)
    samples.frombytes(pcm[:usable])
    mono_24k = array.array("h")
    for index in range(0, len(samples) - 3, 4):
        value = (samples[index] + samples[index + 1] + samples[index + 2] + samples[index + 3]) // 4
        mono_24k.append(value)
    return mono_24k.tobytes()


def _live_pcm_to_discord_pcm(pcm):
    """Convert 24 kHz mono PCM to 48 kHz stereo PCM for Discord playback."""
    samples = array.array("h")
    samples.frombytes(pcm[:len(pcm) - (len(pcm) % 2)])
    stereo_48k = array.array("h")
    for sample in samples:
        stereo_48k.extend((sample, sample, sample, sample))
    return stereo_48k.tobytes()


class QueuedPCMSource(discord.AudioSource):
    def __init__(self):
        self.frames = queue.Queue(maxsize=OUTPUT_QUEUE_LIMIT)
        self.buffer = bytearray()
        self.closed = False

    def is_opus(self):
        return False

    def read(self):
        if self.closed:
            return b""
        try:
            return self.frames.get_nowait()
        except queue.Empty:
            return bytes(OUTPUT_FRAME_BYTES)

    def push(self, pcm):
        if self.closed:
            return
        self.buffer.extend(_live_pcm_to_discord_pcm(pcm))
        while len(self.buffer) >= OUTPUT_FRAME_BYTES:
            frame = bytes(self.buffer[:OUTPUT_FRAME_BYTES])
            del self.buffer[:OUTPUT_FRAME_BYTES]
            try:
                self.frames.put_nowait(frame)
            except queue.Full:
                logger.warning("Voice playback queue full; dropping an audio frame")

    def clear(self):
        self.buffer.clear()
        while True:
            try:
                self.frames.get_nowait()
            except queue.Empty:
                break

    def cleanup(self):
        self.closed = True
        self.clear()


class InitiatorAudioSink(voice_recv.AudioSink):
    def __init__(self, session):
        super().__init__()
        self.session = session
        self.last_packet_at = 0.0

    def wants_opus(self):
        return False

    def write(self, user, data):
        if user is None or user.id != self.session.initiator_id or not data.pcm:
            return

        now = time.monotonic()
        if now - self.last_packet_at > 0.7:
            self.session.loop.call_soon_threadsafe(self.session.interrupt_playback)
        self.last_packet_at = now

        pcm = _discord_pcm_to_live_pcm(data.pcm)
        if pcm and self.session.active:
            self.session.loop.call_soon_threadsafe(self.session.enqueue_audio, pcm)

    def cleanup(self):
        pass


class VoiceSession:
    def __init__(self, cog, guild, channel, initiator):
        self.cog = cog
        self.bot = cog.bot
        self.guild = guild
        self.channel = channel
        self.initiator_id = initiator.id
        self.loop = asyncio.get_running_loop()
        self.active = False
        self.voice_client = None
        self.websocket = None
        self.http_session = None
        self.session_started = False
        self.audio_queue = asyncio.Queue(maxsize=INPUT_QUEUE_LIMIT)
        self.audio_source = QueuedPCMSource()
        self.input_audio_frames = 0
        self.output_audio_chunks = 0
        self.tasks = []
        self.timer_task = None
        self.stop_lock = asyncio.Lock()
        self.closed_event = asyncio.Event()
        self.last_user_packet = 0.0
        self.session_deadline = None
        self.stop_reason = None

    def enqueue_audio(self, pcm):
        if not self.active:
            return
        self.input_audio_frames += 1
        if self.input_audio_frames == 1:
            logger.info("Received initiator audio: guild_id=%s user_id=%s", self.guild.id, self.initiator_id)
        try:
            self.audio_queue.put_nowait(pcm)
        except asyncio.QueueFull:
            logger.warning("Voice input queue full; dropping an audio frame")

    def interrupt_playback(self):
        if not self.active or not self.voice_client:
            return
        if self.voice_client.is_playing():
            self.voice_client.stop()
        self.audio_source = QueuedPCMSource()

    def queue_output(self, pcm):
        if not self.active or not self.voice_client:
            return
        if self.audio_source.closed:
            self.audio_source = QueuedPCMSource()
        self.audio_source.push(pcm)
        if not self.voice_client.is_playing():
            self.voice_client.play(self.audio_source, after=self._playback_finished)

    async def start(self):
        api_key = os.getenv("OPENAI_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("伺服器尚未設定 OPENAI_API_KEY。")

        self.http_session = aiohttp.ClientSession()
        try:
            self.websocket = await self.http_session.ws_connect(
                LIVE_URL,
                headers={"Authorization": f"Bearer {api_key}"},
                heartbeat=30,
                timeout=20
            )
            await self.websocket.send_json({
                "type": "session.start",
                "session": {
                    "model": "gpt-live-1.1",
                    "instructions": (
                        "你是微國機器人5的語音助理，使用自然、精簡的繁體中文回答。"
                        "清楚說明你是 AI 生成語音。尊重使用者，不要假裝真人。"
                    ),
                    "audio": {
                        "format": {"type": "audio/pcm", "rate": 24000},
                        "output": {"voice": "marin"}
                    }
                }
            })
            await self._wait_until_started()
            self.session_started = True
            self.session_deadline = self.loop.time() + SESSION_LIMIT_SECONDS
            await self._connect_discord_voice()
        except Exception:
            await self._release_resources()
            raise

        if self.loop.time() >= self.session_deadline:
            await self._release_resources()
            raise RuntimeError("語音連線設定逾時，請重新開始。")

        self.active = True
        logger.info(
            "Discord voice AI session active: guild_id=%s channel_id=%s initiator_id=%s",
            self.guild.id, self.channel.id, self.initiator_id
        )
        try:
            self.timer_task = asyncio.create_task(self._session_timer())
            self.tasks = [
                asyncio.create_task(self._send_audio()),
                asyncio.create_task(self._receive_audio())
            ]
            self.voice_client.listen(InitiatorAudioSink(self))
        except Exception:
            await self.stop("無法啟動語音接收。")
            raise

    async def _release_resources(self):
        if self.voice_client:
            try:
                await self.voice_client.disconnect(force=True)
            except Exception:
                logger.exception("Failed to release Discord voice connection after startup error")
            self.voice_client = None
        if self.websocket and not self.websocket.closed:
            if self.session_started:
                try:
                    await self.websocket.send_json({"type": "session.close"})
                    deadline = self.loop.time() + 3
                    while self.loop.time() < deadline:
                        message = await asyncio.wait_for(
                            self.websocket.receive(), timeout=deadline - self.loop.time()
                        )
                        if message.type != aiohttp.WSMsgType.TEXT:
                            break
                        if json.loads(message.data).get("type") == "session.closed":
                            break
                except Exception:
                    logger.warning("OpenAI Live session did not close after Discord startup failure")
            await self.websocket.close()
            self.websocket = None
        if self.http_session:
            await self.http_session.close()
            self.http_session = None

    async def _wait_until_started(self):
        deadline = self.loop.time() + 20
        while True:
            remaining = deadline - self.loop.time()
            if remaining <= 0:
                raise RuntimeError("連接 OpenAI 語音服務逾時。")
            try:
                message = await asyncio.wait_for(self.websocket.receive(), timeout=remaining)
            except asyncio.TimeoutError as error:
                raise RuntimeError("連接 OpenAI 語音服務逾時。") from error
            if message.type != aiohttp.WSMsgType.TEXT:
                raise RuntimeError("OpenAI 語音連線意外中斷。")
            event = json.loads(message.data)
            if event.get("type") == "session.started":
                logger.info("OpenAI Live session started: guild_id=%s", self.guild.id)
                return
            if event.get("type") in ("error", "session.error"):
                error_data = event.get("error") or {}
                error_code = error_data.get("code") if isinstance(error_data, dict) else None
                logger.error("OpenAI Live rejected session startup: guild_id=%s code=%s", self.guild.id, error_code or "unknown")
                raise RuntimeError("OpenAI 語音服務拒絕建立連線，請確認 API 權限、模型存取與額度。")

    async def _connect_discord_voice(self):
        existing = self.guild.voice_client
        if existing and not isinstance(existing, voice_recv.VoiceRecvClient):
            raise RuntimeError("機器人目前正在使用其他語音連線，請先停止音樂播放再開始語音對話。")
        if existing and existing.channel != self.channel:
            await existing.move_to(self.channel)
            self.voice_client = existing
        elif existing:
            self.voice_client = existing
        else:
            self.voice_client = await self.channel.connect(cls=voice_recv.VoiceRecvClient)

    def _playback_finished(self, error):
        if error and self.active:
            logger.error("Discord voice playback failed: %s", error)
        if self.active:
            self.loop.call_soon_threadsafe(self._resume_playback)

    def _resume_playback(self):
        if (
            self.active
            and self.voice_client
            and self.voice_client.is_connected()
            and not self.voice_client.is_playing()
            and not self.audio_source.closed
            and not self.audio_source.frames.empty()
        ):
            self.voice_client.play(self.audio_source, after=self._playback_finished)

    async def _send_audio(self):
        try:
            while self.active and self.websocket and not self.websocket.closed:
                pcm = await self.audio_queue.get()
                await self.websocket.send_json({
                    "type": "session.input_audio.append",
                    "audio": base64.b64encode(pcm).decode("ascii")
                })
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Unable to send voice audio to OpenAI")
            await self.stop("語音服務連線中斷，對話已結束。")

    async def _receive_audio(self):
        try:
            async for message in self.websocket:
                if message.type != aiohttp.WSMsgType.TEXT:
                    continue
                event = json.loads(message.data)
                event_type = event.get("type")
                if event_type == "session.output_audio.delta":
                    self.output_audio_chunks += 1
                    if self.output_audio_chunks == 1:
                        logger.info("Received first AI audio chunk: guild_id=%s", self.guild.id)
                    self.queue_output(base64.b64decode(event.get("delta", "")))
                elif event_type == "session.closed":
                    self.closed_event.set()
                    break
                elif event_type in ("error", "session.error"):
                    logger.error("OpenAI Live returned an error event")
                    await self.stop("語音服務發生錯誤，對話已結束。")
                    break
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("OpenAI voice receive loop failed")
            await self.stop("語音服務連線中斷，對話已結束。")
        finally:
            self.closed_event.set()
            if self.active:
                await self.stop("語音服務已關閉，對話已結束。")

    async def _session_timer(self):
        remaining = max(0, self.session_deadline - self.loop.time())
        await asyncio.sleep(remaining)
        await self.stop("語音對話已達 10 分鐘上限，已自動結束。")

    async def stop(self, reason=None):
        async with self.stop_lock:
            if not self.active and self.websocket is None and self.http_session is None:
                return
            self.active = False
            self.stop_reason = reason
            if reason:
                logger.info("Closing voice AI session for guild %s: %s", self.guild.id, reason)
            current = asyncio.current_task()
            sender = self.tasks[0] if self.tasks else None
            receiver = self.tasks[1] if len(self.tasks) > 1 else None

            if self.voice_client:
                try:
                    if self.voice_client.is_listening():
                        self.voice_client.stop_listening()
                except Exception:
                    logger.exception("Failed to stop Discord voice receive")
                try:
                    if self.voice_client.is_playing():
                        self.voice_client.stop()
                    await self.voice_client.disconnect(force=True)
                except Exception:
                    logger.exception("Failed to disconnect Discord voice client")

            if sender and sender is not current and not sender.done():
                sender.cancel()
                await asyncio.gather(sender, return_exceptions=True)

            if self.websocket and not self.websocket.closed:
                if not self.closed_event.is_set():
                    try:
                        await self.websocket.send_json({"type": "session.close"})
                        if current is not receiver:
                            await asyncio.wait_for(self.closed_event.wait(), timeout=3)
                    except Exception:
                        logger.warning("OpenAI Live session did not close gracefully")
                await self.websocket.close()

            for task in self.tasks:
                if task is not current and not task.done():
                    task.cancel()
            remaining_tasks = [task for task in self.tasks if task is not current]
            if remaining_tasks:
                await asyncio.gather(*remaining_tasks, return_exceptions=True)
            if self.timer_task and self.timer_task is not current and not self.timer_task.done():
                self.timer_task.cancel()

            self.audio_source.cleanup()
            if self.http_session:
                await self.http_session.close()
                self.http_session = None
            self.websocket = None
            self.cog.sessions.pop(self.guild.id, None)


class VoiceConsentView(discord.ui.View):
    def __init__(self, cog, guild, channel, initiator):
        super().__init__(timeout=120)
        self.cog = cog
        self.guild = guild
        self.channel = channel
        self.initiator = initiator

    @discord.ui.button(label="同意並開始 10 分鐘語音對話", style=discord.ButtonStyle.primary)
    async def consent(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.initiator.id:
            await interaction.response.send_message("只有發起指令的成員可以同意並開始。", ephemeral=True)
            return
        if not isinstance(interaction.user, discord.Member) or not interaction.user.voice or interaction.user.voice.channel != self.channel:
            await interaction.response.send_message("請先回到原本的語音頻道，再重新使用 /voice_start。", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        notice = None
        try:
            if not interaction.channel or not hasattr(interaction.channel, "send"):
                raise RuntimeError("無法在目前文字頻道顯示語音 AI 提示，請換一個頻道再試。")
            notice = await interaction.channel.send(
                f"🎙️ {self.initiator.mention} 正在啟動微國機器人5語音 AI。"
                "只處理發起者語音，音訊會即時傳送至 OpenAI；AI 回覆是合成語音，最多 10 分鐘。",
                allowed_mentions=discord.AllowedMentions(users=[self.initiator])
            )
            await self.cog.start_session(self.guild, self.channel, self.initiator)
        except Exception as error:
            logger.exception(
                "Voice AI startup failed: guild_id=%s channel_id=%s initiator_id=%s",
                self.guild.id, self.channel.id, self.initiator.id
            )
            if notice:
                try:
                    await notice.edit(content="❌ 語音 AI 未能啟動，沒有開始語音對話。", allowed_mentions=discord.AllowedMentions.none())
                except discord.HTTPException:
                    logger.warning("Could not update failed voice AI disclosure message")
            await interaction.edit_original_response(content=f"❌ 無法開始語音對話：{error}", view=None)
            return
        await interaction.edit_original_response(
            content="✅ 語音對話已開始。只會處理你的語音，不會保存錄音或逐字稿；10 分鐘後自動結束。",
            view=None
        )
        try:
            await notice.edit(
                content=f"🎙️ {self.initiator.mention} 已啟動微國機器人5語音 AI。"
                "只處理發起者語音，音訊會即時傳送至 OpenAI；AI 回覆是合成語音，最多 10 分鐘。",
                allowed_mentions=discord.AllowedMentions(users=[self.initiator])
            )
        except discord.HTTPException:
            logger.warning("Could not update voice AI disclosure message")


class OpenAIVoice(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.sessions = {}

    async def start_session(self, guild, channel, initiator):
        if guild.id in self.sessions:
            raise RuntimeError("此伺服器已有一場語音 AI 對話。")
        session = VoiceSession(self, guild, channel, initiator)
        self.sessions[guild.id] = session
        try:
            await session.start()
        except Exception:
            await session._release_resources()
            self.sessions.pop(guild.id, None)
            raise
        return session

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        session = self.sessions.get(member.guild.id)
        if not session:
            return
        bot_left = self.bot.user and member.id == self.bot.user.id and after.channel != session.channel
        initiator_left = member.id == session.initiator_id and after.channel != session.channel
        if initiator_left or bot_left:
            await session.stop("發起者或機器人離開語音頻道。")

    @app_commands.command(name="voice_start", description="同意後啟動最多 10 分鐘的語音 AI 對話")
    async def voice_start(self, interaction: discord.Interaction):
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("❌ 請在伺服器中使用此指令。", ephemeral=True)
            return
        if not os.getenv("OPENAI_API_KEY", "").strip():
            await interaction.response.send_message("❌ 伺服器尚未設定 OPENAI_API_KEY。", ephemeral=True)
            return
        if not interaction.user.voice or not interaction.user.voice.channel:
            await interaction.response.send_message("❌ 請先加入語音頻道。", ephemeral=True)
            return
        if interaction.guild.id in self.sessions:
            await interaction.response.send_message("❌ 此伺服器已有一場語音 AI 對話。", ephemeral=True)
            return

        await interaction.response.send_message(
            "開始後，機器人只會接收並處理你的語音，不會保存錄音或逐字稿；"
            "音訊會即時傳送至 OpenAI API。AI 回覆是合成語音，服務可能產生 API 費用。"
            "對話最多 10 分鐘，也可以隨時用 /voice_stop 結束。按下按鈕代表你同意開始。",
            view=VoiceConsentView(self, interaction.guild, interaction.user.voice.channel, interaction.user),
            ephemeral=True
        )

    @app_commands.command(name="voice_stop", description="結束目前伺服器的語音 AI 對話")
    async def voice_stop(self, interaction: discord.Interaction):
        if not interaction.guild:
            await interaction.response.send_message("❌ 請在伺服器中使用此指令。", ephemeral=True)
            return
        session = self.sessions.get(interaction.guild.id)
        if not session:
            await interaction.response.send_message("目前沒有進行中的語音 AI 對話。", ephemeral=True)
            return
        if interaction.user.id != session.initiator_id:
            member = interaction.user if isinstance(interaction.user, discord.Member) else None
            if not member or not (member.guild_permissions.manage_guild or member.guild_permissions.administrator):
                await interaction.response.send_message("只有發起者或伺服器管理員可以結束這場對話。", ephemeral=True)
                return

        await interaction.response.defer(ephemeral=True, thinking=True)
        await session.stop("已由使用者結束。")
        await interaction.followup.send("✅ 語音對話已結束，機器人已離開語音頻道。", ephemeral=True)

    async def cog_unload(self):
        await asyncio.gather(*(session.stop("機器人重新載入。") for session in list(self.sessions.values())))


async def setup(bot):
    await bot.add_cog(OpenAIVoice(bot))
