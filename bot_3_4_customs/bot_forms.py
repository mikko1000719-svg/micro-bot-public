import asyncio
import io
import json
import logging
import os
import random
import string
from datetime import datetime, timedelta

import discord
from discord import app_commands
from dotenv import load_dotenv
from google import genai
from PIL import Image, ImageDraw, ImageFont

import db

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("forms")

load_dotenv()
TOKEN = os.getenv("DISCORD_TOKEN_FORMS")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
if not TOKEN:
    raise SystemExit("請在 .env 或環境變數中設定 DISCORD_TOKEN_FORMS")

intents = discord.Intents.default()
intents.members = True


def serial_number() -> str:
    """產生 WN-XXXXXX 格式的證書編號"""
    code = "".join(random.choices(string.ascii_uppercase + string.digits, k=6))
    return f"WN-{code}"


def gemini_review(name, from_server, reason, agree):
    """請 Gemini 評分 0-100(越高越可靠),失敗時回傳 None"""
    if not GEMINI_API_KEY:
        return None
    prompt = (
        "你是一個微國家 Discord 社群的海關審核員。請評估以下入境申請,"
        "判斷它是認真申請還是垃圾訊息或搗亂。請只回傳 JSON,格式為:"
        '{"score": 0到100的整數, "reason": "一句話理由"}。'
        "分數 70 以上代表可靠,40 以下代表高度可疑。\n"
        "注意:以觀光、參訪、旅遊、外交、建交、拜訪朋友、看朋友、參觀、交流等為目的的申請屬於正當理由,"
        "應給予 70 分以上(自動核可),除非內容明顯是垃圾訊息、搗亂或冒犯。\n\n"
        f"姓名/自稱:{name}\n來自哪個伺服器:{from_server}\n"
        f"想加入的原因:{reason}\n是否同意規則:{agree}"
    )
    try:
        client = genai.Client(api_key=GEMINI_API_KEY)
        resp = client.models.generate_content(
            model="gemini-2.5-flash", contents=prompt
        )
        text = (resp.text or "").strip()
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end == -1:
            return None
        data = json.loads(text[start:end + 1])
        score = int(data.get("score"))
        reason = str(data.get("reason", ""))[:100]
        if not 0 <= score <= 100:
            return None
        return score, reason
    except Exception:
        log.exception("Gemini 審核失敗")
        return None


def make_certificate(name, serial, issued, expires, user_id=None, handle=None) -> bytes:
    """用 Pillow 產生 640x360 的入境許可證 PNG"""
    img = Image.new("RGB", (640, 360), (245, 248, 252))
    draw = ImageDraw.Draw(img)
    border_color = (30, 80, 140)
    draw.rectangle([8, 8, 631, 351], outline=border_color, width=4)
    draw.rectangle([20, 20, 619, 339], outline=(120, 160, 200), width=1)

    def font(size):
        try:
            return ImageFont.load_default(size=size)
        except TypeError:
            return ImageFont.load_default()

    title_font = font(34)
    text_font = font(16)
    small_font = font(12)

    draw.text((320, 55), "微國 入境許可證", fill=border_color, font=title_font, anchor="mm")
    draw.text((320, 92), "ENTRY PERMIT", fill=(120, 140, 160), font=small_font, anchor="mm")
    draw.line((60, 112, 580, 112), fill=(120, 160, 200), width=2)

    draw.text((60, 138), "持有人:", fill=(60, 80, 100), font=text_font)
    draw.text((170, 138), name[:24], fill=(20, 40, 70), font=text_font)
    id_text = "申請人ID: " + str(user_id) if user_id else ""
    if handle:
        id_text = (id_text + "  ") if id_text else ""
        id_text += "@" + str(handle)
    if id_text:
        draw.text((60, 160), id_text, fill=(90, 110, 130), font=small_font)
    draw.text((60, 182), "證書編號:", fill=(60, 80, 100), font=text_font)
    draw.text((170, 182), serial, fill=(20, 40, 70), font=text_font)
    draw.text((60, 212), "核發日期:", fill=(60, 80, 100), font=text_font)
    draw.text((170, 212), issued, fill=(20, 40, 70), font=text_font)
    draw.text((60, 242), "有效期限:", fill=(60, 80, 100), font=text_font)
    draw.text((170, 242), expires, fill=(20, 40, 70), font=text_font)

    draw.text((320, 305), "本證由微國海關核發,請妥善保管", fill=(110, 130, 150), font=small_font, anchor="mm")

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class FormsBot(discord.Client):
    def __init__(self):
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)
        self.synced = False

    def customs_guild_id(self):
        conn = db.get_conn()
        rows = conn.execute(
            "SELECT DISTINCT guild_id FROM settings WHERE key = 'customs_guild_id'"
        ).fetchall()
        conn.close()
        return int(rows[0]["guild_id"]) if rows else None

    async def get_review_channel(self, guild_id):
        channel_id = db.get_setting(guild_id, "review_channel")
        if not channel_id:
            return None
        channel = self.get_channel(int(channel_id))
        if channel is None:
            try:
                channel = await self.fetch_channel(int(channel_id))
            except discord.HTTPException:
                return None
        return channel

    async def safe_dm(self, user, content=None, file=None):
        try:
            return await user.send(content=content, file=file)
        except (discord.Forbidden, discord.HTTPException):
            return None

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
        try:
            for row in db.get_open_appeals():
                bot.add_view(AppealView(row["id"], int(row["user_id"])))
            for row in db.get_pending_review_apps():
                bot.add_view(ReviewView(row["id"], int(row["user_id"])))
            for row in db.get_recent_ai_approved(50):
                if row["serial"]:
                    bot.add_view(OverrideView(row["serial"]))
        except Exception:
            pass
        log.info("表單已登入:%s", self.user)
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



bot = FormsBot()


class ApplyModal(discord.ui.Modal, title="入境申請表單"):
    name = discord.ui.TextInput(
        label="姓名/自稱", placeholder="例如「小王」", max_length=32, required=True
    )
    from_server = discord.ui.TextInput(
        label="來自哪個伺服器", placeholder="填你目前所在的伺服器名稱", max_length=100, required=True
    )
    target_nation = discord.ui.TextInput(
        label="想入境的國家",
        placeholder="填寫想入境的國家名稱(名單請見公告),連結僅可使用一次",
        max_length=64,
        required=True,
    )
    reason = discord.ui.TextInput(
        label="想加入的原因",
        placeholder="一到兩句話說明你想加入的理由",
        style=discord.TextStyle.paragraph,
        max_length=500,
        required=True,
    )
    agree = discord.ui.TextInput(
        label="是否同意規則", placeholder="回答「同意」(規則見 #入境規則)", max_length=20, required=True
    )

    async def on_submit(self, interaction: discord.Interaction):
        # 先驗證「想入境的國家」(有登記國家時必須符合名單)
        nations = db.list_nations()
        chosen_nation = None
        if nations:
            chosen_nation = db.find_nation_by_name(self.target_nation.value)
            if chosen_nation is None:
                names = "、".join(n["name"] for n in nations)
                await interaction.response.send_message(
                    f"⚠️ 查無「{self.target_nation.value.strip()}」這個國家。目前可選擇的國家:{names}。"
                    "請回到 #入境申請 重新點「填寫入境申請」按鈕,並從名單中選擇國家。",
                    ephemeral=True,
                )
                return
        await interaction.response.defer(ephemeral=True)
        user = interaction.user
        nation_display = (
            chosen_nation["name"]
            if chosen_nation
            else (self.target_nation.value.strip() or "未指定(需人工審核)")
        )
        rules_mention = None
        if interaction.guild is not None:
            rules_ch = discord.utils.get(interaction.guild.text_channels, name="入境規則")
            if rules_ch is not None:
                rules_mention = rules_ch.mention
        guild_id = interaction.guild.id if interaction.guild else None
        # 冷卻檢查:已有 3 次以上被拒絕或撤銷,48 小時內不得再申請
        if db.count_finished_attempts(user.id) >= 3:
            wait_until = "稍後"
            latest = db.latest_application_time(user.id)
            if latest:
                try:
                    dt = datetime.fromisoformat(latest) + timedelta(days=2)
                    wait_until = f"{dt.month} 月 {dt.day} 日"
                except ValueError:
                    pass
            await bot.safe_dm(user, f"⚠️ 短期內申請次數已達上限,請於 {wait_until} 後再試。")
            await interaction.followup.send(
                f"⚠️ 短期內申請次數已達上限,請於 {wait_until} 後再試。", ephemeral=True
            )
            return
        app_id = db.save_application(
            user.id, self.name.value, self.from_server.value, self.reason.value, self.agree.value, "審核中",
            target_nation_guild_id=str(chosen_nation["guild_id"]) if chosen_nation else None,
        )
        review = gemini_review(
            self.name.value, self.from_server.value, self.reason.value, self.agree.value
        )
        if review is not None:
            score, ai_reason = review
            db.update_application(app_id, score=score, status=f"AI評分:{score}")
        else:
            score, ai_reason = None, None
            db.update_application(app_id, status="AI無法評分,待人工審核")

        if guild_id:
            channel = await bot.get_review_channel(guild_id)
        else:
            channel = None

        if score is not None and score >= 70:
            await self.finalize_approval(
                user, app_id, channel, score, ai_reason, auto=True,
                nation_name=(chosen_nation["name"] if chosen_nation else None),
                nation_guild_id=(str(chosen_nation["guild_id"]) if chosen_nation else None),
            )
            await interaction.followup.send(
                "✅ 您的申請已通過自動審核,入境許可證已私訊給您!", ephemeral=True
            )
            return
        if score is not None and score < 40:
            db.update_application(app_id, status="已自動拒絕")
            if channel:
                await channel.send(
                    embed=self.build_embed(user, app_id, score, ai_reason, "❌ AI已自動拒絕", rules_mention, nation_display)
                )
            await open_appeal(user, app_id, ai_reason or "AI 審核分數過低(低於 40 分)", interaction.guild)
            await interaction.followup.send("❌ 您的申請未通過審核,已私訊您申訴頻道連結。", ephemeral=True)
            return

        # 40-69 分或 AI 失敗:送人工審核
        if channel:
            view = ReviewView(app_id, user.id)
            await channel.send(
                embed=self.build_embed(user, app_id, score, ai_reason, "🧑‍⚖️ 待人工審核", rules_mention, nation_display), view=view
            )
        status = "待人工審核" if score is None else "待人工審核(AI 建議)"
        db.update_application(app_id, status=status)
        await interaction.followup.send(
            "📋 申請已送出,請耐心等待管理員審核,結果將私訊通知您。", ephemeral=True
        )

    def build_embed(self, user, app_id, score, ai_reason, status, rules_mention=None, nation_name=None):
        embed = discord.Embed(
            title="🛃 入境申請",
            description=f"申請編號 #{app_id}",
            color=discord.Color.blurple(),
        )
        embed.add_field(name="申請人", value=f"{user.mention}({user})", inline=False)
        embed.add_field(name="姓名/自稱", value=self.name.value, inline=True)
        embed.add_field(name="來自伺服器", value=self.from_server.value, inline=True)
        embed.add_field(name="加入原因", value=self.reason.value[:1000], inline=False)
        embed.add_field(name="同意規則", value=self.agree.value, inline=True)
        if rules_mention:
            embed.add_field(name="入境規則", value=f"規則見 {rules_mention}", inline=True)
        embed.add_field(name="想入境的國家", value=nation_name or "未指定(需人工審核)", inline=True)
        ai_text = (
            f"AI 評分:{score} 分|{ai_reason}" if score is not None else "AI 無法評分,請人工審核"
        )
        embed.add_field(name="AI 審核", value=ai_text, inline=False)
        embed.set_footer(text=status)
        return embed

    async def finalize_approval(self, user, app_id, channel, score, ai_reason, auto=False, nation_name=None, nation_guild_id=None):
        """核可:產生證書、私訊、寫入資料庫並請海關機器人指派身分組"""
        serial = serial_number()
        issued_dt = datetime.now()
        expires_dt = issued_dt + timedelta(days=30)
        issued = issued_dt.strftime("%Y-%m-%d")
        expires = expires_dt.strftime("%Y-%m-%d")
        png = make_certificate(self.name.value, serial, issued, expires, user_id=user.id, handle=getattr(user, "name", None))
        file = discord.File(io.BytesIO(png), filename=f"entry_permit_{serial}.png")
        sent = await bot.safe_dm(
            user,
            f"🎉 恭喜!您的入境申請已核可。\n證書編號:{serial}\n有效期限至 {expires},到期前會再提醒您。",
            file=file,
        )
        db.save_certificate(
            serial, user.id, self.name.value, issued, expires,
            target_nation_guild_id=str(nation_guild_id) if nation_guild_id else None,
        )
        db.update_application(app_id, status=("AI已核可" if auto else "人工核可"), serial=serial)
        customs_id = bot.customs_guild_id() or (channel.guild.id if channel else None)
        if customs_id:
            db.add_pending_role_assignment(user.id, customs_id, action="grant")
            if nation_guild_id:
                db.add_pending_main_invite(user.id, guild_id=str(nation_guild_id))
            elif db.get_setting(customs_id, "main_guild_id"):
                db.add_pending_main_invite(user.id)
        if channel:
            embed = discord.Embed(
                title="✅ 已核可",
                description=f"申請 #{app_id}|申請人:{user.mention}\n證書編號:{serial}|到期日:{expires}",
                color=discord.Color.green(),
            )
            embed.add_field(name="入境國家", value=nation_name or "未指定", inline=True)
            ai_text = f"AI 評分:{score} 分|{ai_reason}" if score is not None else "人工審核"
            embed.add_field(name="AI 審核", value=ai_text, inline=False)
            embed.set_footer(text="AI已核可,如需撤銷請點下方按鈕" if auto else "管理員核可")
            view = OverrideView(serial) if auto else None
            await channel.send(embed=embed, view=view)
        if sent is None:
            if channel:
                await channel.send(
                    f"⚠️ 無法私訊 {user.mention} 證書(證書編號 {serial}),請對方開啟伺服器私訊。"
                )


class ReviewView(discord.ui.View):
    """人工審核:核可 / 拒絕"""

    def __init__(self, app_id, user_id):
        super().__init__(timeout=None)
        self.app_id = app_id
        self.user_id = user_id
        approve_btn = discord.ui.Button(
            label="✅ 核可", style=discord.ButtonStyle.success,
            custom_id=f"customs_review_approve_{app_id}",
        )
        approve_btn.callback = self.approve
        reject_btn = discord.ui.Button(
            label="❌ 拒絕", style=discord.ButtonStyle.danger,
            custom_id=f"customs_review_reject_{app_id}",
        )
        reject_btn.callback = self.reject
        self.add_item(approve_btn)
        self.add_item(reject_btn)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        perms = interaction.user.guild_permissions
        if perms is None or not (perms.administrator or perms.manage_guild):
            await interaction.response.send_message("此按鈕僅限管理員使用。", ephemeral=True)
            return False
        return True

    async def approve(self, interaction: discord.Interaction):
        await interaction.response.defer()
        user = await bot.fetch_user(self.user_id)
        conn = db.get_conn()
        row = conn.execute("SELECT * FROM applications WHERE id = ?", (self.app_id,)).fetchone()
        conn.close()
        hch = discord.utils.get(interaction.guild.text_channels, name="海關歷史館") or await interaction.guild.create_text_channel("海關歷史館")
        msgs = [f"[{m.created_at.strftime('%H:%M')}] {m.author.display_name}: {m.content}" async for m in interaction.channel.history(limit=50, oldest_first=True)]
        await hch.send(embed=discord.Embed(title=f"�� 申訴通過歸檔｜{user.display_name}", description="\n".join(msgs)[:3900] or "無對話紀錄", color=discord.Color.green()))
        await bot.safe_dm(user, "✅ 您的申訴已由海關管理員審核通過！您現在可以重新加入母伺服器。")
        for child in self.children: child.disabled = True
        await interaction.message.edit(view=self)
        await interaction.followup.send(f"✅ 已核可 {user.mention} 的申訴，完整對話已移送 {hch.mention}！")
        return
        # 用資料庫中的申請內容執行核可流程
        handler = ApplyModal()
        handler.name.value = row["name"]
        handler.from_server.value = row["from_server"]
        handler.reason.value = row["reason"]
        handler.agree.value = row["agree"]
        channel = await bot.get_review_channel(interaction.guild.id)
        nation_name = None
        if row["target_nation_guild_id"]:
            nrow = db.get_nation_by_guild(row["target_nation_guild_id"])
            if nrow is not None:
                nation_name = nrow["name"]
        await handler.finalize_approval(
            user, self.app_id, channel, None, "管理員人工核可", auto=False,
            nation_name=nation_name, nation_guild_id=row["target_nation_guild_id"],
        )
        db.update_application(self.app_id, status="人工核可")
        await interaction.followup.send(f"✅ 已核可 {user.mention} 的申請(#{self.app_id})。")
        bot.loop.create_task(run_customs_ai_debate(interaction.guild, interaction.channel, row["name"], row["reason"], "通過核可"))
        for child in self.children:
            child.disabled = True
        await interaction.message.edit(view=self)

    async def reject(self, interaction: discord.Interaction):
        await interaction.response.defer()
        user = await bot.fetch_user(self.user_id)
        db.update_application(self.app_id, status="人工拒絕")
        await open_appeal(user, self.app_id, "管理員人工審核未通過", interaction.guild)
        await interaction.followup.send(f"❌ 已拒絕 {user.mention} 的申請(#{self.app_id}),並已開啟申訴頻道。")
        bot.loop.create_task(run_customs_ai_debate(interaction.guild, interaction.channel, "該旅客", "人工審核未通過", "拒絕入境"))
        for child in self.children:
            child.disabled = True
        await interaction.message.edit(view=self)


class OverrideView(discord.ui.View):
    """AI 已核可申請的管理員撤銷按鈕"""

    def __init__(self, serial):
        super().__init__(timeout=None)
        self.serial = serial
        revoke_btn = discord.ui.Button(
            label="❌ 撤銷核可", style=discord.ButtonStyle.danger,
            custom_id=f"customs_override_revoke_{serial}",
        )
        revoke_btn.callback = self.override
        self.add_item(revoke_btn)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        perms = interaction.user.guild_permissions
        if perms is None or not (perms.administrator or perms.manage_guild):
            await interaction.response.send_message("此按鈕僅限管理員使用。", ephemeral=True)
            return False
        return True

    async def override(self, interaction: discord.Interaction):
        await interaction.response.defer()
        cert = db.get_certificate(self.serial)
        if cert is None or cert["revoked"]:
            await interaction.followup.send("此證書已撤銷或不存在。", ephemeral=True)
            return
        db.revoke_certificate(self.serial)
        try:
            ov_user = await bot.fetch_user(int(cert["user_id"]))
            await bot.safe_dm(
                ov_user,
                f"🚫 您的入境許可證({self.serial})已被撤銷,身分組將被移除。您日後可重新填寫入境申請表再次申請入境。",
            )
        except (discord.NotFound, discord.HTTPException):
            pass
        await log_to_channel(interaction.guild, f"🚫 管理員已撤銷核可證書 {self.serial}(<@{cert['user_id']}>)。")
        customs_id = bot.customs_guild_id()
        if customs_id:
            db.add_pending_role_assignment(cert["user_id"], customs_id, action="revoke")
        await interaction.followup.send(f"🚫 已撤銷證書 {self.serial},並排定移除身分組。")
        for child in self.children:
            child.disabled = True
        await interaction.message.edit(view=self)



BOT_A_ID = 1534583260837974117  # 海關機器人的使用者 ID


async def _staff_check(interaction: discord.Interaction) -> bool:
    perms = interaction.user.guild_permissions
    if perms is not None and (perms.administrator or perms.manage_guild):
        return True
    guild = interaction.guild
    if guild is not None:
        rid = db.get_setting(guild.id, "role_staff")
        staff = guild.get_role(int(rid)) if rid else None
        if staff is None:
            staff = discord.utils.get(guild.roles, name="海關人員")
        if staff is not None:
            return any(r.id == staff.id for r in interaction.user.roles)
    return False


async def open_appeal(user, app_id, reason_text, guild):
    """建立申訴私密頻道、私訊連結並張貼原申請與拒絕原因(含處理按鈕)"""
    if guild is None:
        await bot.safe_dm(user, "❌ 您的入境申請未通過審核。原因:" + (reason_text or "未提供") + "。")
        return
    try:
        rid = db.get_setting(guild.id, "role_staff")
        staff = guild.get_role(int(rid)) if rid else None
        if staff is None:
            staff = discord.utils.get(guild.roles, name="海關人員")
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            user: discord.PermissionOverwrite(view_channel=True, send_messages=True),
            bot.user: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, manage_messages=True, manage_channels=True
            ),
            guild.get_member(BOT_A_ID) or discord.Object(BOT_A_ID): discord.PermissionOverwrite(
                view_channel=True, send_messages=True
            ),
        }
        if staff is not None:
            overwrites[staff] = discord.PermissionOverwrite(view_channel=True, send_messages=True)
        cname = ("申訴-" + (user.name or str(user.id))).replace(" ", "-")[:32]
        channel = discord.utils.get(guild.text_channels, name=cname)
        if channel is None:
            channel = await guild.create_text_channel(cname, overwrites=overwrites, reason="入境申訴")
        db.set_appeal(app_id, channel.id, "open")
        embed = discord.Embed(
            title="🛃 入境申請申訴",
            description=f"申請編號 #{app_id}",
            color=discord.Color.orange(),
        )
        embed.add_field(name="申請人", value=f"{user.mention}({user})", inline=False)
        embed.add_field(name="拒絕原因", value=reason_text or "未提供", inline=False)
        embed.set_footer(text="管理員請使用下方按鈕處理申訴")
        await channel.send(embed=embed, view=AppealView(app_id, int(user.id)))
        await bot.safe_dm(
            user,
            f"❌ 您的入境申請未通過審核。原因:{reason_text or '未提供'}。\n"
            f"如果您想申訴,請到您的專屬申訴頻道說明:{channel.mention}(連結:{channel.jump_url})",
        )
    except (discord.Forbidden, discord.HTTPException):
        await log_to_channel(guild, f"⚠️ 無法為 <@{user.id}> 建立申訴頻道,請檢查機器人權限。")
        await bot.safe_dm(
            user,
            "❌ 您的入境申請未通過審核。原因:" + (reason_text or "未提供") + "。如有疑問請聯絡管理員。",
        )


class AppealView(discord.ui.View):
    """申訴處理:通過申訴 / 維持拒絕(僅管理員或海關人員)"""

    def __init__(self, app_id, user_id):
        super().__init__(timeout=None)
        self.app_id = app_id
        self.user_id = user_id
        approve = discord.ui.Button(
            label="✅ 通過申訴", style=discord.ButtonStyle.success,
            custom_id=f"customs_appeal_approve_{app_id}",
        )
        approve.callback = self.approve_cb
        deny = discord.ui.Button(
            label="❌ 維持拒絕", style=discord.ButtonStyle.danger,
            custom_id=f"customs_appeal_deny_{app_id}",
        )
        deny.callback = self.deny_cb
        self.add_item(approve)
        self.add_item(deny)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not await _staff_check(interaction):
            await interaction.response.send_message("此按鈕僅限管理員或「海關人員」使用。", ephemeral=True)
            return False
        return True

    async def approve_cb(self, interaction: discord.Interaction):
        await interaction.response.defer()
        conn = db.get_conn()
        row = conn.execute("SELECT * FROM applications WHERE id = ?", (self.app_id,)).fetchone()
        conn.close()
        if row is None:
            await interaction.followup.send("找不到此申請。", ephemeral=True)
            return
        user = await bot.fetch_user(self.user_id)
        handler = ApplyModal()
        handler.name.value = row["name"]
        handler.from_server.value = row["from_server"]
        handler.reason.value = row["reason"]
        handler.agree.value = row["agree"]
        channel = await bot.get_review_channel(interaction.guild.id)
        nation_name = None
        if row["target_nation_guild_id"]:
            nrow = db.get_nation_by_guild(row["target_nation_guild_id"])
            if nrow is not None:
                nation_name = nrow["name"]
        await handler.finalize_approval(
            user, self.app_id, channel, None, "申訴通過", auto=False,
            nation_name=nation_name, nation_guild_id=row["target_nation_guild_id"],
        )
        db.update_application(self.app_id, status="申訴通過(已核可)")
        db.set_appeal(self.app_id, interaction.channel.id if interaction.channel else None, "granted")
        await interaction.followup.send(f"✅ 申訴通過,已核可 {user.mention} 的申請(#{self.app_id})。")
        await bot.safe_dm(user, "🎉 您的申訴已通過,入境許可證已私訊給您!")
        for child in self.children:
            child.disabled = True
        try:
            await interaction.message.edit(view=self)
        except discord.HTTPException:
            pass

    async def deny_cb(self, interaction: discord.Interaction):
        await interaction.response.defer()
        user = await bot.fetch_user(self.user_id)
        db.update_application(self.app_id, status="申訴維持拒絕")
        db.set_appeal(self.app_id, interaction.channel.id if interaction.channel else None, "denied")
        await bot.safe_dm(user, "🚫 您的申訴未通過,維持原拒絕決定。請冷卻期後再重新填寫入境申請。")
        await interaction.followup.send("🚫 已維持拒絕。此申訴頻道將於 60 秒後刪除。")

        async def _delete_later(ch):
            await asyncio.sleep(60)
            try:
                await ch.delete(reason="申訴維持拒絕")
            except (discord.Forbidden, discord.NotFound, discord.HTTPException):
                pass

        if interaction.channel is not None:
            bot.loop.create_task(_delete_later(interaction.channel))


class ApplyPanel(discord.ui.View):
    """釘選面板上的「填寫入境申請」按鈕(持久化 View)"""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="填寫入境申請",
        style=discord.ButtonStyle.primary,
        emoji="🛬",
        custom_id="customs_apply_button",
    )
    async def open_form(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(ApplyModal())


async def log_to_channel(guild, message):
    """把事件寫到海關伺服器的紀錄頻道"""
    if guild is None:
        return
    channel_id = db.get_setting(guild.id, "log_channel")
    if not channel_id:
        return
    channel = bot.get_channel(int(channel_id))
    if channel is None:
        try:
            channel = await bot.fetch_channel(int(channel_id))
        except discord.HTTPException:
            return
    try:
        await channel.send(message)
    except discord.HTTPException:
        pass


def require_admin():
    async def predicate(interaction: discord.Interaction) -> bool:
        perms = interaction.user.guild_permissions
        if perms is None or not (perms.administrator or perms.manage_guild):
            await interaction.response.send_message("此指令僅限管理員使用。", ephemeral=True)
            return False
        return True

    return app_commands.check(predicate)


@bot.tree.command(name="申請表單", description="在目前頻道張貼入境申請面板(含「填寫入境申請」按鈕,建議釘選)")
@require_admin()
async def 申請表單(interaction: discord.Interaction):
    embed = discord.Embed(
        title="🛬 入境申請",
        description="想要入境嗎?點擊下方按鈕填寫申請表,並填寫想入境的國家。\n提交後:AI 審核 → 自動或人工核可 → 私訊入境許可證圖片 → 取得「已入境」與「已認證遊客」身分組(期限 30 天),並收到所選國家的一次性入境連結(僅可使用一次,請勿轉讓)。\n主伺服器成員免申請:加入海關伺服器即自動入境。",
        color=discord.Color.blurple(),
    )
    db.set_setting(interaction.guild.id, "form_panel_channel", interaction.channel.id)
    await interaction.response.send_message(embed=embed, view=ApplyPanel())


@bot.tree.command(name="表單設定", description="設定申請表的審核頻道(AI 自動審核與人工審核結果會貼在這裡)")
@app_commands.describe(review_channel="審核頻道(管理員專用)")
@require_admin()
async def 表單設定(interaction: discord.Interaction, review_channel: discord.TextChannel):
    db.set_setting(interaction.guild.id, "review_channel", review_channel.id)
    db.set_setting(interaction.guild.id, "customs_guild_id", interaction.guild.id)
    await interaction.response.send_message(
        f"✅ 審核頻道已設為 {review_channel.mention}。", ephemeral=True
    )


@bot.tree.command(name="查證", description="以證書編號查詢入境許可證狀態(姓名、到期日、是否撤銷)")
@app_commands.describe(serial="證書編號,例如 WN-ABC123")
@require_admin()
async def 查證(interaction: discord.Interaction, serial: str):
    cert = db.get_certificate(serial.strip())
    if cert is None:
        await interaction.response.send_message("查無此證書編號。", ephemeral=True)
        return
    status = "已撤銷" if cert["revoked"] else "有效"
    color = discord.Color.red() if cert["revoked"] else discord.Color.green()
    embed = discord.Embed(title="🔎 查證結果", color=color)
    embed.add_field(name="證書編號", value=cert["serial"], inline=True)
    embed.add_field(name="持有人", value=f"<@{cert['user_id']}>", inline=True)
    embed.add_field(name="姓名", value=cert["name"], inline=True)
    embed.add_field(name="核發日期", value=cert["issued_at"], inline=True)
    embed.add_field(name="到期日", value=cert["expires_at"], inline=True)
    embed.add_field(name="狀態", value=status, inline=True)
    await interaction.response.send_message(embed=embed)


@bot.tree.command(name="撤銷", description="撤銷一張入境許可證:移除身分組並標記為撤銷")
@app_commands.describe(serial="要撤銷的證書編號,例如 WN-ABC123")
@require_admin()
async def 撤銷(interaction: discord.Interaction, serial: str):
    cert = db.get_certificate(serial.strip())
    if cert is None:
        await interaction.response.send_message("查無此證書編號。", ephemeral=True)
        return
    if cert["revoked"]:
        await interaction.response.send_message("此證書早已撤銷。", ephemeral=True)
        return
    db.revoke_certificate(serial.strip())
    customs_id = bot.customs_guild_id()
    if customs_id:
        db.add_pending_role_assignment(cert["user_id"], customs_id, action="revoke")
        db.add_pending_role_assignment(cert["user_id"], customs_id, action="kick_main")
    user = await bot.fetch_user(int(cert["user_id"]))
    conn = db.get_conn()
    app_row = conn.execute("SELECT id FROM applications WHERE user_id = ? ORDER BY id DESC LIMIT 1", (str(cert["user_id"]),)).fetchone()
    conn.close()
    await open_appeal(user, app_row["id"] if app_row else 0, f"入境許可證({cert['serial']})已被海關撤銷", interaction.guild)
    dm_ok = await bot.safe_dm(
        user,
        f"🚫 您的入境許可證({cert['serial']})已被撤銷,身分組將被移除。您日後可重新填寫入境申請表再次申請入境。",
    )
    await log_to_channel(
        interaction.guild,
        f"🚫 管理員已撤銷證書 {cert['serial']}(申請人:{user.mention})" + ("" if dm_ok else "|⚠️ 私訊失敗"),
    )
    await interaction.response.send_message(
        f"🚫 已撤銷證書 {cert['serial']},並排定移除 {user.mention} 的身分組。"
    )


# 讓面板按鈕在機器人重啟後仍可運作
bot.add_view(ApplyPanel())


async def run_customs_ai_debate(guild, channel, applicant_name, reason_text, verdict_text):
    try:
        import random
        from google import genai
        keys = [k.strip() for k in os.getenv("CUSTOMS_GEMINI_KEYS", "").split(",") if k.strip()]
        if not keys:
            return
        client = genai.Client(api_key=random.choice(keys))
        bot4_id = 1534583260837974117
        logs = [f"【審查案件】旅客：{applicant_name}｜海關裁定：{verdict_text}｜事由：{reason_text}"]
        prompts = [
            (f"<@{bot4_id}> ", f"你是海關3，剛審完旅客「{applicant_name}」（事由：{reason_text}，結果：{verdict_text}）。用自然真人口吻（禁AI官腔）兩句話問海關4對這人有什麼看法。"),
            ("��‍♂️ **[海關4]** ", f"你是海關4，海關3剛問你對旅客「{applicant_name}」（{verdict_text}）的看法。用自然隨性真人口吻回兩句，表達你有點懷疑這案子。"),
            (f"<@{bot4_id}> ", "現在剩最後15秒！你是海關3，覺得海關4太菜太囉嗦，用老同事互相吐槽互嗆的語氣嗆他兩句，絕不能像AI！"),
            ("��‍♂️ **[海關4]** ", "你是海關4，被海關3嗆了！立刻用不服氣、幽默互嗆的語氣回嘴兩句（嫌他眼花或太隨便）！"),
        ]
        waits = [15, 30, 10, 5]
        for (prefix, prm), w in zip(prompts, waits):
            res = await asyncio.to_thread(client.models.generate_content, model="gemini-2.5-flash", contents=prm)
            line = res.text.strip()[:180]
            await channel.send(prefix + line)
            logs.append(f"{prefix}{line}")
            await asyncio.sleep(w)
        await channel.send("⏱️ **60 秒審查討論結束，本案紀錄已封存並移送「海關歷史館」。**")
        hch = discord.utils.get(guild.text_channels, name="海關歷史館")
        if hch is None:
            sr = discord.utils.get(guild.roles, name="海關人員")
            ow = {guild.default_role: discord.PermissionOverwrite(view_channel=False), guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True)}
            if sr:
                ow[sr] = discord.PermissionOverwrite(view_channel=True, send_messages=False)
            hch = await guild.create_text_channel("海關歷史館", overwrites=ow, reason="建立海關歷史館")
        await hch.send(embed=discord.Embed(title=f"�� 海關審查歷史檔案｜{applicant_name}", description="\n\n".join(logs)[:3900], color=discord.Color.gold()))
    except Exception as e:
        logger.warning("雙AI辯論異常: %s", e)


if __name__ == "__main__":
    bot.run(TOKEN)
