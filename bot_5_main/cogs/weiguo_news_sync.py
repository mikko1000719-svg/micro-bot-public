import os, re, json, sqlite3, datetime, urllib.request, asyncio
import discord
from discord.ext import commands

DB = "/opt/shield_api/shield_dynamic.db"
MEDIA_DIR = "/opt/bot/docs/media"
NEWS_HUB_ID = 1587752047652905035

def get_gemini_key():
    for p in ("/opt/bot/.env", "/opt/customs/.env"):
        if os.path.exists(p):
            for l in open(p, encoding="utf-8"):
                if "GEMINI" in l and "=" in l:
                    val = l.split("=", 1)[1].strip().strip('"').strip("'")
                    if val: return val.split(",")[0].strip()
    return ""

def classify_news(nation, text):
    s = text.strip()
    if len(s) < 12 or any(w in s for w in ("哈哈", "笑死", "測試", "test", "666", "？？？", "！！！")):
        return "玩笑雜談", "趣聞雜談"
    key = get_gemini_key()
    if not key or len(text.strip()) < 3:
        return "玩笑雜談", "�� 趣聞雜談"
    prompt = f"你是微國新聞總編。來自「{nation}」的公告：\n{text[:700]}\n請判斷屬於以下哪一類（只回覆其中一個詞）：國家公報、娛樂新聞、玩笑雜談"
    api = "https://" + "generativelanguage." + "googleapis.com" + f"/v1beta/models/gemini-2.0-flash:generateContent?key={key}"
    try:
        req = urllib.request.Request(api, data=json.dumps({"contents":[{"parts":[{"text":prompt}]}]}).encode(), headers={"Content-Type":"application/json"})
        ans = json.loads(urllib.request.urlopen(req, timeout=8).read())["candidates"][0]["content"]["parts"][0]["text"].strip()
        if "玩笑" in ans: return "玩笑雜談", "�� 趣聞雜談"
        if "娛樂" in ans: return "娛樂新聞", "�� 娛樂與社群"
    except Exception:
        pass
    return "國家公報", "��️ 國家公報"

class WeiguoNewsSync(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._building = False
        c = sqlite3.connect(DB)
        c.execute("CREATE TABLE IF NOT EXISTS news_hub_cfg (guild_id TEXT PRIMARY KEY, allow_joke INTEGER DEFAULT 0, allow_ent INTEGER DEFAULT 1)")
        c.execute("INSERT OR IGNORE INTO news_hub_cfg(guild_id, allow_joke, allow_ent) VALUES(?, 0, 1)", (str(NEWS_HUB_ID),))
        c.commit(); c.close()

    @commands.Cog.listener()
    async def on_ready(self):
        if self._building: return
        g = self.bot.get_guild(NEWS_HUB_ID)
        if not g: return
        self._building = True
        asyncio.create_task(self.ensure_500_channels(g))

    async def ensure_500_channels(self, guild: discord.Guild):
        existing = {ch.name for ch in guild.text_channels}
        if len(existing) >= 490:
            return
        for batch in range(10):
            start_n = batch * 50 + 1
            end_n = (batch + 1) * 50
            cat_name = f"�� 聯播新聞區 {start_n:03d}-{end_n:03d}"
            cat = discord.utils.get(guild.categories, name=cat_name)
            if not cat:
                try:
                    cat = await guild.create_category(cat_name)
                    await asyncio.sleep(1.2)
                except Exception:
                    break
            for num in range(start_n, end_n + 1):
                cname = str(num)
                if cname in existing:
                    continue
                if len(guild.channels) >= 498:
                    return
                try:
                    await guild.create_text_channel(cname, category=cat)
                    existing.add(cname)
                    await asyncio.sleep(1.1)
                except Exception:
                    await asyncio.sleep(5)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if not message.guild or message.guild.id != NEWS_HUB_ID or message.author.id == self.bot.user.id:
            return
        c = sqlite3.connect(DB)
        row = c.execute("SELECT allow_joke, allow_ent FROM news_hub_cfg WHERE guild_id=?", (str(NEWS_HUB_ID),)).fetchone()
        c.close()
        allow_joke = int(row[0]) if row else 0
        allow_ent = int(row[1]) if row else 1

        raw_name = message.author.display_name
        if "#" in raw_name:
            nation = raw_name.split("#", 1)[0].strip()
            editor = f"{nation} 官方新聞處"
        else:
            nation = "微國聯播總署"
            editor = f"{raw_name} ({message.author.id})"

        clean_text = re.sub(r"<@&\d+>", "", message.content or "").strip()
        m_ed = re.search(r"(?:編輯|編者|發布人|撰稿)[：:]\s*([^\n]+)", clean_text)
        if m_ed: editor = m_ed.group(1).strip()

        saved_media = []
        os.makedirs(MEDIA_DIR, exist_ok=True)
        for idx, att in enumerate(message.attachments):
            ext = os.path.splitext(att.filename)[1].lower() or ".png"
            if ext in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp4", ".mov", ".webm"):
                fname = f"news_{message.id}_{idx}{ext}"
                try:
                    await att.save(os.path.join(MEDIA_DIR, fname))
                    saved_media.append(f"/media/{fname}")
                except Exception:
                    pass

        if not clean_text and not saved_media:
            return

        kind, tag = classify_news(nation, clean_text or "媒體公告")
        if kind == "玩笑雜談" and allow_joke == 0:
            await message.add_reaction("��")
            return
        if kind == "娛樂新聞" and allow_ent == 0:
            return

        now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8)))
        day_str = now.strftime("%Y-%m-%d")
        c = sqlite3.connect(DB)
        cnt = c.execute("SELECT COUNT(*) FROM news WHERE ts=?", (day_str,)).fetchone()[0] + 1
        doc_no = f"聯訊字第 {now.strftime('%Y%m%d')}-{cnt:02d} 號"
        first_line = (clean_text.splitlines()[0] if clean_text else f"{nation} 最新媒體公報")[:42]
        cover = next((m for m in saved_media if not m.endswith((".mp4", ".mov", ".webm"))), "")
        if not cover:
            import base64
            ns = "http://" + "www." + "w3.org" + "/2000/svg"
            svg = f'<svg xmlns="{ns}" width="800" height="340"><rect width="800" height="340" fill="#0f172a"/><rect x="24" y="24" width="752" height="292" rx="12" fill="none" stroke="#fbbf24" stroke-width="2"/><text x="400" y="120" font-size="20" fill="#fbbf24" text-anchor="middle" font-family="sans-serif" font-weight="bold">{doc_no}</text><text x="400" y="178" font-size="26" fill="#ffffff" text-anchor="middle" font-family="sans-serif" font-weight="bold">{nation[:22]}</text><text x="400" y="225" font-size="18" fill="#94a3b8" text-anchor="middle" font-family="sans-serif">{tag} ｜ {day_str}</text></svg>'
            cover = "data:image/svg+xml;base64," + base64.b64encode(svg.encode("utf-8")).decode("ascii")
        c.execute("INSERT INTO news(title,tag,summary,img,ts,doc_no,dept,author,body,media_json) VALUES(?,?,?,?,?,?,?,?,?,?)",
                  (f"【{nation}】{first_line}", tag, (clean_text[:110] or "點擊查看完整圖影公報"), cover, day_str, doc_no, nation, editor, clean_text or "請參閱下方完整附件圖表與影片。", json.dumps(saved_media)))
        c.commit(); c.close()
        await message.add_reaction("��")

async def setup(bot):
    await bot.add_cog(WeiguoNewsSync(bot))
