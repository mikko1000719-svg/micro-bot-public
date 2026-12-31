import asyncio
import logging
import os
from datetime import datetime, timedelta

import discord
from discord import app_commands
from discord.ext import tasks
from dotenv import load_dotenv

import db

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("customs")

load_dotenv()
TOKEN = os.getenv("DISCORD_TOKEN_CUSTOMS")
if not TOKEN:
    raise SystemExit("請在 .env 或環境變數中設定 DISCORD_TOKEN_CUSTOMS")

intents = discord.Intents.default()
intents.members = True
intents.message_content = True

AUTO_KICK_SECONDS = 5 * 86400  # 無邀請入境者 10 分鐘後自動踢除


class CustomsBot(discord.Client):
    def __init__(self):
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)
        self.synced = False
        self.loops_started = False
        self.delayed_kicks = {}  # user_id -> asyncio.Task

    # ---------- 設定工具 ----------

    def customs_guild_id(self):
        """找出已設定了 welcome_channel 的伺服器(即海關伺服器)"""
        conn = db.get_conn()
        rows = conn.execute(
            "SELECT DISTINCT guild_id FROM settings WHERE key = 'welcome_channel'"
        ).fetchall()
        conn.close()
        if not rows:
            return None
        return int(rows[0]["guild_id"])

    async def log_event(self, guild, message):
        """把事件寫到紀錄頻道"""
        if not guild:
            return
        channel_id = db.get_setting(guild.id, "log_channel")
        if not channel_id:
            return
        channel = guild.get_channel(int(channel_id))
        if channel is None:
            try:
                channel = await self.fetch_channel(int(channel_id))
            except discord.HTTPException:
                return
        try:
            await channel.send(message)
        except discord.HTTPException:
            log.warning("無法傳送紀錄訊息到頻道 %s", channel_id)

    async def safe_dm(self, user, content=None, embed=None):
        try:
            return await user.send(content=content, embed=embed)
        except (discord.Forbidden, discord.HTTPException):
            return None

    async def kick_member(self, guild, member, reason):
        try:
            await member.kick(reason=reason)
            await self.log_event(guild, f"已踢出 {member.mention}({member})|原因:{reason}")
            return True
        except (discord.Forbidden, discord.NotFound, discord.HTTPException) as e:
            await self.log_event(
                guild,
                f"踢出 {member.mention} 失敗|錯誤:{type(e).__name__}: {e}"
                "|請檢查機器人是否有「踢出成員」權限,以及機器人身分組是否高於對方。",
            )
            return False

    async def remove_notin_role(self, guild, member):
        """移除「未入境」身分組(完成入境審核時呼叫)"""
        rid = db.get_setting(guild.id, "role_pending")
        role = guild.get_role(int(rid)) if rid else None
        if role is None:
            role = discord.utils.get(guild.roles, name="未入境")
        if role is not None:
            try:
                await member.remove_roles(role, reason="已完成入境審核")
            except (discord.Forbidden, discord.HTTPException):
                await self.log_event(guild, "⚠️ 無法移除「未入境」身分組,請檢查角色順序與權限。")

    async def _kick_from_all_nations(self, customs_id, user, reason):
        """把使用者從所有已登記國家伺服器踢除"""
        for n in db.list_nations():
            nguild = self.get_guild(int(n["guild_id"]))
            if nguild is None:
                continue
            member = nguild.get_member(user.id)
            if member is None:
                try:
                    member = await nguild.fetch_member(user.id)
                except (discord.NotFound, discord.HTTPException):
                    continue
            await self.kick_member(nguild, member, reason)

    async def _handle_nation_removal(self, guild, user, customs_id, action):
        """成員被某國家伺服器移除/封禁:不列入黑名單、不影響其他伺服器,僅記錄"""
        customs_guild = self.get_guild(customs_id)
        if customs_guild is None:
            return
        nation = db.get_nation_by_guild(guild.id)
        nation_label = nation["name"] if nation is not None else f"伺服器(ID:{guild.id})"
        if db.has_valid_certificate(user.id):
            await self.log_event(
                customs_guild,
                f"ℹ️ {user} 被從國家「{nation_label}」{action},但持有其他有效入境許可證,"
                "不列入黑名單、不影響其他伺服器。",
            )
        else:
            await self.log_event(
                customs_guild,
                f"ℹ️ {user} 被從國家「{nation_label}」{action}(查無有效許可證,未自動列入黑名單)。",
            )

    # ---------- 事件 ----------

    async def on_ready(self):
        db.init_db()
        if not self.synced:
            self.synced = True
            # 快照全域指令定義,供之後新加入的伺服器使用
            self._command_snapshot = list(self.tree.get_commands())
            for guild in self.guilds:
                try:
                    self.tree.clear_commands(guild=guild)
                    self.tree.copy_global_to(guild=guild)
                    await self.tree.sync(guild=guild)
                    log.info("已即時同步指令到伺服器:%s", guild.name)
                except (discord.HTTPException, discord.Forbidden):
                    log.warning("同步指令到伺服器 %s 失敗", guild.name)
            # 移除 Discord 上的全域指令註冊,避免指令顯示兩次
            try:
                self.tree.clear_commands(guild=None)
                await self.tree.sync()
                log.info("已移除全域指令註冊,指令改為僅在各伺服器提供(舊的重複最多 1 小時內消失)")
            except discord.HTTPException:
                log.exception("移除全域指令註冊失敗")
        if not self.loops_started:
            self.loops_started = True
            self.role_loop.start()
            self.expiry_loop.start()
            # 啟動時執行一次舊成員入籍(2026-11-24 前加入主伺服器的成員)
            try:
                customs_id = self.customs_guild_id()
                if customs_id is not None and not db.get_setting(customs_id, "legacy_admit_done"):
                    main_guild_id = db.get_setting(customs_id, "main_guild_id")
                    main_guild = self.get_guild(int(main_guild_id)) if main_guild_id else None
                    if main_guild is not None and db.get_setting(customs_id, "main_in_role"):
                        result = await legacy_admit(main_guild, customs_id)
                        db.set_setting(customs_id, "legacy_admit_done", "1")
                        await self.log_event(self.get_guild(customs_id), "🛂 啟動時自動舊成員入籍:" + result)
            except Exception:
                log.exception("舊成員入籍失敗")
        log.info("海關已登入:%s", self.user)


    async def on_guild_join(self, guild):
        """加入新伺服器時立即同步指令(僅該伺服器),確保指令即時可用且不重複"""
        try:
            self.tree.clear_commands(guild=guild)
            try:
                self.tree.copy_global_to(guild=guild)
            except Exception:
                pass
            for cmd in getattr(self, "_command_snapshot", []):
                try:
                    self.tree.add_command(cmd, guild=guild)
                except Exception:
                    pass
            await self.tree.sync(guild=guild)
            log.info("已加入新伺服器並同步指令:%s", guild.name)
        except (discord.HTTPException, discord.Forbidden):
            log.warning("同步指令到新伺服器 %s 失敗", guild.name)
    async def _handle_join(self, member):
        """處理成員加入海關伺服器"""
        guild = member.guild
        # 一加入即給「未入境」身分組(在其他邏輯之前)
        role_notin_id = db.get_setting(guild.id, "role_pending")
        role_notin = guild.get_role(int(role_notin_id)) if role_notin_id else None
        if role_notin is None:
            role_notin = discord.utils.get(guild.roles, name="未入境")
        if role_notin is not None:
            try:
                await member.add_roles(role_notin, reason="剛入境,尚未完成審核")
            except (discord.Forbidden, discord.HTTPException):
                await self.log_event(guild, "⚠️ 無法給予「未入境」身分組,請檢查角色順序與權限。")
        if db.blacklist_has(member.id):
            await self.log_event(guild, f"🚫 {member.mention} 在黑名單中,已自動踢出。")
            await self.kick_member(guild, member, "黑名單使用者")
            return

        # 主伺服器成員:免入境審查,直接給「已入境」身分組
        main_guild_id = db.get_setting(guild.id, "main_guild_id")
        if main_guild_id:
            main_guild = self.get_guild(int(main_guild_id))
            main_member = None
            if main_guild is not None:
                main_member = main_guild.get_member(member.id)
                if main_member is None:
                    try:
                        main_member = await main_guild.fetch_member(member.id)
                    except (discord.NotFound, discord.HTTPException):
                        main_member = None
            if main_member is not None:
                role_in_id = db.get_setting(guild.id, "role_in")
                if role_in_id:
                    role = guild.get_role(int(role_in_id))
                    if role is not None:
                        try:
                            await member.add_roles(role, reason="主伺服器成員免審查入境")
                        except (discord.Forbidden, discord.HTTPException):
                            await self.log_event(guild, "⚠️ 無法給予「已入境」身分組,請檢查角色順序與權限。")
                await self.remove_notin_role(guild, member)
                await self.safe_dm(
                    member,
                    "🛬 歡迎回微國!您是主伺服器成員,已透過主伺服器通道直接入境(微國公民免入境審查)。",
                )
                await self.log_event(
                    guild, f"📥 {member.mention} 為主伺服器成員,已自動給予「已入境」身分組(免審查)。"
                )
                return

        invite_code = db.consume_invite(member.id)
        pending_role = discord.utils.get(guild.roles, name="旅客")
        if invite_code is not None:
            if pending_role is not None:
                try:
                    await member.add_roles(pending_role, reason="待填寫入境申請")
                except (discord.Forbidden, discord.HTTPException):
                    await self.log_event(guild, "⚠️ 無法給予 旅客 身分組,請檢查角色順序與權限。")
            form_channel_id = db.get_setting(guild.id, "form_channel")
            form_mention = f"<#{form_channel_id}>" if form_channel_id else "表單頻道"
            await self.safe_dm(
                member,
                f"🛬 歡迎來到 {guild.name}!請到 {form_mention} 點選「填寫入境申請」按鈕完成入境手續,"
                "通過審核後即可取得入境身分。",
            )
            await self.log_event(guild, f"📥 {member.mention} 持邀請({invite_code})入境,已標記為旅客。")
        else:
            await self.log_event(
                guild,
                f"⚠️ {member.mention} 未持有效邀請即加入伺服器,{AUTO_KICK_SECONDS // 86400} 日後將自動踢除。"
                "管理員可用 /攔截 立即踢出,或用 /放行 保留此人。",
            )
            user_id = member.id

            async def delayed_kick():
                await asyncio.sleep(AUTO_KICK_SECONDS)
                target = guild.get_member(user_id)
                if target is not None:
                    await self.log_event(guild, f"⏱️ {target.mention} 逾期未處理,自動踢除。")
                    await self.kick_member(guild, target, "未持有效邀請")

            task = self.loop.create_task(delayed_kick())
            self.delayed_kicks[user_id] = task

    async def on_member_join(self, member):
        customs_id = self.customs_guild_id()
        if customs_id is None or member.guild.id != customs_id:
            await self._handle_main_join(member, customs_id)
            return
        await self._handle_join(member)

    async def _handle_main_join(self, member, customs_id):
        """成員加入主伺服器:持有效許可證直接入籍;否則進入查驗流程"""
        if customs_id is None:
            return
        main_guild_id = db.get_setting(customs_id, "main_guild_id")
        if main_guild_id is None or member.guild.id != int(main_guild_id):
            return
        if db.blacklist_has(member.id):
            try:
                await member.kick(reason="黑名單使用者")
                await self.log_event(self.get_guild(customs_id), f"🚫 {member.mention} 在黑名單中,已於主伺服器自動踢出。")
            except (discord.Forbidden, discord.HTTPException):
                pass
            return
        role_in_id = db.get_setting(customs_id, "main_in_role")
        if db.has_valid_certificate(member.id):
            if role_in_id:
                role = member.guild.get_role(int(role_in_id))
                if role is not None:
                    try:
                        await member.add_roles(role, reason="持有效入境許可證")
                    except (discord.Forbidden, discord.HTTPException):
                        await self.log_event(self.get_guild(customs_id), "⚠️ 無法在主伺服器給予「已入境」身分組,請檢查角色順序與權限。")
            await self.safe_dm(member, "🛬 歡迎回到微國主伺服器!系統偵測到您持有有效的入境許可證,已直接為您入籍。")
            await self.log_event(self.get_guild(customs_id), f"📥 {member.mention} 持有效許可證加入主伺服器,已自動入籍。")
            return
        # 外來訪客:進入查驗流程
        pending_id = db.get_setting(customs_id, "main_pending_role")
        role_pending = member.guild.get_role(int(pending_id)) if pending_id else None
        if role_pending is None:
            role_pending = discord.utils.get(member.guild.roles, name="查驗中")
        if role_pending is not None:
            try:
                await member.add_roles(role_pending, reason="主伺服器查驗中")
            except (discord.Forbidden, discord.HTTPException):
                pass
        inspect_id = db.get_setting(customs_id, "main_inspect_channel")
        if inspect_id:
            ch = member.guild.get_channel(int(inspect_id))
            if ch is not None:
                try:
                    await ch.set_permissions(member, view_channel=True, send_messages=True, reason="查驗成員")
                except discord.HTTPException:
                    pass
                embed = discord.Embed(title="🔎 主伺服器查驗", color=discord.Color.orange())
                embed.add_field(name="成員", value=f"{member.mention}({member})", inline=False)
                embed.add_field(name="ID", value=str(member.id), inline=True)
                embed.add_field(name="加入時間", value=str(member.joined_at), inline=True)
                embed.add_field(
                    name="說明",
                    value="請出示您的入境許可證圖片或證書編號(WN-XXXXXX),管理員核對後會為您辦理入籍。",
                    inline=False,
                )
                embed.set_footer(text="管理員請使用下方按鈕處理")
                try:
                    await ch.send(embed=embed, view=InspectView(member.id))
                except discord.HTTPException:
                    pass
        await self.safe_dm(
            member,
            "🛬 歡迎來到微國主伺服器!請到查驗大廳出示您的入境許可證(圖片或證書編號 WN-XXXXXX),管理員核對後即可入籍。",
        )
        await self.log_event(self.get_guild(customs_id), f"🔎 {member.mention} 無許可證加入主伺服器,已進入查驗流程。")

    async def on_member_ban(self, guild, user):
        customs_id = self.customs_guild_id()
        if customs_id is None or guild.id == customs_id:
            return
        main_guild_id = db.get_setting(customs_id, "main_guild_id")
        if main_guild_id is not None and guild.id == int(main_guild_id):
            # 主伺服器封禁:黑名單 + 海關與所有國家伺服器同步踢除
            db.blacklist_add(user.id, "主伺服器封禁")
            customs_guild = self.get_guild(customs_id)
            if customs_guild is None:
                return
            await self.log_event(customs_guild, f"🚷 {user} 在主伺服器遭封禁,已加入黑名單並同步踢除。")
            member = customs_guild.get_member(user.id)
            if member is None:
                try:
                    member = await customs_guild.fetch_member(user.id)
                except (discord.NotFound, discord.HTTPException):
                    member = None
            if member is not None:
                await self.kick_member(customs_guild, member, "主伺服器封禁同步")
            await self._kick_from_all_nations(customs_id, user, "主伺服器封禁同步")
            return
        # 國家伺服器封禁:不黑名單、不影響其他伺服器
        await self._handle_nation_removal(guild, user, customs_id, "封禁")

    async def on_member_remove(self, member):
        customs_id = self.customs_guild_id()
        if customs_id is None or member.guild.id == customs_id:
            return
        main_guild_id = db.get_setting(customs_id, "main_guild_id")
        if main_guild_id is not None and member.guild.id == int(main_guild_id):
            # 主伺服器移除:黑名單 + 海關與所有國家伺服器同步踢除
            pass
            customs_guild = self.get_guild(customs_id)
            if customs_guild is None:
                return
            target = customs_guild.get_member(member.id)
            if target is not None:
                await self.kick_member(customs_guild, target, "主伺服器移除同步")
            await self.log_event(
                customs_guild, f"🚷 {member} 已從主伺服器離開或被移除,已加入黑名單並同步踢除。"
            )
            await self._kick_from_all_nations(customs_id, member, "主伺服器移除同步")
            return
        # 國家伺服器移除:不黑名單、不影響其他伺服器
        await self._handle_nation_removal(member.guild, member, customs_id, "移除")

    async def on_member_update(self, before, after):
        """取得「已認證遊客」身分組時,建立 30 天到期紀錄"""
        customs_id = self.customs_guild_id()
        if customs_id is None or after.guild.id != customs_id:
            return
        role_id = db.get_setting(customs_id, "role_tourist")
        if role_id is None:
            return
        had = any(r.id == int(role_id) for r in before.roles)
        has = any(r.id == int(role_id) for r in after.roles)
        if has and not had and db.get_expiry(after.id) is None:
            db.set_expiry(after.id, days=30)
            await self.log_event(after.guild, f"🛂 {after.mention} 取得「已認證遊客」身分組,30 天後到期。")

    # ---------- 背景工作 ----------

    @tasks.loop(seconds=10)
    async def role_loop(self):
        """每 10 秒處理待辦身分組指派,以及核可後的主伺服器一次性邀請"""
        customs_id = self.customs_guild_id()
        if customs_id is not None:
            guild = self.get_guild(customs_id)
            main_guild_id = db.get_setting(customs_id, "main_guild_id")
            if guild is not None:
                for row in db.fetch_pending_main_invites(5):
                    target_id = row["target_guild_id"]
                    if target_id:
                        target_guild = self.get_guild(int(target_id))
                    elif main_guild_id:
                        target_guild = self.get_guild(int(main_guild_id))
                    else:
                        db.finish_main_invite(row["id"], status="no_target_guild")
                        continue
                    if target_guild is None:
                        db.finish_main_invite(row["id"], status="guild_not_found")
                        await self.log_event(
                            guild,
                            f"⚠️ 無法為 <@{row['user_id']}> 建立入境邀請:機器人不在目標伺服器(ID:{target_id or main_guild_id})中,請先邀請機器人加入該伺服器。",
                        )
                        continue
                    inv_channel = target_guild.system_channel
                    if inv_channel is None:
                        inv_channel = next(
                            (c for c in target_guild.text_channels
                             if c.permissions_for(target_guild.me).create_instant_invite),
                            None,
                        )
                    if inv_channel is None:
                        db.finish_main_invite(row["id"], status="no_channel")
                        continue
                    try:
                        invite = await inv_channel.create_invite(
                            max_uses=1, max_age=0, unique=True, reason="微國海關入境邀請"
                        )
                    except (discord.Forbidden, discord.HTTPException):
                        db.finish_main_invite(row["id"], status="invite_failed")
                        await self.log_event(
                            guild,
                            f"⚠️ 為 <@{row['user_id']}> 建立目標伺服器(ID:{target_guild.id})的邀請失敗,請檢查機器人權限。",
                        )
                        continue
                    try:
                        invite_user = await self.fetch_user(int(row["user_id"]))
                    except (discord.NotFound, discord.HTTPException):
                        db.finish_main_invite(row["id"], status="user_not_found")
                        continue
                    nation = db.get_nation_by_guild(str(target_guild.id))
                    if nation is not None:
                        dm_text = f"🎉 已核准入境 {nation['name']}!這是您的一次性入境連結(不會過期,僅能使用一次,請勿轉讓):{invite.url}"
                    else:
                        dm_text = f"🏛️ 恭喜取得微國公民資格!這是您專屬的一次性主伺服器邀請(不會過期,僅能使用一次):{invite.url}"
                    sent = await self.safe_dm(invite_user, dm_text)
                    db.finish_main_invite(row["id"], status="dm_failed" if sent is None else "done")
        try:
            rows = db.fetch_pending_role_assignments()
        except Exception:
            return
        for row in rows:
            uid_int = int(row["user_id"])
            if row["action"] == "kick_main":
                if customs_id:
                    cg = self.get_guild(int(customs_id))
                    if cg and cg.get_member(uid_int):
                        await self.kick_member(cg, cg.get_member(uid_int), "入境許可證已撤銷（海關驅逐）")
                if main_guild_id:
                    mg = self.get_guild(int(main_guild_id))
                    if mg and mg.get_member(uid_int):
                        await self.kick_member(mg, mg.get_member(uid_int), "入境許可證已撤銷（母伺服器同步驅逐）")
                try:
                    u_obj = await self.fetch_user(uid_int)
                    await self._kick_from_all_nations(customs_id, u_obj, "入境許可證已撤銷（跨國同步驅逐）")
                except Exception:
                    pass
                db.finish_role_assignment(row["id"], status="done")
            if row["action"] == "grant" and main_guild_id:
                mg = self.get_guild(int(main_guild_id))
                if mg:
                    hall = discord.utils.get(mg.text_channels, name="查驗大廳")
                    if hall is None:
                        try: hall = await mg.create_text_channel("查驗大廳")
                        except Exception: hall = None
                    if hall:
                        conn = db.get_conn()
                        c_row = conn.execute("SELECT * FROM certificates WHERE user_id=? AND revoked=0 ORDER BY issued_at DESC LIMIT 1", (uid_int,)).fetchone()
                        a_row = conn.execute("SELECT * FROM applications WHERE user_id=? ORDER BY id DESC LIMIT 1", (uid_int,)).fetchone()
                        conn.close()
                        serial_txt = c_row["serial"] if c_row else "已核發"
                        from_txt = a_row["from_server"] if a_row else "未填寫"
                        reason_txt = a_row["reason"] if a_row else "通過審核"
                        v_emb = discord.Embed(
                            title="�� 母伺服器查驗大廳｜新入境旅客自動查驗證明",
                            description=f"請現場海關人員核對剛通過審核之旅客證件：\n・**旅客帳號**：<@{uid_int}> (`{uid_int}`)\n・**許可證編號**：`{serial_txt}`\n・**原屬國連結與護照**：{from_txt}\n・**入境事由**：{reason_txt}",
                            color=discord.Color.green()
                        )
                        try: await hall.send(content=f"�� <@{uid_int}> 請出示證件配合現場海關人員查驗！", embed=v_emb, view=InspectView(uid_int))
                        except Exception: pass
                continue
            guild = self.get_guild(int(row["guild_id"]))
            if guild is None:
                db.finish_role_assignment(row["id"], status="guild_not_found")
                continue
            try:
                member = await guild.fetch_member(int(row["user_id"]))
            except (discord.NotFound, discord.HTTPException):
                db.finish_role_assignment(row["id"], status="member_not_found")
                continue
            roles = []
            for key in ("role_in", "role_tourist"):
                rid = db.get_setting(guild.id, key)
                if rid:
                    role = guild.get_role(int(rid))
                    if role is not None:
                        roles.append(role)
            try:
                if row["action"] == "grant":
                    if roles:
                        await member.add_roles(*roles, reason="入境申請已核可")
                    await self.remove_notin_role(guild, member)
                    if db.get_expiry(member.id) is None:
                        db.set_expiry(member.id, days=30)
                    await self.log_event(guild, f"✅ 已為 {member.mention} 指派入境相關身分組。")
                else:
                    if roles:
                        await member.remove_roles(*roles, reason="證書被撤銷")
                    db.mark_expiry_done(member.id)
                    await self.log_event(guild, f"🚫 已移除 {member.mention} 的入境身分組(撤銷)。")
                db.finish_role_assignment(row["id"])
            except (discord.Forbidden, discord.HTTPException):
                await self.log_event(guild, f"⚠️ 處理 {member.mention} 的身分組指派失敗,請檢查權限。")
                db.finish_role_assignment(row["id"], status="error")

    @tasks.loop(minutes=60)
    async def expiry_loop(self):
        """每小時檢查到期:到期前 3 天提醒,到期即移除身分組並踢除"""
        customs_id = self.customs_guild_id()
        if customs_id is None:
            return
        guild = self.get_guild(customs_id)
        if guild is None:
            return
        now = datetime.now()
        for row in db.all_active_expiries():
            expires = datetime.fromisoformat(row["expires_at"])
            try:
                member = await guild.fetch_member(int(row["user_id"]))
            except (discord.NotFound, discord.HTTPException):
                db.mark_expiry_done(row["user_id"])
                continue
            if expires <= now:
                roles = []
                for key in ("role_tourist", "role_in"):
                    rid = db.get_setting(guild.id, key)
                    if rid:
                        role = guild.get_role(int(rid))
                        if role is not None:
                            roles.append(role)
                if roles:
                    try:
                        await member.remove_roles(*roles, reason="入境許可到期")
                    except (discord.Forbidden, discord.HTTPException):
                        pass
                await self.remove_notin_role(guild, member)
                await self.safe_dm(member, "⌛ 您的入境許可已到期,身分組已移除並請離境,歡迎日後再次申請。")
                await self.kick_member(guild, member, "入境許可到期")
                db.mark_expiry_done(row["user_id"])
                await self.log_event(guild, f"⌛ {member.mention} 的入境許可已到期,已移除身分組並踢除。")
            elif expires - now <= timedelta(days=3) and not row["reminded"]:
                await self.safe_dm(
                    member,
                    f"⚠️ 提醒:您的入境許可將於 {expires:%Y-%m-%d %H:%M} 到期,到期後將移除身分組並請離境。",
                )
                db.mark_expiry_reminded(row["user_id"])
                await self.log_event(guild, f"🔔 已提醒 {member.mention} 入境許可即將到期。")

    @role_loop.before_loop
    async def before_role_loop(self):
        await self.wait_until_ready()

    @expiry_loop.before_loop
    async def before_expiry_loop(self):
        await self.wait_until_ready()


bot = CustomsBot()


# ---------- 指令 ----------


def require_admin():
    async def predicate(interaction: discord.Interaction) -> bool:
        perms = interaction.user.guild_permissions
        if perms is None or not (perms.administrator or perms.manage_guild):
            await interaction.response.send_message("此指令僅限管理員使用。", ephemeral=True)
            return False
        return True

    return app_commands.check(predicate)


@bot.tree.command(name="入境設定", description="綁定海關伺服器:歡迎頻道、表單、表單頻道、紀錄頻道、身分組與主伺服器 ID")
@app_commands.describe(
    welcome_channel="海關伺服器的歡迎頻道(記錄與通知用)",
    form_channel="申請表單頻道(用於提醒入境者)",
    log_channel="管理紀錄頻道(事件紀錄用)",
    role_in="「已入境」身分組",
    role_tourist="「已認證遊客」身分組",
    role_pending="「未入境」身分組(可省略,未提供時依名稱尋找或自動建立)",
    main_guild_id="主(母國)伺服器的 ID(開發者模式右鍵伺服器圖示可複製)",
)
@require_admin()
async def 設定入境(
    interaction: discord.Interaction,
    welcome_channel: discord.TextChannel,
    form_channel: discord.TextChannel,
    log_channel: discord.TextChannel,
    role_in: discord.Role,
    role_tourist: discord.Role,
    main_guild_id: str,
    role_pending: discord.Role = None,
):
    gid = interaction.guild.id
    db.set_setting(gid, "welcome_channel", welcome_channel.id)
    db.set_setting(gid, "form_channel", form_channel.id)
    db.set_setting(gid, "log_channel", log_channel.id)
    db.set_setting(gid, "role_in", role_in.id)
    db.set_setting(gid, "role_tourist", role_tourist.id)
    if role_pending is not None:
        db.set_setting(gid, "role_pending", role_pending.id)
    else:
        rp = discord.utils.get(interaction.guild.roles, name="未入境")
        if rp is None:
            rp = await interaction.guild.create_role(
                name="未入境", color=discord.Color.dark_grey(), reason="入境設定自動建立"
            )
        db.set_setting(gid, "role_pending", rp.id)
    db.set_setting(gid, "main_guild_id", main_guild_id)
    db.set_setting(gid, "customs_guild_id", gid)
    await interaction.response.send_message(
        "✅ 海關設定完成:\n"
        f"・歡迎頻道:{welcome_channel.mention}\n"
        f"・表單頻道:{form_channel.mention}\n"
        f"・紀錄頻道:{log_channel.mention}\n"
        f"・已入境身分組:{role_in.mention}\n"
        f"・已認證遊客身分組:{role_tourist.mention}\n"
        f"・主伺服器 ID:{main_guild_id}",
        ephemeral=True,
    )
    await bot.log_event(interaction.guild, "🛠️ 管理員已更新海關設定。")


BOT_B_ID = 1534522831684108328  # 表單機器人的使用者 ID


@bot.tree.command(name="建設海關", description="一鍵建立海關基礎設施:身分組、頻道分類、頻道與權限,並自動綁定海關設定")
@app_commands.describe(main_guild_id="主(母國)伺服器的 ID(可省略,之後可用 /入境設定 補上)")
@require_admin()
async def 建設海關(interaction: discord.Interaction, main_guild_id: str = None):
    """一鍵建立海關基礎設施;已存在的身分組/頻道會依名稱重用,不重複建立"""
    await interaction.response.defer()
    guild = interaction.guild
    if guild is None:
        await interaction.followup.send("此指令僅能在伺服器中使用。", ephemeral=True)
        return

    created = []
    reused = []
    me = guild.get_member(bot.user.id) or bot.user
    bot_b = guild.get_member(BOT_B_ID) or discord.Object(BOT_B_ID)
    bot_over = discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_messages=True)
    everyone = guild.default_role

    async def get_role(name, color, hoisted=False):
        r = discord.utils.get(guild.roles, name=name)
        if r is None:
            r = await guild.create_role(name=name, color=color, hoist=hoisted, reason="建設海關")
            created.append("身分組:" + name)
        else:
            reused.append("身分組:" + name)
        return r

    async def get_category(name):
        c = discord.utils.get(guild.categories, name=name)
        if c is None:
            c = await guild.create_category(name, reason="建設海關")
            created.append("分類:" + name)
        else:
            reused.append("分類:" + name)
        return c

    async def get_channel(name, cat, overwrites):
        ch = discord.utils.get(guild.text_channels, name=name)
        if ch is None:
            ch = await guild.create_text_channel(name, category=cat, overwrites=overwrites, reason="建設海關")
            created.append("頻道:#" + name)
        else:
            reused.append("頻道:#" + name)
        return ch

    # 身分組
    role_in = await get_role("已入境", discord.Color.green())
    role_tourist = await get_role("已認證遊客", discord.Color.blue())
    role_pending = await get_role("旅客", discord.Color.dark_grey(), hoisted=True)
    role_staff = await get_role("海關人員", discord.Color.gold(), hoisted=True)
    role_notin = await get_role("未入境", discord.Color.dark_grey())

    speak = discord.PermissionOverwrite(view_channel=True, send_messages=True)
    view_only = discord.PermissionOverwrite(view_channel=True, send_messages=False)
    staff_over = discord.PermissionOverwrite(view_channel=True, send_messages=True)
    hidden = discord.PermissionOverwrite(view_channel=False, send_messages=False)

    # 分類與頻道
    hall = await get_category("🛂 海關大廳")
    apply_cat = await get_category("📋 入境申請")
    internal = await get_category("🗄️ 內部")

    welcome = await get_channel("歡迎大廳", hall, {
        me: bot_over, bot_b: bot_over, everyone: view_only,
        role_in: speak, role_staff: staff_over, role_pending: view_only,
    })
    announce = await get_channel("入境公告", hall, {
        me: bot_over, bot_b: bot_over, everyone: view_only,
        role_in: view_only, role_staff: staff_over, role_pending: view_only,
    })
    rules_ch = await get_channel("入境規則", hall, {
        me: bot_over, bot_b: bot_over, everyone: view_only,
        role_in: view_only, role_staff: staff_over, role_pending: view_only, role_notin: view_only,
    })
    help_ch = await get_channel("旅客求助", hall, {
        me: bot_over, bot_b: bot_over, everyone: view_only,
        role_in: speak, role_staff: staff_over, role_pending: speak,
    })
    form_ch = await get_channel("入境申請", apply_cat, {
        me: bot_over, bot_b: bot_over, everyone: view_only,
        role_in: speak, role_staff: staff_over, role_pending: speak,
    })
    review = await get_channel("人工審核", apply_cat, {
        me: bot_over, bot_b: bot_over, everyone: hidden, role_staff: staff_over,
    })
    log_ch = await get_channel("海關紀錄", internal, {
        me: bot_over, bot_b: bot_over, everyone: hidden, role_staff: staff_over,
    })

    # 在申請頻道張貼申請面板按鈕(由表單機器人以 custom_id 接手處理)
    try:
        saved_rules = db.get_setting(guild.id, "rules_text")
        rules_text = saved_rules or """【微國海關 入境規則】
1. 尊重其他成員,禁止騷擾、歧視或人身攻擊。
2. 禁止洗版、廣告與未經許可的宣傳連結。
3. 每人僅能申請一次入境,重複申請將被駁回。
4. 申請內容請誠實填寫,不得冒用他人身分。
5. 邀請連結為一次性個人連結,請勿轉讓或公開分享。
6. 違規者將被移除並列入黑名單,日後無法再入境。
7. 主伺服器成員享有微國公民待遇,免入境審查。
8. 入境許可到期(30 天)後,需重新申請方可再入境。"""
        posted_rules = False
        rules_msg = None
        async for msg in rules_ch.history(limit=10):
            if msg.author.id == bot.user.id:
                posted_rules = True
                rules_msg = msg
                break
        if posted_rules:
            try:
                await rules_msg.edit(content=rules_text)
            except discord.HTTPException:
                pass
        else:
            rules_msg = await rules_ch.send(rules_text)
        if not saved_rules:
            db.set_setting(guild.id, "rules_text", rules_text)
        if rules_msg is not None:
            db.set_setting(guild.id, "rules_message_id", rules_msg.id)
    except discord.HTTPException:
        log.warning("無法在 #入境規則 張貼規則")

    try:
        posted = False
        async for msg in form_ch.history(limit=25):
            if msg.components:
                posted = True
                break
        if not posted:
            panel_view = discord.ui.View(timeout=None)
            panel_view.add_item(discord.ui.Button(
                label="填寫入境申請", style=discord.ButtonStyle.primary, emoji="🛬", custom_id="customs_apply_button"
            ))
            await form_ch.send(
                content="🛬 想入境嗎?點擊下方按鈕填寫申請表,並填寫想入境的國家。提交後:AI 審核 → 自動或人工核可 → 私訊入境許可證圖片與所選國家的一次性入境連結(僅可使用一次,請勿轉讓),並取得「已入境」與「已認證遊客」身分組(期限 30 天)。主伺服器成員免申請,加入即自動入境。",
                view=panel_view,
            )
    except discord.HTTPException:
        log.warning("無法在 #入境申請 張貼申請面板")

    # 自動綁定設定(與 /入境設定 相同的鍵值;另替表單機器人綁好審核頻道)
    gid = guild.id
    db.set_setting(gid, "welcome_channel", welcome.id)
    db.set_setting(gid, "form_channel", form_ch.id)
    db.set_setting(gid, "review_channel", review.id)
    db.set_setting(gid, "log_channel", log_ch.id)
    db.set_setting(gid, "role_in", role_in.id)
    db.set_setting(gid, "role_tourist", role_tourist.id)
    db.set_setting(gid, "role_pending", role_notin.id)
    db.set_setting(gid, "customs_guild_id", gid)
    if main_guild_id:
        db.set_setting(gid, "main_guild_id", main_guild_id)

    embed = discord.Embed(title="🛠️ 建設海關完成", color=discord.Color.green())
    embed.add_field(name="新建", value=("、".join(created) if created else "無"), inline=False)
    embed.add_field(name="重用既有", value=("、".join(reused) if reused else "無"), inline=False)
    embed.add_field(
        name="已自動綁定",
        value=(
            f"歡迎頻道:{welcome.mention} 表單頻道:{form_ch.mention} 審核頻道:{review.mention} 紀錄頻道:{log_ch.mention} "
            f"已入境:{role_in.mention} 已認證遊客:{role_tourist.mention} 未入境:{role_notin.mention}"
        ),
        inline=False,
    )
    if main_guild_id:
        embed.set_footer(text=f"主伺服器 ID 已設為 {main_guild_id}")
    else:
        embed.set_footer(text="提醒:主伺服器 ID 尚未設定,可用 /入境設定 或再次執行 /建設海關 補上,黑名單同步才會生效")
    await interaction.followup.send(embed=embed)




def _get_staff_role(guild):
    rid = db.get_setting(guild.id, "role_staff")
    role = guild.get_role(int(rid)) if rid else None
    if role is None:
        role = discord.utils.get(guild.roles, name="海關人員")
    return role


def staff_or_admin(interaction: discord.Interaction) -> bool:
    perms = interaction.user.guild_permissions
    if perms is not None and perms.administrator:
        return True
    role = _get_staff_role(interaction.guild) if interaction.guild is not None else None
    if role is not None:
        return any(r.id == role.id for r in interaction.user.roles)
    return False


@bot.tree.command(name="新增國家", description="登記一個國家伺服器(機器人必須已加入該伺服器),供入境申請選擇")
@app_commands.describe(name="國家名稱(申請者將以此名稱選擇)", guild_id="該國家伺服器的 ID(開發者模式右鍵伺服器圖示可複製)")
@require_admin()
async def 新增國家(interaction: discord.Interaction, name: str, guild_id: str):
    gid = guild_id.strip()
    if not gid.isdigit():
        await interaction.response.send_message("❌ 伺服器 ID 格式不正確,請輸入純數字 ID。", ephemeral=True)
        return
    guild = bot.get_guild(int(gid))
    if guild is None:
        await interaction.response.send_message(
            f"❌ 機器人尚未加入該伺服器(ID:{gid})。請先用海關機器人的邀請網址把它加入該伺服器,再執行此指令。",
            ephemeral=True,
        )
        return
    db.add_nation(name.strip(), gid)
    await interaction.response.send_message(f"✅ 已登記國家「{name.strip()}」(伺服器 ID:{gid})。")
    await bot.log_event(interaction.guild, f"🌐 已登記國家「{name.strip()}」(伺服器 ID:{gid})。")


@bot.tree.command(name="移除國家", description="移除一個已登記的國家伺服器")
@app_commands.describe(guild_id="該國家伺服器的 ID")
@require_admin()
async def 移除國家(interaction: discord.Interaction, guild_id: str):
    gid = guild_id.strip()
    ok = db.remove_nation(gid)
    await interaction.response.send_message(
        f"✅ 已移除國家伺服器(ID:{gid})。" if ok else f"查無此國家伺服器(ID:{gid})。", ephemeral=True
    )
    if ok:
        await bot.log_event(interaction.guild, f"🌐 已移除國家伺服器(ID:{gid})。")


@bot.tree.command(name="國家清單", description="列出所有已登記的國家伺服器與機器人是否仍在其中")
@require_admin()
async def 國家清單(interaction: discord.Interaction):
    nations = db.list_nations()
    if not nations:
        await interaction.response.send_message("目前沒有登記任何國家伺服器。", ephemeral=True)
        return
    lines = []
    for n in nations:
        inside = bot.get_guild(int(n["guild_id"])) is not None
        state = "🟢 機器人在伺服器中" if inside else "🔴 機器人已不在伺服器中"
        lines.append(f"・{n['name']}(ID:{n['guild_id']})|{state}")
    embed = discord.Embed(
        title="🌐 國家清單",
        description="\n".join(lines),
        color=discord.Color.blurple(),
    )
    embed.set_footer(text=f"共 {len(nations)} 個國家")
    await interaction.response.send_message(embed=embed)


@bot.tree.command(name="增加管理員", description="授予使用者「海關人員」身分組(需管理員或海關人員身分)")
@app_commands.describe(user="要授予海關人員身分的成員")
async def 增加管理員(interaction: discord.Interaction, user: discord.Member):
    if not staff_or_admin(interaction):
        await interaction.response.send_message("此指令僅限管理員或「海關人員」身分組使用。", ephemeral=True)
        return
    customs_id = bot.customs_guild_id()
    guild = interaction.guild
    if customs_id is not None and interaction.guild.id != customs_id:
        guild = bot.get_guild(customs_id) or interaction.guild
    role = _get_staff_role(guild)
    if role is None:
        await interaction.response.send_message("找不到「海關人員」身分組,請先執行 /建設海關。", ephemeral=True)
        return
    member = guild.get_member(user.id)
    if member is None:
        try:
            member = await guild.fetch_member(user.id)
        except (discord.NotFound, discord.HTTPException):
            member = None
    if member is None:
        await interaction.response.send_message("該使用者不在海關伺服器中。", ephemeral=True)
        return
    try:
        await member.add_roles(role, reason="海關管理員任命")
        await interaction.response.send_message(f"✅ 已授予 {user.mention}「海關人員」身分組。")
        await bot.log_event(guild, f"🛠️ 已授予 {user.mention}「海關人員」身分組。")
    except (discord.Forbidden, discord.HTTPException):
        await interaction.response.send_message("⚠️ 授予身分組失敗,請檢查機器人權限與角色順序。", ephemeral=True)


@bot.tree.command(name="移除管理員", description="移除使用者的「海關人員」身分組(需管理員或海關人員身分)")
@app_commands.describe(user="要移除海關人員身分的成員")
async def 移除管理員(interaction: discord.Interaction, user: discord.Member):
    if not staff_or_admin(interaction):
        await interaction.response.send_message("此指令僅限管理員或「海關人員」身分組使用。", ephemeral=True)
        return
    customs_id = bot.customs_guild_id()
    guild = interaction.guild
    if customs_id is not None and interaction.guild.id != customs_id:
        guild = bot.get_guild(customs_id) or interaction.guild
    role = _get_staff_role(guild)
    if role is None:
        await interaction.response.send_message("找不到「海關人員」身分組,請先執行 /建設海關。", ephemeral=True)
        return
    member = guild.get_member(user.id)
    if member is None:
        try:
            member = await guild.fetch_member(user.id)
        except (discord.NotFound, discord.HTTPException):
            member = None
    if member is None:
        await interaction.response.send_message("該使用者不在海關伺服器中。", ephemeral=True)
        return
    try:
        await member.remove_roles(role, reason="海關管理員卸任")
        await interaction.response.send_message(f"✅ 已移除 {user.mention} 的「海關人員」身分組。")
        await bot.log_event(guild, f"🛠️ 已移除 {user.mention} 的「海關人員」身分組。")
    except (discord.Forbidden, discord.HTTPException):
        await interaction.response.send_message("⚠️ 移除身分組失敗,請檢查機器人權限與角色順序。", ephemeral=True)



class InspectView(discord.ui.View):
    """主伺服器查驗:驗證通過 / 踢出(僅管理員或海關人員)"""

    def __init__(self, user_id):
        super().__init__(timeout=None)
        self.user_id = user_id
        ok_btn = discord.ui.Button(
            label="✅ 驗證通過", style=discord.ButtonStyle.success,
            custom_id=f"customs_inspect_pass_{user_id}",
        )
        ok_btn.callback = self.pass_cb
        kick_btn = discord.ui.Button(
            label="❌ 踢出", style=discord.ButtonStyle.danger,
            custom_id=f"customs_inspect_kick_{user_id}",
        )
        kick_btn.callback = self.kick_cb
        self.add_item(ok_btn)
        self.add_item(kick_btn)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        perms = interaction.user.guild_permissions
        if perms is not None and (perms.administrator or perms.manage_guild):
            return True
        role = None
        if interaction.guild is not None:
            role = discord.utils.get(interaction.guild.roles, name="海關人員")
        if role is not None and any(r.id == role.id for r in interaction.user.roles):
            return True
        await interaction.response.send_message("此按鈕僅限管理員或「海關人員」使用。", ephemeral=True)
        return False

    async def pass_cb(self, interaction: discord.Interaction):
        await interaction.response.defer()
        customs_id = bot.customs_guild_id()
        guild = interaction.guild
        member = guild.get_member(self.user_id)
        if member is None:
            await interaction.followup.send("該成員已不在伺服器中。", ephemeral=True)
            return
        role_in_id = db.get_setting(customs_id, "main_in_role") if customs_id else None
        role_pending_id = db.get_setting(customs_id, "main_pending_role") if customs_id else None
        try:
            if role_in_id:
                r = guild.get_role(int(role_in_id))
                if r is not None:
                    await member.add_roles(r, reason="主伺服器查驗通過")
            if role_pending_id:
                rp = guild.get_role(int(role_pending_id))
                if rp is not None:
                    await member.remove_roles(rp, reason="查驗通過")
            if interaction.channel is not None:
                try:
                    await interaction.channel.set_permissions(member, overwrite=None, reason="查驗完成")
                except discord.HTTPException:
                    pass
            await bot.safe_dm(member, "✅ 查驗通過!您已取得主伺服器的「已入境」身分組,歡迎成為微國的一員。")
        except (discord.Forbidden, discord.HTTPException):
            await interaction.followup.send("⚠️ 操作失敗,請檢查機器人權限與角色順序。", ephemeral=True)
            return
        await interaction.followup.send(f"✅ 已通過查驗並為 {member.mention} 入籍。")
        for child in self.children:
            child.disabled = True
        try:
            await interaction.message.edit(view=self)
        except discord.HTTPException:
            pass
        if customs_id:
            await bot.log_event(bot.get_guild(customs_id), f"✅ 主伺服器查驗通過:{member.mention}。")

    async def kick_cb(self, interaction: discord.Interaction):
        await interaction.response.defer()
        guild = interaction.guild
        member = guild.get_member(self.user_id)
        if member is None:
            await interaction.followup.send("該成員已不在伺服器中。", ephemeral=True)
            return
        db.blacklist_add(member.id, "主伺服器查驗未通過")
        try:
            await member.kick(reason="主伺服器查驗未通過")
        except (discord.Forbidden, discord.HTTPException):
            await interaction.followup.send("⚠️ 踢出失敗,請檢查機器人權限。", ephemeral=True)
            return
        await interaction.followup.send(f"🚫 已踢出 {member.mention} 並列入黑名單。")
        customs_id = bot.customs_guild_id()
        if customs_id:
            await bot.log_event(bot.get_guild(customs_id), f"🚫 主伺服器查驗未通過:已踢出 {member.mention} 並列入黑名單。")


async def _ensure_role(guild, name, color, hoisted=False):
    r = discord.utils.get(guild.roles, name=name)
    if r is None:
        r = await guild.create_role(name=name, color=color, hoist=hoisted, reason="建設母伺服器接收區")
    return r


async def legacy_admit(guild, customs_id, progress=None):
    """把 2026-11-24 之前加入主伺服器的成員批次加入「已入境」(每秒 1 人,每 20 人回報)"""
    role_in_id = db.get_setting(customs_id, "main_in_role")
    if not role_in_id:
        return "尚未設定主伺服器的「已入境」身分組,請先執行 /建設母伺服器接收區。"
    role = guild.get_role(int(role_in_id))
    if role is None:
        return "找不到主伺服器的「已入境」身分組。"
    cutoff = datetime(2026, 11, 24)
    targets = []
    for m in guild.members:
        if m.bot:
            continue
        if any(r.id == role.id for r in m.roles):
            continue
        if m.joined_at is None or m.joined_at.replace(tzinfo=None) < cutoff:
            targets.append(m)
    done = 0
    for m in targets:
        try:
            await m.add_roles(role, reason="舊成員入籍")
        except (discord.Forbidden, discord.HTTPException):
            pass
        done += 1
        if progress is not None and done % 20 == 0:
            try:
                await progress.edit(content=f"⏳ 舊成員入籍進度:{done}/{len(targets)}")
            except discord.HTTPException:
                pass
        await asyncio.sleep(1)
    return f"完成:共為 {done} 位舊成員加上「已入境」身分組(應加入 {len(targets)} 人)。"


@bot.tree.command(name="建設母伺服器接收區", description="在主伺服器建立海關查驗區(分類、公告、查驗大廳)與海關人員、已入境、查驗中身分組")
@require_admin()
@app_commands.describe(require_passport="是否勾選強制要求護照附圖（預設否）")
async def 建設母伺服器接收區(interaction: discord.Interaction, require_passport: bool = False):
    await interaction.response.defer()
    guild = interaction.guild
    if guild is None:
        await interaction.followup.send("此指令僅能在伺服器中使用。", ephemeral=True)
        return
    customs_id = bot.customs_guild_id()
    if customs_id is None:
        await interaction.followup.send("請先在海關伺服器完成 /入境設定 或 /建設海關,再執行此指令。", ephemeral=True)
        return
    me = guild.get_member(bot.user.id) or bot.user
    everyone = guild.default_role
    role_staff = await _ensure_role(guild, "海關人員", discord.Color.gold(), True)
    role_in = await _ensure_role(guild, "已入境", discord.Color.green())
    role_pending = await _ensure_role(guild, "查驗中", discord.Color.dark_grey())
    cat = discord.utils.get(guild.categories, name="🛂 海關查驗區")
    if cat is None:
        cat = await guild.create_category("🛂 海關查驗區", reason="建設母伺服器接收區")
    announce = discord.utils.get(guild.text_channels, name="入境公告")
    if announce is None:
        announce = await guild.create_text_channel(
            "入境公告",
            category=cat,
            overwrites={
                me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_messages=True),
                everyone: discord.PermissionOverwrite(view_channel=True, send_messages=False),
                role_staff: discord.PermissionOverwrite(view_channel=True, send_messages=True),
            },
            reason="建設母伺服器接收區",
        )
    inspect = discord.utils.get(guild.text_channels, name="查驗大廳")
    if inspect is None:
        inspect = await guild.create_text_channel(
            "查驗大廳",
            category=cat,
            overwrites={
                me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_messages=True),
                everyone: discord.PermissionOverwrite(view_channel=False),
                role_staff: discord.PermissionOverwrite(view_channel=True, send_messages=True),
            },
            reason="建設母伺服器接收區",
        )
    db.set_setting(customs_id, "main_staff_role", role_staff.id)
    db.set_setting(customs_id, "main_in_role", role_in.id)
    db.set_setting(customs_id, "main_pending_role", role_pending.id)
    db.set_setting(customs_id, "main_announce_channel", announce.id)
    db.set_setting(customs_id, "main_inspect_channel", inspect.id)
    db.set_setting(customs_id, "main_guild_id", guild.id)
    db.set_nation_passport(guild.id, require_passport)
    lobby = discord.utils.get(guild.text_channels, name="入境大廳")
    if lobby is None:
        lobby = await guild.create_text_channel("入境大廳", category=cat, overwrites={me: discord.PermissionOverwrite(view_channel=True, send_messages=True), everyone: discord.PermissionOverwrite(view_channel=True, send_messages=True), role_staff: discord.PermissionOverwrite(view_channel=True, send_messages=True)}, reason="建立入境大廳認證區")
        await lobby.send("�� **歡迎來到入境大廳！** 已認證入境的旅客請在此上傳入境認證證據，或等待海關機器人自動核發電子入境憑證。")
    db.set_setting(customs_id, "main_lobby_channel", lobby.id)
    embed = discord.Embed(title="🛠️ 母伺服器接收區建設完成", color=discord.Color.green())
    embed.add_field(
        name="身分組",
        value=f"海關人員:{role_staff.mention} 已入境:{role_in.mention} 查驗中:{role_pending.mention}",
        inline=False,
    )
    embed.add_field(
        name="頻道",
        value=f"{announce.mention}、{inspect.mention}(分類:🛂 海關查驗區)",
        inline=False,
    )
    embed.set_footer(text="提醒:接下來請執行 /舊成員入籍,把既有成員納入已入境。")
    await interaction.followup.send(embed=embed)
    await bot.log_event(bot.get_guild(customs_id), f"🛠️ 已建設主伺服器(ID:{guild.id})的海關查驗區。")


@bot.tree.command(name="舊成員入籍", description="把 2026-11-24 之前加入主伺服器的舊成員批次加入「已入境」身分組")
@require_admin()
async def 舊成員入籍(interaction: discord.Interaction):
    await interaction.response.send_message("⏳ 舊成員入籍開始處理,請稍候...")
    customs_id = bot.customs_guild_id()
    if customs_id is None:
        await interaction.followup.send("請先在海關伺服器完成設定。", ephemeral=True)
        return
    main_guild_id = db.get_setting(customs_id, "main_guild_id")
    if main_guild_id is None or interaction.guild.id != int(main_guild_id):
        await interaction.followup.send("此指令請在主(母國)伺服器中執行。", ephemeral=True)
        return
    result = await legacy_admit(interaction.guild, customs_id, progress=interaction.message)
    await interaction.followup.send("🛂 " + result)
    await bot.log_event(bot.get_guild(customs_id), "🛂 已執行舊成員入籍:" + result)



@bot.tree.command(name="海關規則發送", description="發布或更新 #入境規則 的規則內容(若已有規則訊息則原地更新)")
@app_commands.describe(content="完整的規則文字內容")
async def 海關規則發送(interaction: discord.Interaction, content: str):
    if not staff_or_admin(interaction):
        await interaction.response.send_message("此指令僅限管理員或「海關人員」身分組使用。", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    guild = interaction.guild
    rules_ch = discord.utils.get(guild.text_channels, name="入境規則") if guild else None
    if rules_ch is None:
        await interaction.followup.send("找不到 #入境規則 頻道,請先執行 /建設海關 建立頻道後再試。", ephemeral=True)
        return
    old_id = db.get_setting(guild.id, "rules_message_id")
    new_msg = None
    if old_id:
        try:
            old_msg = await rules_ch.fetch_message(int(old_id))
            try:
                await old_msg.edit(content=content[:2000])
                new_msg = old_msg
            except discord.HTTPException:
                try:
                    await old_msg.delete()
                except discord.HTTPException:
                    pass
        except (discord.NotFound, discord.HTTPException):
            pass
    if new_msg is None:
        try:
            new_msg = await rules_ch.send(content[:2000])
        except (discord.Forbidden, discord.HTTPException):
            await interaction.followup.send("⚠️ 無法在 #入境規則 張貼訊息,請檢查機器人權限。", ephemeral=True)
            return
    db.set_setting(guild.id, "rules_text", content[:4000])
    db.set_setting(guild.id, "rules_message_id", new_msg.id)
    await interaction.followup.send("✅ 入境規則已發布/更新完成。", ephemeral=True)
    await bot.log_event(guild, "🛠️ 管理員已發布/更新入境規則。")


@bot.tree.command(name="編輯規則", description="原地編輯已發布的入境規則內容(每伺服器 60 秒冷卻一次)")
@app_commands.checks.cooldown(1, 60.0, key=lambda i: (i.guild_id,))
@app_commands.describe(content="新的規則文字內容")
async def 編輯規則(interaction: discord.Interaction, content: str):
    if not staff_or_admin(interaction):
        await interaction.response.send_message("此指令僅限管理員或「海關人員」身分組使用。", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    guild = interaction.guild
    old_id = db.get_setting(guild.id, "rules_message_id") if guild else None
    if not old_id:
        await interaction.followup.send("尚未找到已發布的規則訊息,請先用 /海關規則發送 發布規則。", ephemeral=True)
        return
    rules_ch = discord.utils.get(guild.text_channels, name="入境規則")
    if rules_ch is None:
        await interaction.followup.send("找不到 #入境規則 頻道,請先執行 /建設海關。", ephemeral=True)
        return
    try:
        msg = await rules_ch.fetch_message(int(old_id))
        await msg.edit(content=content[:2000])
    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
        await interaction.followup.send(
            "⚠️ 編輯規則訊息失敗(訊息可能已被刪除),請改用 /海關規則發送 重新發布。", ephemeral=True
        )
        return
    db.set_setting(guild.id, "rules_text", content[:4000])
    await interaction.followup.send("✅ 入境規則已更新。", ephemeral=True)
    await bot.log_event(guild, "🛠️ 管理員已編輯入境規則。")


@bot.tree.command(name="查看規則", description="查看目前儲存的入境規則內容(限管理員與海關人員)")
async def 查看規則(interaction: discord.Interaction):
    if not staff_or_admin(interaction):
        await interaction.response.send_message("此指令僅限管理員或「海關人員」身分組使用。", ephemeral=True)
        return
    if interaction.guild is None:
        await interaction.response.send_message("此指令僅能在伺服器中使用。", ephemeral=True)
        return
    rules_text = db.get_setting(interaction.guild.id, "rules_text")
    if not rules_text:
        await interaction.response.send_message("尚未設定自訂規則(目前使用預設規則)。", ephemeral=True)
        return
    await interaction.response.send_message(rules_text[:1900], ephemeral=True)


@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    if isinstance(error, app_commands.CommandOnCooldown):
        msg = f"指令冷卻中,請於 {int(error.retry_after) + 1} 秒後再試。"
        try:
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
        except discord.HTTPException:
            pass
    else:
        log.exception("指令發生錯誤:%s", error)


@bot.tree.command(name="未入境", description="列出伺服器中尚未取得「已入境」身分組的成員名單")
@require_admin()
async def 未入境名單(interaction: discord.Interaction):
    await interaction.response.defer()
    role_in_id = db.get_setting(interaction.guild.id, "role_in")
    if role_in_id is None:
        await interaction.followup.send("尚未設定「已入境」身分組,請先用 /入境設定 綁定。", ephemeral=True)
        return
    pending = [
        m for m in interaction.guild.members
        if not m.bot and not any(r.id == int(role_in_id) for r in m.roles)
    ]
    lines = [f"・{m.mention}({m})" for m in pending[:50]]
    embed = discord.Embed(
        title="🛃 未入境名單",
        description="\n".join(lines) if lines else "目前沒有未入境的成員。",
        color=discord.Color.orange(),
    )
    embed.set_footer(text=f"未入境總計:{len(pending)} 人(最多顯示 50 名)")
    await interaction.followup.send(embed=embed)


@bot.tree.command(name="入境人數", description="顯示入境統計:總人數、未入境、已入境、已認證遊客、到期中")
@require_admin()
async def 入境人數(interaction: discord.Interaction):
    guild = interaction.guild
    role_in_id = db.get_setting(guild.id, "role_in")
    role_tourist_id = db.get_setting(guild.id, "role_tourist")
    members = [m for m in guild.members if not m.bot]
    total = len(members)
    in_count = 0
    tourist_count = 0
    if role_in_id:
        in_count = sum(1 for m in members if any(r.id == int(role_in_id) for r in m.roles))
    if role_tourist_id:
        tourist_count = sum(1 for m in members if any(r.id == int(role_tourist_id) for r in m.roles))
    expiring = len(db.all_active_expiries())
    embed = discord.Embed(title="📊 入境統計", color=discord.Color.blurple())
    embed.add_field(name="成員總數", value=str(total), inline=True)
    embed.add_field(name="未入境", value=str(total - in_count), inline=True)
    embed.add_field(name="已入境", value=str(in_count), inline=True)
    embed.add_field(name="已認證遊客", value=str(tourist_count), inline=True)
    embed.add_field(name="到期中(未過期)", value=str(expiring), inline=True)
    await interaction.response.send_message(embed=embed)


@bot.tree.command(name="發邀請", description="建立一次性邀請(24 小時有效)並私訊給指定使用者")
@app_commands.describe(user="要發送邀請的對象")
@require_admin()
async def 發邀請(interaction: discord.Interaction, user: discord.User):
    await interaction.response.defer(ephemeral=True)
    welcome_id = db.get_setting(interaction.guild.id, "welcome_channel")
    channel = interaction.guild.get_channel(int(welcome_id)) if welcome_id else None
    if channel is None:
        channel = interaction.channel
    try:
        invite = await channel.create_invite(
            max_uses=1, max_age=86400, unique=True, reason="海關一次性入境邀請"
        )
    except (discord.Forbidden, discord.HTTPException):
        await interaction.followup.send("建立邀請失敗,請檢查頻道權限。")
        return
    db.add_invite(user.id, invite.code)
    form_channel_id = db.get_setting(interaction.guild.id, "form_channel")
    form_mention = f"<#{form_channel_id}>" if form_channel_id else "#入境申請"
    msg = await bot.safe_dm(
        user,
        f"🎫 您收到來自 {interaction.guild.name} 的一次性入境邀請(24 小時內有效,僅可使用一次):\n{invite.url}\n"
        f"加入後您會先被標記為「未入境」;請到 {form_mention} 點「填寫入境申請」按鈕完成申請,"
        "審核通過後會私訊入境許可證圖片與後續說明給您。",
    )
    if msg is None:
        await interaction.followup.send(
            f"⚠️ 邀請已建立({invite.code})但無法私訊 {user.mention},請對方開啟伺服器私訊。"
        )
        await bot.log_event(interaction.guild, f"🎫 已為 {user.mention} 建立一次性邀請({invite.code}),但私訊失敗。")
    else:
        await interaction.followup.send(f"✅ 已將一次性邀請私訊給 {user.mention}。")
        await bot.log_event(interaction.guild, f"🎫 已為 {user.mention} 建立一次性邀請({invite.code})。")


@bot.tree.command(name="攔截", description="立即踢出指定的未授權入境者(不用等 10 分鐘自動踢除)")
@app_commands.describe(user="要攔截(踢出)的成員")
@require_admin()
async def 攔截(interaction: discord.Interaction, user: discord.Member):
    task = bot.delayed_kicks.pop(user.id, None)
    if task:
        task.cancel()
    db.blacklist_add(user.id, "管理員手動攔截")
    ok = await bot.kick_member(interaction.guild, user, "管理員手動攔截")
    if ok:
        await interaction.response.send_message(
            f"🚫 已攔截 {user.mention}(已踢出並列入黑名單)。"
        )
    else:
        await interaction.response.send_message(
            f"⚠️ 已將 {user.mention} 列入黑名單,但踢出失敗;"
            "請檢查機器人是否有「踢出成員」權限,或機器人身分組是否高於對方。",
            ephemeral=True,
        )
        await bot.log_event(
            interaction.guild, f"🚫 {user.mention} 已列入黑名單,但踢出失敗(請檢查權限)。"
        )


@bot.tree.command(name="放行", description="取消指定成員的 10 分鐘自動踢除,允許其留在伺服器")
@app_commands.describe(user="要放行的成員")
@require_admin()
async def 放行(interaction: discord.Interaction, user: discord.Member):
    task = bot.delayed_kicks.pop(user.id, None)
    if task:
        task.cancel()
        await interaction.response.send_message(f"✅ 已放行 {user.mention},自動踢除已取消。")
        await bot.log_event(interaction.guild, f"✅ 管理員已放行 {user.mention}。")
    else:
        await interaction.response.send_message(f"{user.mention} 目前沒有排程中的自動踢除。", ephemeral=True)


@bot.tree.command(name="黑名單", description="管理不受歡迎名單:新增 add、移除 remove、列出 list（支援分國與全域）")
@app_commands.describe(
    action="動作",
    user="對象使用者(名單以外的動作必填)",
    reason="加入原因",
    scope="套用範圍（預設為本伺服器獨立黑名單，可選全域黑名單）"
)
@app_commands.choices(
    action=[
        app_commands.Choice(name="add(新增)", value="add"),
        app_commands.Choice(name="remove(移除)", value="remove"),
        app_commands.Choice(name="list(列出)", value="list"),
    ],
    scope=[
        app_commands.Choice(name="本國獨立黑名單", value="local"),
        app_commands.Choice(name="全域黑名單（全網同步）", value="global"),
    ]
)
@require_admin()
async def 黑名單(
    interaction: discord.Interaction,
    action: app_commands.Choice[str],
    user: discord.User = None,
    reason: str = "手動加入",
    scope: app_commands.Choice[str] = None,
):
    target_scope = "GLOBAL" if (scope and scope.value == "global") else str(interaction.guild.id)
    scope_label = "全域黑名單" if target_scope == "GLOBAL" else f"本國獨立黑名單({interaction.guild.name})"

    if action.value == "add":
        if user is None:
            await interaction.response.send_message("請指定要加入黑名單的使用者。", ephemeral=True)
            return
        db.blacklist_add_scoped(user.id, reason, guild_id=target_scope)
        await interaction.response.send_message(
            f"�� 已將 {user.mention} 加入**{scope_label}**。此操作不會自動踢出對方；若要立即踢出請使用 /攔截 或 /踢出同步。"
        )
    elif action.value == "remove":
        if user is None:
            await interaction.response.send_message("請指定要移出黑名單的使用者。", ephemeral=True)
            return
        ok = db.blacklist_remove(user.id)
        await interaction.response.send_message(
            f"✅ 已將 {user.mention} 移出黑名單。" if ok else f"{user.mention} 不在黑名單中。"
        )
    else:
        rows = db.blacklist_all()
        if not rows:
            return await interaction.response.send_message("�� 全域與本國黑名單目前皆為空的。")
        chunks, cur, clen = [], [], 0
        for idx, r in enumerate(rows, 1):
            gt = "全域" if ("guild_id" not in r.keys() or r["guild_id"] in (None, "GLOBAL")) else f"分國:{r['guild_id']}"
            line = f"{idx}. <@{r['user_id']}> [{gt}]：{r['reason']}"
            if clen + len(line) + 1 > 3800:
                chunks.append("\n".join(cur)); cur, clen = [line], len(line)
            else:
                cur.append(line); clen += len(line) + 1
        if cur: chunks.append("\n".join(cur))
        await interaction.response.send_message(embed=discord.Embed(title=f"�� 海關黑名單（共 {len(rows)} 人｜第 1/{len(chunks)} 頁）", description=chunks[0], color=discord.Color.dark_red()))
        for pi, ch in enumerate(chunks[1:], 2):
            await interaction.followup.send(embed=discord.Embed(title=f"�� 海關黑名單（第 {pi}/{len(chunks)} 頁）", description=ch, color=discord.Color.dark_red()))


@bot.tree.command(name="踢出同步", description="依黑名單與已撤銷許可證名單執行本伺服器踢出同步")
@app_commands.describe(mode="選擇同步範圍")
@app_commands.choices(mode=[
    app_commands.Choice(name="僅本國黑名單＋已撤銷證件者（預設安全模式）", value="local"),
    app_commands.Choice(name="含全域黑名單＋本國黑名單＋已撤銷證件者", value="global"),
])
async def 踢出同步(interaction: discord.Interaction, mode: app_commands.Choice[str] = None):
    if not staff_or_admin(interaction):
        return await interaction.response.send_message("❌ 僅限管理員或海關人員使用。", ephemeral=True)
    await interaction.response.defer(ephemeral=True)
    g = interaction.guild
    use_global = (mode is not None and mode.value == "global")
    conn = db.get_conn()
    revoked_ids = {int(r[0]) for r in conn.execute("SELECT DISTINCT user_id FROM certificates WHERE revoked=1").fetchall()}
    valid_ids = {int(r[0]) for r in conn.execute("SELECT DISTINCT user_id FROM certificates WHERE revoked=0").fetchall()}
    conn.close()
    revoked_only = revoked_ids - valid_ids
    kicked = 0
    for m in list(g.members):
        if m.bot or m.id == g.owner_id: continue
        is_bl = db.blacklist_has_scoped(m.id, str(g.id)) if not use_global else (db.blacklist_has_scoped(m.id, str(g.id)) or db.blacklist_has_scoped(m.id, "GLOBAL"))
        if is_bl or (m.id in revoked_only):
            try:
                await g.kick(m, reason="海關黑名單或已撤銷許可證踢出同步")
                kicked += 1
            except Exception: pass
    await interaction.followup.send(f"✅ **踢出同步完成**｜本伺服器實際踢出：`{kicked}` 人")

@bot.tree.command(name="查驗證件", description="要求並查驗新進旅客或目標成員的入境許可證與護照狀態")
@app_commands.describe(member="要查驗證件的旅客")
async def 查驗證件(interaction: discord.Interaction, member: discord.Member):
    cert = db.get_user_active_certificate(member.id) if hasattr(db, "get_user_active_certificate") else None
    if cert:
        await interaction.response.send_message(f"✅ **證件查驗通過**：{member.mention} 持有有效入境許可證 `{cert['serial']}`！")
    else:
        await interaction.response.send_message(f"⚠️ **證件查驗警告**：{member.mention} 尚未持有有效入境許可證！請立即前往海關大廳填寫 `/申請表單`（無護照國家請於護照欄填寫「無」並附上原屬國伺服器連結）。")

if __name__ == "__main__":
    bot.run(TOKEN)
