import os, re, json, sqlite3, datetime, urllib.request, base64
import discord
from discord.ext import commands

DB = "/opt/shield_api/shield_dynamic.db"
MEDIA_DIR = "/opt/bot/docs/media"
NEWS_HUB_ID = 1587752047652905035

def get_gemini_key():
    for p in ("/opt/bot/.env", "/opt/customs/.env"):
        if os.path.exists(p):
            for l in open(p, encoding="utf-8"):
                if ("GEMINI" in l or "GOOGLE_API" in l) and "=" in l:
                    val = l.split("=", 1)[1].strip().strip('"').strip("'")
                    if val: return val.split(",")[0].strip()
    return ""

def ai_strict_classify_and_format(nation, raw_text):
    s = raw_text.strip()
    if len(s) < 8 or any(w in s for w in ("哈哈", "笑死", "測試", "test", "666", "？？？", "！！！")):
        return None
    key = get_gemini_key()
    if not key:
        return {"cat": "國家政令", "title": s.splitlines()[0][:36], "summary": s[:90], "body": s}
    prompt = f"""你是微國中央公報總編。以下是一則來自「{nation}」的原始公告，可能語句混亂或缺乏排版：
---
{s[:1500]}
---
請執行嚴格審查與結構化整理，並只回傳純 JSON（不要 markdown 標記）：
1. 若內容為無意義灌水、純開玩笑、吵架謾罵或完全看不出任何資訊，請回傳 {{"reject": true}}。
2. 否則請回傳：
{{
  "reject": false,
  "cat": "請從以下五類嚴格擇一：國家政令、外交建交、軍事安全、選舉人事、體育賽事、娛樂與社群",
  "title": "提煉一句精準清晰的公報標題（25字以內）",
  "summary": "用白話文總結核心重點（60字以內，讓人一眼看懂）",
  "body": "將原意整理為條理分明的正式公報格式（含【核心摘要】與【詳細內容】分段，修正錯別字與混亂語序，文末附上【原始公告存檔】）"
}}"""
    api = "https://" + "generativelanguage." + "googleapis.com" + f"/v1beta/models/gemini-2.0-flash:generateContent?key={key}"
    try:
        req = urllib.request.Request(api, data=json.dumps({"contents":[{"parts":[{"text":prompt}]}]}).encode(), headers={"Content-Type":"application/json"})
        res = json.loads(urllib.request.urlopen(req, timeout=12).read())
        txt = res["candidates"][0]["content"]["parts"][0]["text"].strip()
        txt = re.sub(r"^```json\s*|\s*```$", "", txt).strip()
        data = json.loads(txt)
        if data.get("reject"):
            return None
        return data
    except Exception:
        return {"cat": "國家政令", "title": s.splitlines()[0][:36], "summary": s[:90], "body": s}

class WeiguoNewsSync(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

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

        parts = [re.sub(r"<@&\d+>", "", message.content or "").strip()]
        for e in message.embeds:
            if e.title: parts.append(e.title)
            if e.description: parts.append(e.description)
        clean_text = "\n".join(x for x in parts if x).strip()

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

        parsed = ai_strict_classify_and_format(nation, clean_text or "附圖媒體公告")
        if parsed is None:
            if allow_joke == 0:
                try: await message.add_reaction("��")
                except Exception: pass
                return
            parsed = {"cat": "趣聞雜談", "title": (clean_text[:30] or "非正式公告"), "summary": clean_text[:80], "body": clean_text}

        cat = parsed.get("cat", "國家政令")
        if "娛樂" in cat and allow_ent == 0:
            return

        now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8)))
        day_str = now.strftime("%Y-%m-%d")
        c = sqlite3.connect(DB)
        cnt = c.execute("SELECT COUNT(*) FROM news WHERE ts=?", (day_str,)).fetchone()[0] + 1
        doc_no = f"聯訊字第 {now.strftime('%Y%m%d')}-{cnt:02d} 號"

        cover = next((m for m in saved_media if not m.endswith((".mp4", ".mov", ".webm"))), "")
        if not cover:
            ns = "http://" + "www." + "w3.org" + "/2000/svg"
            svg = f'<svg xmlns="{ns}" width="800" height="340"><rect width="800" height="340" fill="#0f172a"/><rect x="24" y="24" width="752" height="292" rx="12" fill="none" stroke="#fbbf24" stroke-width="2"/><text x="400" y="115" font-size="20" fill="#fbbf24" text-anchor="middle" font-family="sans-serif" font-weight="bold">{doc_no}</text><text x="400" y="175" font-size="26" fill="#ffffff" text-anchor="middle" font-family="sans-serif" font-weight="bold">{nation[:22]}</text><text x="400" y="225" font-size="18" fill="#94a3b8" text-anchor="middle" font-family="sans-serif">{cat} ｜ {day_str}</text></svg>'
            cover = "data:image/svg+xml;base64," + base64.b64encode(svg.encode("utf-8")).decode("ascii")

        c.execute("INSERT INTO news(title,tag,summary,img,ts,doc_no,dept,author,body,media_json) VALUES(?,?,?,?,?,?,?,?,?,?)",
                  (f"【{nation}】{parsed.get('title','')}", cat, parsed.get("summary",""), cover, day_str, doc_no, nation, editor, parsed.get("body",""), json.dumps(saved_media)))
        c.commit(); c.close()
        try: await message.add_reaction("��")
        except Exception: pass

async def setup(bot):
    await bot.add_cog(WeiguoNewsSync(bot))
