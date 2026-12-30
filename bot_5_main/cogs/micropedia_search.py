import json, urllib.request, urllib.parse, asyncio
import discord
from discord import app_commands
from discord.ext import commands

WIKI_BASE = "https://" + "www." + "micropedia.site"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36"}

def fetch_json(url):
    req = urllib.request.Request(url, headers=HEADERS)
    return json.loads(urllib.request.urlopen(req, timeout=8).read())

def query_micropedia(kw: str):
    titles = []
    # 1. 先用 opensearch 精準匹配標題與別名
    q_open = urllib.parse.urlencode({"action": "opensearch", "search": kw, "limit": 5, "format": "json"})
    try:
        op = fetch_json(f"{WIKI_BASE}/api.php?{q_open}")
        if isinstance(op, list) and len(op) > 1:
            titles.extend(op[1])
    except Exception:
        pass
    # 2. 再用 list=search 補充全文檢索結果
    q_sr = urllib.parse.urlencode({"action": "query", "list": "search", "srsearch": kw, "srlimit": 5, "format": "json"})
    try:
        sr = fetch_json(f"{WIKI_BASE}/api.php?{q_sr}")
        for h in sr.get("query", {}).get("search", []):
            if h["title"] not in titles:
                titles.append(h["title"])
    except Exception:
        pass
    if not titles:
        return None
    top_title = titles[0]
    q2 = urllib.parse.urlencode({"action": "query", "prop": "extracts", "exintro": 1, "explaintext": 1, "titles": top_title, "format": "json"})
    extract = ""
    try:
        d2 = fetch_json(f"{WIKI_BASE}/api.php?{q2}")
        pages = d2.get("query", {}).get("pages", {})
        extract = next(iter(pages.values())).get("extract", "") if pages else ""
    except Exception:
        pass
    return {"title": top_title, "extract": extract[:900], "url": f"{WIKI_BASE}/wiki/{urllib.parse.quote(top_title.replace(' ', '_'))}", "others": titles[1:5]}

class MicropediaSearch(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="百科查詢", description="搜尋微國家百科（Micropedia）中的國家檔案、歷史事件、條約與君主資料")
    @app_commands.describe(關鍵字="要查詢的微國家名稱、歷史事件或人物")
    async def wiki_search(self, interaction: discord.Interaction, 關鍵字: str):
        await interaction.response.defer()
        try:
            res = await asyncio.to_thread(query_micropedia, 關鍵字.strip())
        except Exception as e:
            return await interaction.followup.send(f"⚠️ 連線微國家百科失敗：{e}")
        if not res:
            return await interaction.followup.send(f"�� 在微國家百科中找不到與「**{關鍵字}**」相符的條目。")
        emb = discord.Embed(title=f"�� 微國家百科｜{res['title']}", url=res["url"], description=res["extract"] or "（點擊上方標題前往微國家百科閱讀完整條目內容）", color=discord.Color.blue())
        if res["others"]:
            emb.add_field(name="�� 相關條目", value="、".join(res["others"]), inline=False)
        emb.set_footer(text="資料來源：微國家百科 Micropedia (www.micropedia.site)")
        await interaction.followup.send(embed=emb)

async def setup(bot):
    await bot.add_cog(MicropediaSearch(bot))
