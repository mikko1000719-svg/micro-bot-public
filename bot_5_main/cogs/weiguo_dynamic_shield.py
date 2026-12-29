import json, sqlite3, time, datetime
import discord
from discord.ext import commands

DB = "/opt/shield_api/shield_dynamic.db"

class WeiguoDynamicShield(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.tracker = {}

    def get_cfg(self, guild_id):
        try:
            c = sqlite3.connect(DB)
            row = c.execute("SELECT data FROM configs WHERE guild_id=?", (str(guild_id),)).fetchone()
            c.close()
            return json.loads(row[0]) if row else None
        except Exception:
            return None

    def write_log(self, guild_id, text):
        try:
            c = sqlite3.connect(DB)
            c.execute("INSERT INTO logs(guild_id, msg) VALUES(?, ?)", (str(guild_id), text))
            c.commit(); c.close()
        except Exception:
            pass

    async def punish(self, guild, member, action, reason, cfg):
        if not member or member.id == guild.owner_id or member.id == self.bot.user.id:
            return
        if cfg.get("mode") == "full" and str(member.id) in [str(x) for x in cfg.get("whitelist", [])]:
            return
        if action == "off":
            return
        try:
            if action == "ban":
                await guild.ban(member, reason=reason, delete_message_seconds=60)
                act_name = "封鎖成員"
            elif action == "kick":
                await guild.kick(member, reason=reason)
                act_name = "踢出成員"
            elif action.startswith("mute"):
                days = 7 if "7" in action else 1
                await member.timeout(datetime.timedelta(days=days), reason=reason)
                act_name = f"禁言 {days} 天"
            else:
                act_name = "僅警告"
        except Exception as e:
            act_name = f"處置失敗({type(e).__name__})"

        log_msg = f"觸發規則【{reason}】｜對象：{member} ({member.id})｜執行：{act_name}"
        self.write_log(guild.id, log_msg)
        lcid = str(cfg.get("logChannelId", "")).strip()
        if lcid.isdigit():
            ch = guild.get_channel(int(lcid)) or await self.bot.fetch_channel(int(lcid))
            if ch:
                embed = discord.Embed(title="��️ 微國防禦系統警報", description=log_msg, color=discord.Color.red())
                await ch.send(embed=embed)

    def hit(self, guild_id, user_id, rule, limit, sec):
        if limit <= 0:
            return False
        sec = sec if sec > 0 else 10
        key = (guild_id, user_id, rule)
        now = time.time()
        arr = [t for t in self.tracker.get(key, []) if now - t <= sec] + [now]
        self.tracker[key] = arr
        if len(arr) >= limit:
            self.tracker[key] = []
            return True
        return False

    @commands.Cog.listener()
    async def on_message(self, message):
        if not message.guild or message.author.bot:
            return
        cfg = self.get_cfg(message.guild.id)
        if not cfg or cfg.get("mode") == "off":
            return
        gid, uid = message.guild.id, message.author.id
        # 1. 提及所有人
        if (message.mention_everyone or "@everyone" in message.content or "@here" in message.content):
            if self.hit(gid, uid, "ping", int(cfg.get("pingMax", 0)), int(cfg.get("pingSec", 0))):
                await self.punish(message.guild, message.author, cfg.get("actPing", "ban"), "提及所有人 (@everyone/@here)", cfg)
                return
        # 2. 字數轟炸
        c_max = int(cfg.get("charMax", 0))
        if c_max > 0 and len(message.content) >= c_max:
            await self.punish(message.guild, message.author, cfg.get("actSpam", "ban"), f"單則訊息字數超過 {c_max} 字", cfg)
            return
        # 3. 訊息洗版
        if self.hit(gid, uid, "spam", int(cfg.get("spamMax", 0)), int(cfg.get("spamSec", 0))):
            await self.punish(message.guild, message.author, cfg.get("actSpam", "ban"), "短時間重複洗版", cfg)

    @commands.Cog.listener()
    async def on_member_join(self, member):
        cfg = self.get_cfg(member.guild.id)
        if not cfg or cfg.get("mode") == "off":
            return
        if member.bot and cfg.get("botGuard", "off") != "off":
            await self.punish(member.guild, member, cfg.get("botGuard"), "未授權機器人加入", cfg)

async def setup(bot):
    await bot.add_cog(WeiguoDynamicShield(bot))

    def log_chat(self, guild_id, ch_name, author, tag, text):
        try:
            c = sqlite3.connect(DB)
            c.execute("CREATE TABLE IF NOT EXISTS chat_logs (id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id TEXT, ch TEXT, author TEXT, tag TEXT, content TEXT, ts DATETIME DEFAULT CURRENT_TIMESTAMP)")
            c.execute("INSERT INTO chat_logs(guild_id, ch, author, tag, content) VALUES(?, ?, ?, ?, ?)", (str(guild_id), ch_name, str(author), tag, text[:1500]))
            c.execute("DELETE FROM chat_logs WHERE id NOT IN (SELECT id FROM chat_logs ORDER BY id DESC LIMIT 1000)")
            c.commit(); c.close()
        except Exception:
            pass

    def extract_msg(self, message):
        parts = []
        if message.content:
            parts.append(message.content)
        for e in message.embeds:
            et = " | ".join(x for x in [e.title, e.description] if x)
            if et:
                parts.append(f"[卡片: {et}]")
        for a in message.attachments:
            parts.append(f"[附件: {a.url}]")
        return " ".join(parts) or "(空白訊息)"

    @commands.Cog.listener("on_message")
    async def monitor_all_messages(self, message):
        if not message.guild:
            return
        ch_name = getattr(message.channel, "name", "未知頻道")
        is_news = getattr(message.channel, "is_news", lambda: False)()
        tag = "公告" if is_news else ("機器人" if message.author.bot else "發言")
        self.log_chat(message.guild.id, ch_name, f"{message.author} ({message.author.id})", tag, self.extract_msg(message))

    @commands.Cog.listener("on_message_delete")
    async def monitor_deleted_messages(self, message):
        if not message.guild:
            return
        ch_name = getattr(message.channel, "name", "未知頻道")
        who = f"{message.author} ({message.author.id})" if message.author else "未知發送者"
        self.log_chat(message.guild.id, ch_name, who, "已刪除", self.extract_msg(message))
