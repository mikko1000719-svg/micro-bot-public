# -*- coding: utf-8 -*-
"""Local speech recognition and Edge TTS with Gemini responses."""
import asyncio
import logging
import os
import tempfile
import threading
import time
import wave

import discord
import edge_tts
from discord import app_commands
from discord.ext import commands, voice_recv


logger = logging.getLogger(__name__)
SESSION_LIMIT_SECONDS = 10 * 60
SILENCE_SECONDS = 1.2
MIN_AUDIO_BYTES = int(48000 * 2 * 2 * 0.35)
MAX_AUDIO_BYTES = int(48000 * 2 * 2 * 15)
MAX_REPLY_CHARACTERS = 600
WHISPER_MODEL_NAME = os.getenv("VOICE_WHISPER_MODEL", "tiny").strip() or "tiny"
TTS_VOICE = os.getenv("VOICE_TTS_VOICE", "zh-CN-XiaoxiaoNeural").strip() or "zh-CN-XiaoxiaoNeural"
_whisper_model = None
_whisper_model_lock = threading.Lock()
_whisper_inference_lock = threading.Lock()


def _get_whisper_model():
    global _whisper_model
    if _whisper_model is None:
        with _whisper_model_lock:
            if _whisper_model is None:
                from faster_whisper import WhisperModel

                _whisper_model = WhisperModel(
                    WHISPER_MODEL_NAME,
                    device="cpu",
                    compute_type="int8",
                )
    return _whisper_model


def _transcribe_pcm(pcm):
    fd, wav_path = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    try:
        with wave.open(wav_path, "wb") as wav_file:
            wav_file.setnchannels(2)
            wav_file.setsampwidth(2)
            wav_file.setframerate(48000)
            wav_file.writeframes(pcm)

        with _whisper_inference_lock:
            segments, _ = _get_whisper_model().transcribe(
                wav_path,
                language="zh",
                beam_size=2,
                vad_filter=False,
                initial_prompt="以下是繁體中文的日常語音對話。",
            )
            return "".join(segment.text for segment in segments).strip()
    finally:
        try:
            os.unlink(wav_path)
        except FileNotFoundError:
            pass


def _install_dave_voice_recv():
    import davey
    from nacl.exceptions import CryptoError
    from discord.ext.voice_recv import opus as voice_opus
    from discord.ext.voice_recv import reader as reader_module
    from discord.ext.voice_recv import rtp as voice_rtp
    from discord.opus import Decoder, OpusError

    reader_class = reader_module.AudioReader
    if not getattr(reader_class, "_custom_voice_dave", False):
        original_init = reader_class.__init__

        def patched_init(reader, *args, **kwargs):
            original_init(reader, *args, **kwargs)
            voice_client = reader.voice_client
            transport_decrypt = reader.decryptor.decrypt_rtp
            key = getattr(voice_client, "secret_key", None)
            state = {"key": bytes(key) if key else None, "failures": 0}

            def decrypt_rtp(packet):
                try:
                    data = transport_decrypt(packet)
                except CryptoError:
                    current_key = getattr(voice_client, "secret_key", None)
                    if current_key and bytes(current_key) != state["key"]:
                        try:
                            reader.update_secret_key(bytes(current_key))
                            state["key"] = bytes(current_key)
                        except Exception:
                            logger.exception("Could not refresh Discord voice receive key")
                    return voice_rtp.OPUS_SILENCE

                if getattr(packet, "padding", False) and data:
                    padding = data[-1]
                    if 0 < padding <= len(data):
                        data = data[:-padding]
                        if not data:
                            return voice_rtp.OPUS_SILENCE

                connection = getattr(voice_client, "_connection", None)
                session = getattr(connection, "dave_session", None)
                if getattr(packet, "extended", False) and len(data) > 4:
                    ext_len = int.from_bytes(data[2:4], "big") * 4 + 4
                    if len(data) > ext_len:
                        data = data[ext_len:]
                if not data or data == voice_rtp.OPUS_SILENCE:
                    return voice_rtp.OPUS_SILENCE
                if (
                    session is None
                    or not getattr(session, "ready", False)
                    or not getattr(connection, "dave_protocol_version", 0)
                ):
                    return voice_rtp.OPUS_SILENCE

                try:
                    user_id = voice_client._get_id_from_ssrc(packet.ssrc)
                except Exception:
                    logger.exception("Could not map Discord voice SSRC to a user")
                    return voice_rtp.OPUS_SILENCE
                if user_id is None:
                    return voice_rtp.OPUS_SILENCE

                try:
                    decrypted = session.decrypt(
                        int(user_id), davey.MediaType.audio, bytes(data)
                    )
                    state["failures"] = 0
                    return decrypted or voice_rtp.OPUS_SILENCE
                except Exception as error:
                    if "Passthrough" in str(error) or "Unencrypted" in str(error):
                        return data
                    state["failures"] += 1
                    if state["failures"] in (1, 25) or state["failures"] % 1000 == 0:
                        logger.warning(
                            "DAVE voice frame decryption failed count=%s error_type=%s",
                            state["failures"], type(error).__name__
                        )
                    return voice_rtp.OPUS_SILENCE

            reader.decryptor.decrypt_rtp = decrypt_rtp

        reader_class.__init__ = patched_init
        reader_class._custom_voice_dave = True

    decoder_class = voice_opus.PacketDecoder
    if not getattr(decoder_class, "_custom_voice_decode_guard", False):
        original_decode = decoder_class._decode_packet
        silence = b"\x00" * Decoder.FRAME_SIZE

        def guarded_decode(decoder, packet):
            try:
                return original_decode(decoder, packet)
            except OpusError as error:
                logger.warning(
                    "Dropping undecodable voice frame ssrc=%s error=%s",
                    getattr(decoder, "ssrc", "unknown"), error
                )
                return packet, silence

        decoder_class._decode_packet = guarded_decode
        decoder_class._custom_voice_decode_guard = True

    logger.info("DAVE-aware Discord voice receive compatibility enabled")


class InitiatorAudioSink(voice_recv.AudioSink):
    def __init__(self, session):
        super().__init__()
        self.session = session

    def wants_opus(self):
        return False

    def write(self, user, data):
        if user is None or user.id != self.session.initiator_id or not data.pcm:
            return
        self.session.loop.call_soon_threadsafe(self.session.receive_audio, data.pcm)

    def cleanup(self):
        pass


class VoiceSession:
    def __init__(self, cog, guild, channel, initiator, text_channel, gemini_clients, status_message=None):
        self.cog = cog
        self.guild = guild
        self.channel = channel
        self.initiator_id = initiator.id
        self.initiator_mention = initiator.mention
        self.text_channel = text_channel
        self.status_message = status_message
        self.gemini_clients = gemini_clients
        self.gemini_tokens_used = None
        self.loop = asyncio.get_running_loop()
        self.voice_client = None
        self.music_cog = None
        self.active = False
        self.processing = False
        self.speaking = False
        self.audio_buffer = bytearray()
        self.last_audio_at = 0.0
        self.history = []
        self.watcher_task = None
        self.timer_task = None
        self.processing_task = None
        self.stop_lock = asyncio.Lock()

    def receive_audio(self, pcm):
        if not self.active or self.processing or self.speaking:
            return
        self.audio_buffer.extend(pcm)
        if len(self.audio_buffer) > MAX_AUDIO_BYTES:
            del self.audio_buffer[:-MAX_AUDIO_BYTES]
        self.last_audio_at = time.monotonic()

    async def _update_status(self, status):
        if not self.status_message:
            return
        content = (
            f"🎙️ {self.initiator_mention} 的語音 AI：{status}\n"
            "只處理發起者語音；辨識在主機本機執行，辨識文字送至 Gemini，"
            "語音由 Edge TTS 合成。錄音僅暫存於主機處理並在完成後刪除。"
        )
        try:
            await self.status_message.edit(
                content=content,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.HTTPException:
            logger.warning("Could not update custom voice progress message: guild_id=%s", self.guild.id)

    async def start(self):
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

        try:
            self.active = True
            self.voice_client.listen(InitiatorAudioSink(self))
            await self._update_status("已連線，等待你說話。")
            self.watcher_task = asyncio.create_task(self._watch_for_speech())
            self.timer_task = asyncio.create_task(self._session_timer())
            logger.info(
                "Custom voice session active: guild_id=%s channel_id=%s initiator_id=%s whisper_model=%s",
                self.guild.id, self.channel.id, self.initiator_id, WHISPER_MODEL_NAME
            )
        except Exception:
            await self.stop()
            raise

    async def _watch_for_speech(self):
        try:
            while self.active:
                await asyncio.sleep(0.2)
                if (
                    self.processing
                    or self.speaking
                    or not self.audio_buffer
                    or time.monotonic() - self.last_audio_at < SILENCE_SECONDS
                ):
                    continue
                if len(self.audio_buffer) < MIN_AUDIO_BYTES:
                    self.audio_buffer.clear()
                    continue
                pcm = bytes(self.audio_buffer)
                self.audio_buffer.clear()
                self.processing = True
                self.processing_task = asyncio.create_task(self._process_speech(pcm))
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Custom voice speech watcher failed: guild_id=%s", self.guild.id)
            await self.stop()

    async def _process_speech(self, pcm):
        try:
            await self._update_status("正在本機辨識語音…")
            transcript = await asyncio.wait_for(asyncio.to_thread(_transcribe_pcm, pcm), timeout=180)
            if not transcript:
                await self._update_status("沒有辨識到清楚語音，請再說一次。")
                return
            logger.info(
                "Local voice transcription received: guild_id=%s initiator_id=%s characters=%s",
                self.guild.id, self.initiator_id, len(transcript)
            )
            await self._update_status("辨識完成，正在請 Gemini 回覆…")
            reply = await self._generate_reply(transcript)
            if not reply:
                raise RuntimeError("Gemini 沒有回傳可用的文字回覆。")
            reply = reply[:MAX_REPLY_CHARACTERS]
            token_usage = (
                f"本場 Gemini 回傳用量約 {self.gemini_tokens_used} tokens"
                if self.gemini_tokens_used is not None
                else "Gemini 未提供本次 token 用量"
            )
            await self._update_status(
                f"AI 已回覆，正在合成語音…（{token_usage}；帳戶剩餘額度請至 Google AI Studio 查看）"
            )
            await self._speak(reply)
            await self._update_status("回答完成，等待你再說話。")
        except asyncio.CancelledError:
            raise
        except Exception as error:
            logger.exception("Custom voice turn failed: guild_id=%s", self.guild.id)
            await self._update_status(f"處理失敗：{type(error).__name__}。請看服務日誌後再試。")
            if self.text_channel and self.active:
                try:
                    await self.text_channel.send("語音處理這一輪失敗了，請稍後再說一次。")
                except discord.HTTPException:
                    logger.warning("Could not send custom voice error notice")
        finally:
            self.processing = False
            self.processing_task = None
            self.audio_buffer.clear()

    async def _generate_reply(self, transcript):
        recent_history = "\n".join(
            f"{item['role']}: {item['text']}" for item in self.history[-8:]
        )
        prompt = (
            "你是 Discord 語音助理，使用自然、簡潔的繁體中文口語回答，通常一至三句。"
            "你是 AI，不要假裝真人；避免 Markdown、表情符號及會被朗讀得很奇怪的符號。\n"
            f"對話紀錄：\n{recent_history or '（尚無）'}\n"
            f"使用者剛才說：{transcript}"
        )
        last_error = None
        for index, client in enumerate(self.gemini_clients, start=1):
            try:
                response = await asyncio.wait_for(
                    asyncio.to_thread(
                        client.models.generate_content,
                        model="gemini-2.5-flash",
                        contents=prompt,
                    ),
                    timeout=45,
                )
                if response and response.text and response.text.strip():
                    usage = getattr(response, "usage_metadata", None)
                    token_count = getattr(usage, "total_token_count", None) if usage else None
                    if isinstance(token_count, int) and token_count >= 0:
                        self.gemini_tokens_used = (self.gemini_tokens_used or 0) + token_count
                    reply = response.text.strip()
                    self.history.extend((
                        {"role": "user", "text": transcript[:1000]},
                        {"role": "assistant", "text": reply[:1000]},
                    ))
                    self.history = self.history[-12:]
                    return reply
                last_error = RuntimeError("Gemini 回應沒有文字內容。")
            except Exception as error:
                last_error = error
                logger.warning(
                    "Gemini voice request failed: client_index=%s error_type=%s",
                    index, type(error).__name__
                )
        raise RuntimeError("Gemini 語音回覆失敗，請檢查 API 額度或金鑰設定。") from last_error

    async def _speak(self, text):
        if not self.active or not self.voice_client or not self.voice_client.is_connected():
            return
        fd, audio_path = tempfile.mkstemp(suffix=".mp3")
        os.close(fd)
        try:
            communicate = edge_tts.Communicate(text, TTS_VOICE, rate="+5%")
            await asyncio.wait_for(communicate.save(audio_path), timeout=60)
            if not self.active or not self.voice_client.is_connected():
                return
            self.speaking = True
            self.audio_buffer.clear()
            finished = self.loop.create_future()

            def after_playing(error):
                if error:
                    logger.error("Custom voice playback failed: %s", error)
                self.loop.call_soon_threadsafe(self._finish_playback, finished)

            source = discord.FFmpegPCMAudio(audio_path)
            self.voice_client.play(source, after=after_playing)
            await finished
        finally:
            self.speaking = False
            try:
                os.unlink(audio_path)
            except FileNotFoundError:
                pass

    def _finish_playback(self, finished):
        if not finished.done():
            finished.set_result(None)

    async def _session_timer(self):
        try:
            await asyncio.sleep(SESSION_LIMIT_SECONDS)
            await self.stop("語音對話已達 10 分鐘上限，已自動結束。")
        except asyncio.CancelledError:
            raise

    async def stop(self, reason=None):
        async with self.stop_lock:
            if not self.active and not self.voice_client and not self.music_cog:
                return
            self.active = False
            self.cog.sessions.pop(self.guild.id, None)
            self.audio_buffer.clear()
            await self._update_status(reason or "語音對話已結束。")
            if reason:
                logger.info("Closing custom voice session: guild_id=%s reason=%s", self.guild.id, reason)
            current = asyncio.current_task()
            for task in (self.watcher_task, self.timer_task, self.processing_task):
                if task and task is not current and not task.done():
                    task.cancel()
            if self.voice_client:
                try:
                    if self.voice_client.is_listening():
                        self.voice_client.stop_listening()
                    if self.voice_client.is_playing():
                        self.voice_client.stop()
                    await self.voice_client.disconnect(force=True)
                except Exception:
                    logger.exception("Failed to disconnect custom voice client: guild_id=%s", self.guild.id)
                self.voice_client = None
            tasks = [
                task for task in (self.watcher_task, self.timer_task, self.processing_task)
                if task and task is not current
            ]
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            if self.music_cog:
                try:
                    await self.music_cog.resume_after_ai(self.guild.id)
                except Exception:
                    logger.exception("Failed to restore music after AI voice: guild_id=%s", self.guild.id)
                self.music_cog = None


class VoiceConsentView(discord.ui.View):
    def __init__(self, cog, guild, channel, initiator, text_channel):
        super().__init__(timeout=120)
        self.cog = cog
        self.guild = guild
        self.channel = channel
        self.initiator = initiator
        self.text_channel = text_channel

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
            if not self.text_channel or not hasattr(self.text_channel, "send"):
                raise RuntimeError("無法在目前文字頻道顯示語音處理提示，請換一個頻道再試。")
            notice = await self.text_channel.send(
                f"🎙️ {self.initiator.mention} 正在啟動自製語音 AI。"
                "只處理發起者語音；語音辨識在機器人主機本機執行，辨識文字會送至 Gemini 生成回答，"
                "回覆語音使用 Edge TTS。錄音只暫存於主機供辨識並在處理後刪除；Bot 不會長期保存錄音或逐字稿。"
                "API 費用與資料處理依服務商方案及政策而定。",
                allowed_mentions=discord.AllowedMentions(users=[self.initiator]),
            )
            await self.cog.start_session(
                self.guild, self.channel, self.initiator, self.text_channel, notice
            )
        except Exception as error:
            logger.exception(
                "Custom voice startup failed: guild_id=%s channel_id=%s initiator_id=%s",
                self.guild.id, self.channel.id, self.initiator.id
            )
            if notice:
                try:
                    await notice.edit(content="❌ 語音 AI 未能啟動，沒有開始語音對話。", allowed_mentions=discord.AllowedMentions.none())
                except discord.HTTPException:
                    logger.warning("Could not update failed custom voice disclosure message")
            await interaction.edit_original_response(content=f"❌ 無法開始語音對話：{error}", view=None)
            return
        await interaction.edit_original_response(
            content="✅ 語音對話已開始。語音在主機本機辨識，AI 文字回覆會使用 Gemini API；10 分鐘後自動結束。",
            view=None,
        )


class CustomVoice(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.sessions = {}

    def _gemini_clients(self):
        ai_cog = self.bot.get_cog("AIChat")
        clients = getattr(ai_cog, "server_clients", None)
        return clients or []

    async def start_session(self, guild, channel, initiator, text_channel, status_message=None):
        if guild.id in self.sessions:
            raise RuntimeError("此伺服器已有一場語音 AI 對話。")
        clients = self._gemini_clients()
        if not clients:
            raise RuntimeError("伺服器尚未設定 Gemini API（VOICE_GEMINI_KEYS）。")
        music_cog = self.bot.get_cog("Music")
        music_suspended = await music_cog.suspend_for_ai(guild.id) if music_cog else False
        session = VoiceSession(
            self, guild, channel, initiator, text_channel, clients, status_message
        )
        session.music_cog = music_cog if music_suspended else None
        self.sessions[guild.id] = session
        try:
            await session.start()
        except Exception:
            await session.stop()
            self.sessions.pop(guild.id, None)
            raise
        return session

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        session = self.sessions.get(member.guild.id)
        if not session:
            return
        if member.id == session.initiator_id and after.channel != session.channel:
            await session.stop("發起者離開語音頻道。")
        elif self.bot.user and member.id == self.bot.user.id and after.channel != session.channel:
            await session.stop("機器人離開語音頻道。")

    @app_commands.command(name="voice", description="開始或結束自製語音 AI 對話")
    @app_commands.choices(action=[
        app_commands.Choice(name="開始語音 AI", value="start"),
        app_commands.Choice(name="結束語音 AI", value="stop"),
    ])
    async def voice(self, interaction: discord.Interaction, action: app_commands.Choice[str]):
        if not interaction.guild:
            await interaction.response.send_message("❌ 請在伺服器中使用此指令。", ephemeral=True)
            return

        if action.value == "stop":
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
            return

        if not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("❌ 請在伺服器中使用此指令。", ephemeral=True)
            return
        if not interaction.user.voice or not interaction.user.voice.channel:
            await interaction.response.send_message("❌ 請先加入語音頻道。", ephemeral=True)
            return
        if interaction.guild.id in self.sessions:
            await interaction.response.send_message("❌ 此伺服器已有一場語音 AI 對話。", ephemeral=True)
            return
        if not self._gemini_clients():
            await interaction.response.send_message("❌ Gemini AI 尚未初始化，請管理員檢查 VOICE_GEMINI_KEYS。", ephemeral=True)
            return

        await interaction.response.send_message(
            "開始後，機器人只會處理你的語音。語音辨識在機器人主機本機執行；"
            "辨識文字會送至 Gemini API 生成回答，Edge TTS 會將回答轉成語音。"
            "錄音只暫存於主機供辨識並在處理後刪除；Bot 不會長期保存錄音或逐字稿。"
            "API 費用與資料處理依服務商方案及政策而定。"
            "對話最多 10 分鐘；可再次使用 /voice 並選擇「結束語音 AI」。按下按鈕代表你同意開始。",
            view=VoiceConsentView(
                self, interaction.guild, interaction.user.voice.channel,
                interaction.user, interaction.channel
            ),
            ephemeral=True,
        )

    async def cog_unload(self):
        await asyncio.gather(*(session.stop("機器人重新載入。") for session in list(self.sessions.values())))


async def setup(bot):
    _install_dave_voice_recv()
    await bot.add_cog(CustomVoice(bot))
