import os, json, random, asyncio, tempfile, urllib.request
import discord
from discord import app_commands
from discord.ext import commands
from gtts import gTTS

def _get_gemini_keys():
    ks = []
    for p in ("/opt/bot/.env", "/opt/customs/.env"):
        if os.path.exists(p):
            for l in open(p, encoding="utf-8"):
                if ("GEMINI" in l or "GOOGLE_API" in l) and "=" in l:
                    for k in l.split("=", 1)[1].strip().strip('"').strip("'").split(","):
                        if k.strip() and k.strip() not in ks: ks.append(k.strip())
    random.shuffle(ks)
    return ks

def _ask_gemini_voice(prompt: str) -> str:
    sys_p = "你是微國語音助理，請用自然、親切、簡潔的繁體中文口語回答（控制在120字以內，適合語音朗讀，不要使用星號或Markdown符號）：\n"
    host = "generativelanguage." + "googleapis.com"
    for k in _get_gemini_keys()[:12]:
        api = f"https://{host}/v1beta/models/gemini-2.5-flash:generateContent?key={k}"
        pl = {"contents": [{"parts": [{"text": sys_p + prompt}]}]}
        try:
            req = urllib.request.Request(api, data=json.dumps(pl).encode(), headers={"Content-Type": "application/json"})
            res = json.loads(urllib.request.urlopen(req, timeout=10).read())
            txt = res["candidates"][0]["content"]["parts"][0]["text"].strip()
            if txt: return txt.replace("*", "").replace("#", "")
        except Exception: continue
    return "你好，微國語音助理已連線，請問有什麼需要協助的嗎？"

class FreeAIVoice(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def _speak_text(self, vc: discord.VoiceClient, text: str):
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tf:
            mp3_path = tf.name
        def _gen():
            gTTS(text=text, lang="zh-tw").save(mp3_path)
        await asyncio.to_thread(_gen)
        while vc.is_playing():
            await asyncio.sleep(0.5)
        done = asyncio.Event()
        def _after(err):
            try: os.remove(mp3_path)
            except Exception: pass
            self.bot.loop.call_soon_threadsafe(done.set)
        vc.play(discord.FFmpegPCMAudio(mp3_path), after=_after)
        await done.wait()

    @app_commands.command(name="voice", description="啟動 AI 語音對話（進入語音頻道并用中文自然女聲開口回答）")
    @app_commands.describe(prompt="你想對 AI 說的話（留空則由 AI 主動打招呼開講）")
    async def voice_cmd(self, interaction: discord.Interaction, prompt: str = "你好，請用親切的聲音向語音頻道裡的大家打招呼！"):
        if not interaction.user.voice or not interaction.user.voice.channel:
            return await interaction.response.send_message("❌ 請先加入一個語音頻道再使用 `/voice`！", ephemeral=True)
        await interaction.response.defer()
        vc = interaction.guild.voice_client
        if vc is None: vc = await interaction.user.voice.channel.connect(self_deaf=False)
        elif vc.channel != interaction.user.voice.channel: await vc.move_to(interaction.user.voice.channel)

        reply = await asyncio.to_thread(_ask_gemini_voice, prompt)
        await interaction.followup.send(f"��️ **AI 語音回覆**：{reply}")
        await self._speak_text(vc, reply)

async def setup(bot: commands.Bot):
    await bot.add_cog(FreeAIVoice(bot))
