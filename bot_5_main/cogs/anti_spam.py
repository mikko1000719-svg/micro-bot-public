import logging
import time
from datetime import timedelta
from collections import defaultdict, deque

import discord
from discord.ext import commands


logger = logging.getLogger(__name__)

class AntiSpam(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.user_data = defaultdict(lambda: {"content": "", "count": 0, "burst": deque(maxlen=10)})
        self.guild_join_events = defaultdict(lambda: deque(maxlen=20))

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.guild or message.author.guild_permissions.administrator:
            return

        user_id = message.author.id
        content = message.content.strip()
        data = self.user_data[user_id]

        # 1.  ()
        if data["content"] == content:
            data["count"] += 1
        else:
            data["content"] = content
            data["count"] = 1

        if data["count"] >= 3:
            try:
                await message.author.timeout(timedelta(hours=24), reason=" 5.0 3 ")
                await message.channel.send(f" {message.author.mention} Auto 24 ")
                data["count"] = 0 # 
            except Exception as e:
                print(f"Failed: {e}")
                
        now = time.monotonic()
        burst = data["burst"]
        burst.append(now)
        while burst and now - burst[0] > 10:
            burst.popleft()
        if len(burst) >= 6:
            try:
                await message.author.timeout(timedelta(minutes=10), reason="反洗版：10 秒內連續送出 6 則訊息")
                burst.clear()
                await message.channel.send(f"🛡️ 已暫時限制 {message.author.mention}，原因：短時間大量發訊息。", delete_after=10)
            except discord.Forbidden:
                logger.exception("Anti-spam lacks permission: guild_id=%s", message.guild.id)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        now = time.monotonic()
        joins = self.guild_join_events[member.guild.id]
        joins.append(now)
        while joins and now - joins[0] > 10:
            joins.popleft()
        if len(joins) >= 8:
            try:
                channel = member.guild.system_channel
                if channel:
                    await channel.send(
                        "🛡️ 偵測到短時間大量成員加入，建議管理員立即檢查並暫時啟用伺服器防護。",
                        delete_after=30,
                    )
            except discord.HTTPException:
                logger.exception("Unable to send anti-raid alert: guild_id=%s", member.guild.id)

async def setup(bot):
    await bot.add_cog(AntiSpam(bot))