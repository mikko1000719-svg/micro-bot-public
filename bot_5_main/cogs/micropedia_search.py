import json, urllib.request, urllib.parse, asyncio
import discord
from discord import app_commands
from discord.ext import commands

WIKI_BASE = "https://" + "micropedia.site"

def query_micropedia(kw: str):
    q = urllib.parse.urlencode({"action": "query", "list": "search", "srsearch": kw, "srlimit": 5, "format": "json"})
    url = f"{WIKI_BASE}/api.php?{q}"
    req = urllib.request.Request(url, headers={"User-Agent": "WeiguoBot/5.0"})
    data = json.loads(urllib.request.urlopen(req, timeout=8).read())
    hits = data.get("query", {}).get("search", [])
    if not hits:
        return None
    top_title = hits[0]["title"]
    q2 = urllib.parse.urlencode({"action": "query", "prop": "extracts", "exintro": 1, "explaintext": 1, "titles": top_title, "format": "json"})
    d2 = json.loads(urllib.request.urlopen(urllib.request.Request(f"{WIKI_BASE}/api.php?{q2}", headers={"User-Agent": "WeiguoBot/5.0"}), timeout=8).read())
    pages = d2.get("query", {}).get("pages", {})
    extract = next(iter(pages.values())).get("extract", "") if pages else ""
    return {"title": top_title, "extract": extract[:900], "url": f"{WIKI_BASE}/wiki/{urllib.parse.quote(top_title.replace(' ', '_'))}", "others": [h["title"] for h in hits[1:]]}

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
        emb = discord.Embed(title=f"�� 微國家百科｜{res['title']}", url=res["url"], description=res["extract"] or "（此條目尚無文字簡介，請點擊標題前往百科閱讀全文）", color=discord.Color.blue())
        if res["others"]:
            emb.add_field(name="�� 相關條目", value="、".join(res["others"]), inline=False)
        emb.set_footer(text="資料來源：微國家百科 Micropedia (micropedia.site)")
        await interaction.followup.send(embed=emb)

async def setup(bot):
    await bot.add_cog(MicropediaSearch(bot))
