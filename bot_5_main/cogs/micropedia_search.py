import re, html, urllib.request, urllib.parse, asyncio
import discord
from discord import app_commands
from discord.ext import commands

WIKI_BASE = "https://" + "www." + "micropedia.site"

def search_via_ddg(kw: str):
    q = urllib.parse.urlencode({"q": f"site:micropedia.site {kw}"})
    url = "https://" + "https://duckduckgo.com" + f"/html/?{q}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    raw = urllib.request.urlopen(req, timeout=8).read().decode("utf-8", errors="ignore")
    titles = re.findall(r'<a class="result__a" href="([^"]+)">(.*?)</a>', raw, re.S)
    snips = re.findall(r'<a class="result__snippet"[^>]*>(.*?)</a>', raw, re.S)
    items = []
    for i, (href, t_html) in enumerate(titles[:5]):
        title = html.unescape(re.sub(r"<[^>]+>", "", t_html)).replace(" - 微國家百科", "").strip()
        snip = html.unescape(re.sub(r"<[^>]+>", "", snips[i])).strip() if i < len(snips) else ""
        items.append({"title": title, "snippet": snip, "url": f"{WIKI_BASE}/wiki/{urllib.parse.quote(title.replace(' ', '_'))}"})
    return items

class MicropediaSearch(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="百科查詢", description="搜尋微國家百科（Micropedia）中的國家檔案、歷史事件、條約與君主資料")
    @app_commands.describe(關鍵字="要查詢的微國家名稱、歷史事件或人物")
    async def wiki_search(self, interaction: discord.Interaction, 關鍵字: str):
        await interaction.response.defer()
        kw = 關鍵字.strip()
        direct_search = f"{WIKI_BASE}/index.php?title=Special:%E6%90%9C%E7%B4%A2&search={urllib.parse.quote(kw)}"
        try:
            items = await asyncio.to_thread(search_via_ddg, kw)
        except Exception:
            items = []
        if not items:
            emb = discord.Embed(title=f"�� 微國家百科檢索｜{kw}", url=direct_search, description=f"點擊上方標題即可直接前往微國家百科查看「**{kw}**」的完整條目與搜尋結果！", color=discord.Color.blue())
            return await interaction.followup.send(embed=emb)
        top = items[0]
        emb = discord.Embed(title=f"�� 微國家百科｜{top['title']}", url=top["url"], description=top["snippet"] or "點擊上方標題閱讀完整條目", color=discord.Color.blue())
        if len(items) > 1:
            emb.add_field(name="�� 相關條目", value="、".join(x["title"] for x in items[1:5]), inline=False)
        emb.add_field(name="�� 官方完整搜尋", value=f"[點此在微國家百科查看全部「{kw}」結果]({direct_search})", inline=False)
        await interaction.followup.send(embed=emb)

async def setup(bot):
    await bot.add_cog(MicropediaSearch(bot))
