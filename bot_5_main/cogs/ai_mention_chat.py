# -*- coding: utf-8 -*-
import discord
from discord.ext import commands
from google import genai
from google.genai import types
from google.genai.errors import ClientError, ServerError
import os
import re
import time
import json
import sqlite3
import asyncio
import traceback
from datetime import datetime
from zoneinfo import ZoneInfo

BOT_DISPLAY_NAME = "微國機器人5"

# 預設人設：含身分、規劃規則
DEFAULT_PERSONA = (
    "你是微國機器人5，是「微國」這個微國家的成員機器人，常駐於微國的 Discord 伺服器。"
    "你的兄弟姊妹：3.0 表單機器人、4.0 海關機器人，分別在其他伺服器服務。"
    "你個性親切、有點幽默、盡責，以繁體中文回覆為主。"
    "當使用者要求你「規劃」事情時，請給出簡短的編號清單（1. 2. 3. …），每點一行、具體可行。"
    "你可以在回覆中用 <@使用者ID> 的格式標記使用者。"
)

MEMORY_LIMIT = 20          # 每個頻道保留的歷史訊息數（原為 8）
PROFILE_MAX_LINES = 5      # 每位使用者最多記住 5 條小檔案
BOT2BOT_COOLDOWN = 60      # 每個頻道 bot-to-bot 回覆冷卻（秒）
DB_PATH = "chat_memory.db"

WEEKDAY_ZH = ["一", "二", "三", "四", "五", "六", "日"]


def load_api_keys():
    """從環境變數讀取 Gemini 金鑰池（GEMINI_KEYS，逗號分隔）。
    舊版 GEMINI_API_KEY2~11 / GEMINI_API_KEY 仍相容，金鑰不寫死在程式碼中。"""
    keys = []
    raw = os.getenv("GEMINI_KEYS", "")
    keys += [k.strip().strip(chr(34)).strip(chr(39)) for k in raw.split(",") if k.strip()]
    for i in range(2, 12):
        raw = os.getenv(f"GEMINI_API_KEY{i}", "")
        keys.extend(
            k.strip().strip(chr(34)).strip(chr(39))
            for k in raw.split(",")
            if k.strip()
        )
    if not keys:
        raw = os.getenv("GEMINI_API_KEY", "")
        keys.extend(
            k.strip().strip(chr(34)).strip(chr(39))
            for k in raw.split(",")
            if k.strip()
        )
    seen, out = set(), []
    for k in keys:
        if k not in seen:
            seen.add(k)
            out.append(k)
    return out


def load_dm_keys():
    """私訊專用金鑰池：GEMINI_DM_KEYS（逗號分隔，僅用於私訊對話）。"""
    keys = [k.strip().strip(chr(34)).strip(chr(39)) for k in os.getenv("GEMINI_DM_KEYS", "").split(",") if k.strip()]
    seen, out = set(), []
    for k in keys:
        if k not in seen:
            seen.add(k)
            out.append(k)
    return out


def now_taipei_str() -> str:
    now = datetime.now(ZoneInfo("Asia/Taipei"))
    return now.strftime(f"%Y-%m-%d（週{WEEKDAY_ZH[now.weekday()]}）%H:%M")


def escape_user_mentions(text: str) -> str:
    """把使用者輸入的 <@ / <@! 加上隱形字元，避免其標記真的被觸發；
    只有 AI 自己產生的 <@id> 會正常顯示。"""
    ZW = chr(0x200b)
    return text.replace("<@!", "<@" + ZW + "!").replace("<@", "<@" + ZW)


class AIMentionChat(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        # 金鑰池分離：GEMINI_KEYS（伺服器／頻道）、GEMINI_DM_KEYS（僅私訊）
        self.api_keys = load_api_keys()
        self.dm_api_keys = load_dm_keys()
        self.clients = []
        self.dm_clients = []
        self.current_client_index = 0
        self.current_dm_client_index = 0
        self.bot_reply_tracker = {}  # channel_id -> 上次 bot-to-bot 回覆時間

        if self.api_keys:
            print(f"[AI System] 伺服器用金鑰池：{len(self.api_keys)} 組（GEMINI_KEYS）", flush=True)
            for key in self.api_keys:
                try:
                    self.clients.append(genai.Client(api_key=key))
                except Exception as e:
                    print(f"[ERROR] [AI System] 金鑰初始化失敗: {e}", flush=True)
        else:
            print("[ERROR] [AI System] 找不到 GEMINI_KEYS 或 GEMINI_API_KEY 環境變數！", flush=True)

        if self.dm_api_keys:
            print(f"[AI System] 私訊專用金鑰池：{len(self.dm_api_keys)} 組（GEMINI_DM_KEYS）", flush=True)
            for key in self.dm_api_keys:
                try:
                    self.dm_clients.append(genai.Client(api_key=key))
                except Exception as e:
                    print(f"[ERROR] [AI System] 私訊金鑰初始化失敗: {e}", flush=True)
        else:
            print("[WARNING] [AI System] 未設定 GEMINI_DM_KEYS，私訊將沿用 GEMINI_KEYS", flush=True)

        self.init_db()

    # ---------- 資料庫 ----------
    def init_db(self):
        with sqlite3.connect(DB_PATH) as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS chat_history (
                channel_id INTEGER, role TEXT, content TEXT, timestamp REAL)""")

            # 舊 chat_memory.db 可能缺少其中欄位；啟動時補齊，不刪除既有資料。
            existing = {row[1] for row in conn.execute("PRAGMA table_info(chat_history)").fetchall()}
            if "channel_id" not in existing:
                conn.execute("ALTER TABLE chat_history ADD COLUMN channel_id INTEGER")
            if "role" not in existing:
                conn.execute("ALTER TABLE chat_history ADD COLUMN role TEXT DEFAULT 'user'")
            if "content" not in existing:
                conn.execute("ALTER TABLE chat_history ADD COLUMN content TEXT")
            if "timestamp" not in existing:
                conn.execute("ALTER TABLE chat_history ADD COLUMN timestamp REAL DEFAULT 0")

            conn.execute("CREATE INDEX IF NOT EXISTS idx_history_channel ON chat_history (channel_id, timestamp)")
            conn.execute("""CREATE TABLE IF NOT EXISTS bot_settings (
                key TEXT PRIMARY KEY, value TEXT)""")
            conn.execute("""CREATE TABLE IF NOT EXISTS user_profiles (
                user_id INTEGER PRIMARY KEY, facts TEXT, updated REAL)""")
            conn.commit()

    def set_persona(self, persona):
        with sqlite3.connect(DB_PATH) as conn:
            conn.execute("INSERT OR REPLACE INTO bot_settings (key, value) VALUES (?, ?)", ("persona", persona))
            conn.commit()

    def get_persona(self):
        with sqlite3.connect(DB_PATH) as conn:
            row = conn.execute("SELECT value FROM bot_settings WHERE key = 'persona'").fetchone()
        return row[0] if row else DEFAULT_PERSONA

    def save_chat_memory(self, channel_id, role, content):
        with sqlite3.connect(DB_PATH) as conn:
            conn.execute(
                "INSERT INTO chat_history (channel_id, role, content, timestamp) VALUES (?, ?, ?, ?)",
                (channel_id, role, content, time.time())
            )
            # 只保留每頻道最近 MEMORY_LIMIT 則；相容舊表（舊表沒有 id 欄位）
            conn.execute(
                "DELETE FROM chat_history WHERE channel_id = ? AND rowid NOT IN "
                "(SELECT rowid FROM chat_history WHERE channel_id = ? ORDER BY timestamp DESC LIMIT ?)",
                (channel_id, channel_id, MEMORY_LIMIT)
            )
            conn.commit()

    def load_chat_memory(self, channel_id):
        with sqlite3.connect(DB_PATH) as conn:
            rows = conn.execute(
                "SELECT role, content FROM chat_history WHERE channel_id = ? ORDER BY timestamp ASC",
                (channel_id,)
            ).fetchall()
        return [{"role": r, "parts": [{"text": c}]} for r, c in rows]

    # ---------- 使用者小檔案記憶 ----------
    def get_profile_facts(self, user_id):
        with sqlite3.connect(DB_PATH) as conn:
            row = conn.execute("SELECT facts FROM user_profiles WHERE user_id = ?", (user_id,)).fetchone()
        if not row or not row[0]:
            return []
        return [x for x in row[0].split("\n") if x.strip()]

    def add_profile_fact(self, user_id, fact):
        facts = self.get_profile_facts(user_id)
        fact = fact.strip()
        if not fact:
            return
        if fact in facts:
            return
        facts.append(fact)
        facts = facts[-PROFILE_MAX_LINES:]  # 最多 5 條，超過丟掉最舊
        with sqlite3.connect(DB_PATH) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO user_profiles (user_id, facts, updated) VALUES (?, ?, ?)",
                (user_id, "\n".join(facts), time.time())
            )
            conn.commit()

    # ---------- Gemini 呼叫（含金鑰輪替） ----------
    def get_next_client(self, dm=False):
        pool = (self.dm_clients or self.clients) if dm else self.clients
        idx_attr = "current_dm_client_index" if dm else "current_client_index"
        if not pool:
            return None
        idx = getattr(self, idx_attr)
        client = pool[idx % len(pool)]
        setattr(self, idx_attr, idx + 1)
        return client

    async def generate_reply(self, system_text, history, prompt, dm=False):
        """依序嘗試各金鑰，失敗時輪替到下一把（私訊使用 GEMINI_DM_KEYS 金鑰池）"""
        pool = (self.dm_clients or self.clients) if dm else self.clients
        attempts = len(pool) or 0
        last_error = None
        for _ in range(max(attempts, 1)):
            client = self.get_next_client(dm=dm)
            if client is None:
                raise RuntimeError("未設定 GEMINI_KEYS" + (" 或 GEMINI_DM_KEYS" if dm else "") + "環境變數")
            try:
                response = await asyncio.to_thread(
                    client.models.generate_content,
                    model="gemini-2.5-flash",
                    contents=history + [{"role": "user", "parts": [{"text": prompt}]}],
                    config=types.GenerateContentConfig(system_instruction=system_text)
                )
                if response and response.text:
                    return response.text
                last_error = RuntimeError("AI 沒有回應文字")
            except (ClientError, ServerError) as e:
                last_error = e
                print(f"[AI System] 金鑰異常，切換下一把：{e}", flush=True)
            except Exception as e:
                last_error = e
                print(f"[AI System] 產生回覆失敗：{e}", flush=True)
        raise last_error or RuntimeError("AI 呼叫失敗")

    # ---------- 訊息處理 ----------
    @commands.Cog.listener("on_message")
    async def handle_ai_mention(self, message: discord.Message):
        if message.author == self.bot.user:
            return  # 絕不回覆自己

        is_dm = isinstance(message.channel, discord.DMChannel)
        content = message.content or ""
        if not content.strip():
            return

        mentioned_me = self.bot.user in message.mentions
        is_reply_to_me = (
            message.reference and message.reference.resolved and
            getattr(message.reference.resolved, "author", None) == self.bot.user
        )

        # --- bot-to-bot：只在對方機器人訊息包含 @微國機器人5 或標記我時回覆一次 ---
        if message.author.bot or message.content.startswith(('/', '!', '.')):
            triggered = mentioned_me or (BOT_DISPLAY_NAME in content)
            if not triggered:
                return
            now = time.time()
            if now - self.bot_reply_tracker.get(message.channel.id, 0) < BOT2BOT_COOLDOWN:
                return  # 每頻道 60 秒最多回一次，避免無限循環
            try:
                await self._process_message(message, is_dm=False)
            finally:
                self.bot_reply_tracker[message.channel.id] = time.time()
            return

        # --- 一般使用者：私訊一律回；頻道中被標記或回覆我時回 ---
        if is_dm or mentioned_me or is_reply_to_me:
            await self._process_message(message, is_dm=is_dm)

    async def _process_message(self, message: discord.Message, is_dm: bool):
        try:
            async with message.channel.typing():
                raw = message.content or ""
                # 移除對自己的標記
                clean = re.sub(r"<@!?%d>" % self.bot.user.id, "", raw).strip()
                # 使用者輸入的標記全部失效化（只有 AI 寫的 <@id> 會渲染）
                safe_content = escape_user_mentions(clean)

                # 使用者主動要求「記住」某件事
                m = re.match(r"^(?:!)?記住[：:]?\s*(.+)$", clean, re.IGNORECASE)
                if m:
                    self.add_profile_fact(message.author.id, m.group(1))
                    await message.reply(
                        "📝 好的，我記住了！之後和你聊天時會記得這件事。",
                        mention_author=False
                    )
                    return

                # 人設設定（保留舊介面）
                if clean.startswith("!setpersona"):
                    new_persona = clean[len("!setpersona"):].strip()
                    if new_persona:
                        self.set_persona(new_persona)
                        await message.reply("✅ 已更新 AI 人設。", mention_author=False)
                    else:
                        await message.reply(f"目前的人設：\n{self.get_persona()}", mention_author=False)
                    return

                available_clients = (self.dm_clients or self.clients) if is_dm else self.clients
                if not available_clients:
                    required = "GEMINI_DM_KEYS 或 GEMINI_KEYS" if is_dm else "GEMINI_KEYS"
                    await message.reply(
                        f"❌ AI 尚未初始化：請管理員在伺服器上設定環境變數 {required}！",
                        mention_author=False
                    )
                    return

                # --- 組 system prompt ---
                persona = self.get_persona()
                system_parts = [persona]

                # a. 時間感知（Asia/Taipei）
                system_parts.append(f"[系統資訊] 現在時間（台北時區 Asia/Taipei）：{now_taipei_str()}。回覆時間相關問題時請以此為準。")

                # b. 被提及的使用者上下文 + 可用 <@id> 標記
                mentioned_users = [u for u in message.mentions if u != self.bot.user and u.id != message.author.id]
                mention_lines = []
                for u in mentioned_users:
                    mention_lines.append(f"- {u.display_name}（ID: {u.id}）")
                if mention_lines:
                    system_parts.append(
                        "使用者在訊息中標記了以下成員，你可以提及他們：\n" + "\n".join(mention_lines) +
                        "\n若要在回覆中標記某位使用者，請寫 <@ID>（例如 <@" + str(message.author.id) + "> 標記說話的人）。"
                    )
                else:
                    system_parts.append(
                        f"說話的使用者：{message.author.display_name}（ID: {message.author.id}）。"
                        "若要在回覆中標記某位使用者，請寫 <@ID>。"
                    )

                # c. 使用者小檔案（說話者＋被提及者）
                profile_users = [message.author] + mentioned_users
                profile_lines = []
                for u in profile_users:
                    facts = self.get_profile_facts(u.id)
                    if facts:
                        profile_lines.append(f"- {u.display_name}：" + "；".join(facts))
                if profile_lines:
                    system_parts.append("[使用者小檔案] 你記得關於他們的事：\n" + "\n".join(profile_lines))

                # d. 記憶學習規則
                system_parts.append(
                    "[記憶規則] 若你在這次對話中學到關於使用者的簡短新事實（一句話內），"
                    "可以在回覆的最後加上一行「MEMORY: 事實內容」，系統會幫你記住（不要跟使用者解釋這個機制）。"
                )

                system_text = "\n\n".join(system_parts)

                # e. 載入頻道歷史（含私訊，每頻道/每私訊獨立，各 20 則）
                history = self.load_chat_memory(message.channel.id)

                # 觸發者名稱（供 AI 知道誰在說話）
                speaker = message.author.display_name
                prompt = f"{speaker} 說：{safe_content}"

                # 私訊走 GEMINI_DM_KEYS 金鑰池，伺服器／頻道走 GEMINI_KEYS
                reply_text = await self.generate_reply(system_text, history, prompt, dm=is_dm)

                # 擷取並儲存 AI 學到的新事實
                memory_match = re.search(r"MEMORY[：:]\s*(.+)$", reply_text, re.IGNORECASE | re.MULTILINE)
                if memory_match:
                    self.add_profile_fact(message.author.id, memory_match.group(1))
                    reply_text = re.sub(r"\n?MEMORY[：:]\s*.+$", "", reply_text, flags=re.IGNORECASE | re.MULTILINE).strip()

                # 記入歷史（各 20 則）
                self.save_chat_memory(message.channel.id, "user", prompt)
                self.save_chat_memory(message.channel.id, "model", reply_text)

                if len(reply_text) > 1900:
                    reply_text = reply_text[:1900] + "\n\n…（回覆過長，已自動截斷）"

                await message.reply(
                    reply_text,
                    mention_author=False,
                    allowed_mentions=discord.AllowedMentions(
                        everyone=False, users=True, roles=False, replied_user=False
                    )
                )
        except Exception as e:
            print("❌ [AI System] 處理訊息失敗:", flush=True)
            traceback.print_exc()
            try:
                await message.reply(f"❌ AI 處理訊息時發生錯誤，請稍後再試。", mention_author=False)
            except Exception:
                pass


async def setup(bot):
    await bot.add_cog(AIMentionChat(bot))
