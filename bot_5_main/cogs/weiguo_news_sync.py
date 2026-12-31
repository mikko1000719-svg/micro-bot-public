import os, re, json, sqlite3, datetime, urllib.request, base64
import discord
from discord.ext import commands

DB = "/opt/shield_api/shield_dynamic.db"
MEDIA_DIR = "/opt/bot/docs/media"
NEWS_HUB_ID = 1587752047652905035

def get_all_gemini_keys():
    keys = []
    for env_p in ("/opt/bot/.env", "/opt/customs/.env"):
        if os.path.exists(env_p):
            for l in open(env_p, encoding="utf-8"):
                if ("GEMINI" in l or "GOOGLE_API" in l) and "=" in l:
                    val = l.split("=", 1)[1].strip().strip('"').strip("'")
                    for k in val.split(","):
                        if k.strip() and k.strip() not in keys:
                            keys.append(k.strip())
    return keys

def ai_strict_classify_and_format(nation, raw_text):
    s = raw_text.strip() or "媒體公告"
    keys = get_all_gemini_keys()
    prompt = f"""你是「微國中央公報院・國文大師」。請通讀以下來自「{nation}」的投稿原文，依上下文主旨分類並做「微幅潤飾」：
---
{s[:1500]}
---
規則：
1. 絕不退稿、不過濾任何內容。
2. 【嚴格審查順序：先審內文整體比重，再看標題】：
   - 必須先通讀「完整內文」的整體篇幅與核心性質，不可因為文章中段順帶提及一兩句運動、賽馬或球賽，就把整篇年度國家回顧或政經報告誤判為「運動」！
   - 只有當全文超過一半篇幅都在報導賽事、球員或運動競技時，才歸類為「運動」。
   - 綜合性國家年度大事紀、政經回顧或政府施政，一律優先歸類為「國家政令」。
   - 從以下六類嚴格擇一：國家政令、外交建交、軍事安全、選舉人事、運動、娛樂與社群。
3. 潤飾幅度「只要一點點就好」：僅幫原文補上基本標點、微調不通順的字句並分段，盡量保留投稿人原本的用詞與語氣，不要過度改寫。
請只回傳純 JSON（不要 markdown）：
{{"cat": "六類之一", "title": "簡潔標題(20字內)", "summary": "簡短導讀(50字內)", "body": "微幅修順後的內文"}}"""
    for key in keys[:5]:
        for model in ("gemini-2.5-flash", "gemini-2.0-flash"):
            api = "https://" + "generativelanguage." + "googleapis.com" + f"/v1beta/models/{model}:generateContent?key={key}"
            try:
                req = urllib.request.Request(api, data=json.dumps({"contents":[{"parts":[{"text":prompt}]}]}).encode(), headers={"Content-Type":"application/json"})
                res = json.loads(urllib.request.urlopen(req, timeout=12).read())
                txt = re.sub(r"^```json\s*|\s*```$", "", res["candidates"][0]["content"]["parts"][0]["text"].strip()).strip()
                data = json.loads(txt)
                if data.get("cat") not in ("國家政令", "外交建交", "軍事安全", "選舉人事", "運動", "娛樂與社群"):
                    data["cat"] = "國家政令"
                return data
            except Exception:
                continue
    return {"cat": "國家政令", "title": s.splitlines()[0][:30], "summary": s[:80], "body": s}

class WeiguoNewsSync(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if not message.guild or message.guild.id != NEWS_HUB_ID or message.author.id == self.bot.user.id or message.type != discord.MessageType.default:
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
                try: await message.add_reaction("")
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
        try: await message.add_reaction("")
        except Exception: pass

async def setup(bot):
    await bot.add_cog(WeiguoNewsSync(bot))
