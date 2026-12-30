import json, re, html, urllib.request, urllib.parse, asyncio
import discord
from discord import app_commands
from discord.ext import commands

WIKI_BASE = "https://" + "www." + "micropedia.site"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/122.0.0.0 Safari/537.36"}

def search_micropedia_items(kw: str):
    items = []
    # 方法 1：直接向官方 Special:搜索 頁面抓取真實 HTML 搜尋結果（與網頁完全一致）
    try:
        q_html = urllib.parse.urlencode({"title": "Special:搜索", "search": kw, "fulltext": "1"})
        req = urllib.request.Request(f"{WIKI_BASE}/index.php?{q_html}", headers=HEADERS)
        raw = urllib.request.urlopen(req, timeout=8).read().decode("utf-8", errors="ignore")
        blocks = re.findall(r'<div class="mw-search-result-heading"><a href="([^"]+)"[^>]*title="([^"]+)"[^>]*>.*?</div>\s*<div class="searchresult">(.*?)</div>', raw, re.S)
        for href, title, snip in blocks[:6]:
            clean_snip = html.unescape(re.sub(r"<[^>]+>", "", snip)).strip()
            full_url = href if href.startswith("http") else (WIKI_BASE + href)
            items.append({"title": html.unescape(title), "snippet": clean_snip, "url": full_url})
    except Exception:
        pass
    # 方法 2：備援 REST API
    if not items:
        try:
            q_rest = urllib.parse.urlencode({"q": kw, "limit": 6})
            req = urllib.request.Request(f"{WIKI_BASE}/rest.php/v1/search/page?{q_rest}", headers=HEADERS)
            data = json.loads(urllib.request.urlopen(req, timeout=8).read())
            for p in data.get("pages", []):
                t_name = p.get("title", "")
                clean_snip = html.unescape(re.sub(r"<[^>]+>", "", p.get("excerpt", ""))).strip()
                items.append({"title": t_name, "snippet": clean_snip, "url": f"{WIKI_BASE}/wiki/{urllib.parse.quote(t_name.replace(' ', '_'))}"})
        except Exception:
            pass
    return items

class MicropediaSearch(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="百科查詢", description="搜尋微國家百科（Micropedia）中的國家檔案、歷史事件、條約與君主資料")
    @app_commands.describe(關鍵字="要查詢的微國家名稱、歷史事件或人物")
    async def wiki_search(self, interaction: discord.Interaction, 關鍵字: str):
        await interaction.response.defer()
        try:
            items = await asyncio.to_thread(search_micropedia_items, 關鍵字.strip())
        except Exception as e:
            return await interaction.followup.send(f"⚠️ 連線微國家百科失敗：{e}")
        if not items:
            return await interaction.followup.send(f"�� 在微國家百科中找不到與「**{關鍵字}**」相符的條目。")
        top = items[0]
        emb = discord.Embed(title=f"�� 微國家百科｜{top['title']}", url=top["url"], description=top["snippet"][:900] or "（點擊上方標題前往微國家百科閱讀完整條目內容）", color=discord.Color.blue())
        if len(items) > 1:
            emb.add_field(name="�� 相關條目", value="、".join(x["title"] for x in items[1:5]), inline=False)
        emb.set_footer(text="資料來源：微國家百科 Micropedia (www.micropedia.site)")
        await interaction.followup.send(embed=emb)

async def setup(bot):
    await bot.add_cog(MicropediaSearch(bot))
