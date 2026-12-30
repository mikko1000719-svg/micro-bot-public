import sqlite3, datetime, json
import discord
from discord.ext import commands

DB = "/opt/shield_api/shield_dynamic.db"

class WeiguoAnalytics(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        c = sqlite3.connect(DB)
        c.execute("CREATE TABLE IF NOT EXISTS daily_stats (guild_id TEXT, day TEXT, msgs INTEGER DEFAULT 0, joins INTEGER DEFAULT 0, leaves INTEGER DEFAULT 0, PRIMARY KEY(guild_id, day))")
        c.execute("CREATE TABLE IF NOT EXISTS welcome_cfg (guild_id TEXT PRIMARY KEY, data TEXT)")
        c.commit(); c.close()

    def log_evt(self, gid, tag, text):
        c = sqlite3.connect(DB)
        c.execute("CREATE TABLE IF NOT EXISTS chat_logs (id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id TEXT, ch TEXT, author TEXT, tag TEXT, content TEXT, ts DATETIME DEFAULT CURRENT_TIMESTAMP)")
        c.execute("INSERT INTO chat_logs(guild_id, ch, author, tag, content) VALUES(?, '系統動態', '成員變動', ?, ?)", (str(gid), tag, text))
        c.commit(); c.close()

    def bump(self, gid, col):
        day = datetime.date.today().isoformat()
        c = sqlite3.connect(DB)
        c.execute("INSERT INTO daily_stats(guild_id, day, msgs, joins, leaves) VALUES(?,?,0,0,0) ON CONFLICT(guild_id,day) DO NOTHING", (str(gid), day))
        c.execute(f"UPDATE daily_stats SET {col} = {col} + 1 WHERE guild_id=? AND day=?", (str(gid), day))
        c.commit(); c.close()

    @commands.Cog.listener()
    async def on_message(self, m):
        if m.guild and not m.author.bot:
            self.bump(m.guild.id, "msgs")

    @commands.Cog.listener()
    async def on_member_join(self, m):
        self.bump(m.guild.id, "joins"); self.log_evt(m.guild.id, "加入", f"{m} 加入伺服器")
        c = sqlite3.connect(DB)
        row = c.execute("SELECT data FROM welcome_cfg WHERE guild_id=?", (str(m.guild.id),)).fetchone()
        c.close()
        if not row: return
        d = json.loads(row[0])
        if d.get("wEnabled") and str(d.get("wCh", "")).isdigit():
            ch = m.guild.get_channel(int(d["wCh"]))
            if ch:
                desc = (d.get("wMsg") or "歡迎 {user} 加入 {server}！").replace("{user}", m.mention).replace("{server}", m.guild.name).replace("{count}", str(m.guild.member_count))
                emb = discord.Embed(title=d.get("wTitle") or "�� 新成員入境歡迎", description=desc, color=discord.Color.gold())
                emb.set_thumbnail(url=m.display_avatar.url)
                if d.get("wImg"): emb.set_image(url=d["wImg"])
                await ch.send(embed=emb)

    @commands.Cog.listener()
    async def on_member_remove(self, m):
        self.bump(m.guild.id, "leaves"); self.log_evt(m.guild.id, "離開", f"{m} 離開伺服器")
        c = sqlite3.connect(DB)
        row = c.execute("SELECT data FROM welcome_cfg WHERE guild_id=?", (str(m.guild.id),)).fetchone()
        c.close()
        if not row: return
        d = json.loads(row[0])
        if d.get("lEnabled") and str(d.get("lCh", "")).isdigit():
            ch = m.guild.get_channel(int(d["lCh"]))
            if ch:
                msg = (d.get("lMsg") or "�� {user} 已離開 {server}。").replace("{user}", str(m)).replace("{server}", m.guild.name)
                await ch.send(embed=discord.Embed(title="�� 成員離境通知", description=msg, color=discord.Color.dark_grey()))

async def setup(bot):
    await bot.add_cog(WeiguoAnalytics(bot))
