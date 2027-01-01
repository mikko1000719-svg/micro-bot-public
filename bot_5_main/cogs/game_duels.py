# -*- coding: utf-8 -*-
"""雙人對戰小遊戲集合。

取代原本壞掉的 game_*.py（文字被截斷，遊戲無法正常結束）。
指令名稱、說明與原本相同，例如 /play_dice、/play_rps、/play_tictactoe …

遊戲類型：
- 點數對決：雙方各按一次按鈕，比點數（骰子、卡牌、轉盤、抽籤、扭蛋 …）
- 陷阱輪流：輪流行動，踩中陷阱的人輸（氣球、鬼牌、戳箱子、幸運草、輪盤）
- 其他：猜拳、擲硬幣、保險箱、猜數字、反應速度、井字棋
"""
import asyncio
import random

import discord
from discord import app_commands
from discord.ext import commands

DRAW_TEXT = "🤝 **平手！**"


def _guard(interaction: discord.Interaction, opponent: discord.Member):
    """回傳錯誤訊息（不能對戰時），可以對戰則回傳 None。"""
    if False:
        pass
    if opponent.id == interaction.user.id:
        return "❌ 不能和自己對戰！"
    return None


class DuelView(discord.ui.View):
    """雙人對戰的共同基底：只允許兩位玩家操作，逾時自動結束。"""

    def __init__(self, p1: discord.Member, p2: discord.Member, timeout: float = 180):
        super().__init__(timeout=timeout)
        self.p1 = p1
        self.p2 = p2
        self.message = None
        self.finished = False

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id not in (self.p1.id, self.p2.id):
            await interaction.response.send_message("❌ 你不是這場對戰的玩家！", ephemeral=True)
            return False
        return True

    def other(self, user) -> discord.Member:
        return self.p2 if user.id == self.p1.id else self.p1

    def end(self):
        self.finished = True
        for child in self.children:
            child.disabled = True
        self.stop()

    async def on_timeout(self):
        if self.finished:
            return
        self.end()
        if self.message is not None:
            try:
                await self.message.edit(content=f"{self.message.content}\n\n⌛ 對戰逾時，已自動結束。", view=self)
            except discord.HTTPException:
                pass


# ---------------------------------------------------------------------------
# 1. 點數對決
# ---------------------------------------------------------------------------
def _roll_card():
    v = random.randint(1, 13)
    label = {1: "A", 11: "J", 12: "Q", 13: "K"}.get(v, str(v))
    return f"🃏 **{label}**（{v} 點）", v


def _roll_range(lo, hi, unit="點"):
    def roll():
        v = random.randint(lo, hi)
        return f"**{v}** {unit}", v
    return roll


def _roll_step(lo, hi, step):
    def roll():
        v = random.randrange(lo, hi + 1, step)
        return f"**{v}** 點", v
    return roll


def _roll_lottery():
    v = random.randint(0, 9999)
    return f"🎟️ **{v:04d}**", v


def _roll_weighted(table):
    """table: [(顯示名稱, 分數, 權重), ...]"""
    def roll():
        name, score, _ = random.choices(table, weights=[t[2] for t in table], k=1)[0]
        return f"**{name}**", score
    return roll


SCORE_GAMES = [
    # (指令名稱, 說明, 標題, 表情, 按鈕文字, 抽取函式)
    ("play_cardduel", "與對手各抽一張卡比點數（1-13），點數大的獲勝", "卡牌對決", "🃏", "🃏 抽卡", _roll_card),
    ("play_dice", "與對手各擲骰子（1-100），點數大的獲勝", "擲骰子", "🎲", "🎲 擲骰子 (1-100)", _roll_range(1, 100)),
    ("play_dicerps", "與對手各擲骰子（1-50），點數大的獲勝", "骰子對決", "🎲", "🎲 擲骰子 (1-50)", _roll_range(1, 50)),
    ("play_destinywheel", "與對手轉命運輪盤比點數（1-1000），點數高的獲勝", "命運輪盤", "🔮", "🔮 轉動命運輪盤", _roll_range(1, 1000)),
    ("play_fortune", "與對手比運氣值（1-100），分數高的獲勝", "運氣大比拼", "🍀", "🍀 測運氣", _roll_range(1, 100, "運氣值")),
    ("play_lottery", "與對手各抽一組四位數號碼，數字大的獲勝", "樂透對決", "🎟️", "🎟️ 抽號碼", _roll_lottery),
    ("play_numberwar", "與對手各抽一個數字（1-100），數字大的獲勝", "數字大戰", "🔢", "🔢 抽數字", _roll_range(1, 100, "")),
    ("play_superwheel", "與對手轉超級轉盤比點數（50-500），點數高的獲勝", "超級轉盤", "⭐", "⭐ 轉超級轉盤", _roll_range(50, 500)),
    ("play_wheel", "與對手轉輪盤比點數（10-100），點數高的獲勝", "輪盤對決", "🎡", "🎡 轉輪盤", _roll_step(10, 100, 10)),
    ("play_draw", "與對手各抽一支籤，籤等級高的獲勝", "抽籤對決", "🎋", "🎋 抽籤",
     _roll_weighted([("大吉", 6, 5), ("中吉", 5, 15), ("小吉", 4, 25), ("吉", 3, 25), ("末吉", 2, 20), ("凶", 1, 10)])),
    ("play_gacha", "與對手各抽一張卡（N/R/SR/SSR），稀有度高的獲勝", "扭蛋對決", "🎰", "🎰 抽卡",
     _roll_weighted([("N", 1, 60), ("R", 2, 25), ("SR", 3, 12), ("SSR", 4, 3)])),
    ("play_custom", "簡單對戰：雙方按下按鈕後比隨機點數（1-10）", "簡單對戰", "🎮", "🎮 抽點數 (1-10)", _roll_range(1, 10)),
]


class ScoreDuelView(DuelView):
    def __init__(self, p1, p2, title, emoji, button_label, roll):
        super().__init__(p1, p2)
        self.title = title
        self.emoji = emoji
        self.roll = roll
        self.results = {}
        button = discord.ui.Button(label=button_label, style=discord.ButtonStyle.primary)
        button.callback = self.on_press
        self.add_item(button)

    async def on_press(self, interaction: discord.Interaction):
        uid = interaction.user.id
        if uid in self.results:
            await interaction.response.send_message("❌ 你已經抽過了，請等對手！", ephemeral=True)
            return
        text, score = self.roll()
        self.results[uid] = (text, score)

        if len(self.results) < 2 and self.p2.bot:
            ai_text, ai_score = self.roll()
            self.results[self.p2.id] = (ai_text, ai_score)
        if len(self.results) < 2 and self.p2.bot:
            self.results[self.p2.id] = self.roll()
        if len(self.results) < 2:
            await interaction.response.send_message(f"✅ 你抽到：{text}\n等待對手中…", ephemeral=True)
            return

        t1, s1 = self.results[self.p1.id]
        t2, s2 = self.results[self.p2.id]
        lines = [
            f"{self.emoji} **{self.title}結果**",
            f"{self.p1.mention}：{t1}",
            f"{self.p2.mention}：{t2}",
            "",
        ]
        if s1 > s2:
            lines.append(f"🎉 恭喜 {self.p1.mention} 獲勝！")
        elif s2 > s1:
            lines.append(f"🎉 恭喜 {self.p2.mention} 獲勝！")
        else:
            lines.append(DRAW_TEXT)
        self.end()
        await interaction.response.edit_message(content="\n".join(lines), view=self)


# ---------------------------------------------------------------------------
# 2. 陷阱輪流（踩中陷阱的人輸）
# ---------------------------------------------------------------------------
TRAP_GAMES = [
    # (指令名稱, 說明, 標題, 按鈕文字, 格數, 安全時的訊息, 踩中陷阱的訊息)
    ("play_balloon", "與對手輪流戳氣球，戳爆的人輸的對戰小遊戲", "🎈 戳氣球", "🎈 戳氣球", 10, "氣球還沒爆", "💥 **砰！** 氣球爆了！"),
    ("play_ghostcard", "與對手輪流抽卡，抽到鬼牌的人輸的對戰小遊戲", "👻 鬼牌", "🃏 抽牌", 8, "抽到安全牌", "👻 **抽到鬼牌了！**"),
    ("play_poke", "與對手輪流戳箱子，戳中陷阱的人輸的對戰小遊戲", "📦 戳箱子", "📦 戳箱子", 6, "箱子是空的", "💣 **戳中陷阱了！**"),
    ("play_lucky", "與對手輪流摘幸運草（1~5），踩中陷阱的人輸", "🍀 幸運草", "🍀 摘幸運草", 5, "摘到幸運草", "☠️ **踩中陷阱了！**"),
    ("play_roulette", "俄羅斯輪盤：與對手輪流扣板機，中彈的人輸", "🔫 俄羅斯輪盤", "🔫 扣板機", 6, "喀…是空包彈", "💥 **砰！中彈了！**"),
]


class TrapView(DuelView):
    def __init__(self, p1, p2, title, button_label, slots, safe_text, lose_text):
        super().__init__(p1, p2)
        self.title = title
        self.slots = slots
        self.safe_text = safe_text
        self.lose_text = lose_text
        self.trap_at = random.randint(1, slots)
        self.step = 0
        self.current = p1
        button = discord.ui.Button(label=button_label, style=discord.ButtonStyle.danger)
        button.callback = self.on_press
        self.add_item(button)

    def header(self) -> str:
        return (f"**{self.title}**\n{self.p1.mention} VS {self.p2.mention}\n"
                f"已進行 {self.step}/{self.slots} 次\n")

    async def on_press(self, interaction: discord.Interaction):
        if interaction.user.id != self.current.id:
            await interaction.response.send_message("❌ 還沒輪到你！", ephemeral=True)
            return
        self.step += 1
        if self.step == self.trap_at:
            winner = self.other(self.current)
            self.end()
            msg = (f"{self.header()}\n{self.lose_text}\n"
                   f"💀 {self.current.mention} 輸了！\n🎉 恭喜 {winner.mention} 獲勝！")
            await interaction.response.edit_message(content=msg, view=self)
            return
        previous = self.current
        self.current = self.other(self.current)
        msg = (f"{self.header()}\n✅ {previous.mention}：{self.safe_text}！\n"
               f"👉 輪到 {self.current.mention}")
        await interaction.response.edit_message(content=msg, view=self)


# ---------------------------------------------------------------------------
# 3. 猜拳 / 擲硬幣 / 隨機猜拳
# ---------------------------------------------------------------------------
RPS_BEATS = {"剪刀": "布", "石頭": "剪刀", "布": "石頭"}
RPS_ICON = {"剪刀": "✂️", "石頭": "🪨", "布": "📄"}


def _rps_result(view, c1, c2, header):
    lines = [
        header,
        f"{view.p1.mention}：{RPS_ICON[c1]} {c1}",
        f"{view.p2.mention}：{RPS_ICON[c2]} {c2}",
        "",
    ]
    if c1 == c2:
        lines.append(DRAW_TEXT)
    elif RPS_BEATS[c1] == c2:
        lines.append(f"🎉 恭喜 {view.p1.mention} 獲勝！")
    else:
        lines.append(f"🎉 恭喜 {view.p2.mention} 獲勝！")
    return "\n".join(lines)


class RPSView(DuelView):
    def __init__(self, p1, p2):
        super().__init__(p1, p2)
        self.choices = {}
        for name in ("剪刀", "石頭", "布"):
            button = discord.ui.Button(label=f"{RPS_ICON[name]} {name}", style=discord.ButtonStyle.primary)
            button.callback = self._make_callback(name)
            self.add_item(button)

    def _make_callback(self, name):
        async def callback(interaction: discord.Interaction):
            if interaction.user.id in self.choices:
                await interaction.response.send_message("❌ 你已經出過拳了！", ephemeral=True)
                return
            self.choices[interaction.user.id] = name
            if len(self.choices) < 2 and self.p2.bot:
                self.choices[self.p2.id] = random.choice(["剪刀", "石頭", "布"])
            if len(self.choices) < 2 and self.p2.bot:
                self.choices[self.p2.id] = random.choice(["剪刀", "石頭", "布"])
            if len(self.choices) < 2:
                await interaction.response.send_message(f"✅ 你出了 {RPS_ICON[name]} {name}，等待對手中…", ephemeral=True)
                return
            c1, c2 = self.choices[self.p1.id], self.choices[self.p2.id]
            self.end()
            await interaction.response.edit_message(content=_rps_result(self, c1, c2, "✂️ **猜拳結果**"), view=self)
        return callback


class FistWheelView(DuelView):
    """隨機猜拳：雙方按下按鈕後，由機器人隨機幫雙方出拳。"""

    def __init__(self, p1, p2):
        super().__init__(p1, p2)
        self.ready = set()
        button = discord.ui.Button(label="🎡 轉動猜拳輪盤", style=discord.ButtonStyle.primary)
        button.callback = self.on_press
        self.add_item(button)

    async def on_press(self, interaction: discord.Interaction):
        if interaction.user.id in self.ready:
            await interaction.response.send_message("❌ 你已經按過了，請等對手！", ephemeral=True)
            return
        self.ready.add(interaction.user.id)
        if len(self.ready) < 2 and self.p2.bot:
            self.ready.add(self.p2.id)
        if len(self.ready) < 2:
            await interaction.response.send_message("✅ 已準備好，等待對手中…", ephemeral=True)
            return
        c1, c2 = random.choice(list(RPS_BEATS)), random.choice(list(RPS_BEATS))
        self.end()
        await interaction.response.edit_message(content=_rps_result(self, c1, c2, "🎡 **隨機猜拳結果**"), view=self)


class CoinFlipView(DuelView):
    def __init__(self, p1, p2):
        super().__init__(p1, p2)
        self.choices = {}
        for name in ("正面", "反面"):
            button = discord.ui.Button(label=f"🪙 {name}", style=discord.ButtonStyle.primary)
            button.callback = self._make_callback(name)
            self.add_item(button)

    def _make_callback(self, name):
        async def callback(interaction: discord.Interaction):
            if interaction.user.id in self.choices:
                await interaction.response.send_message("❌ 你已經選過了！", ephemeral=True)
                return
            self.choices[interaction.user.id] = name
            if len(self.choices) < 2 and self.p2.bot:
                self.choices[self.p2.id] = random.choice(["正面", "反面"])
            if len(self.choices) < 2:
                await interaction.response.send_message(f"✅ 你選了「{name}」，等待對手中…", ephemeral=True)
                return
            c1, c2 = self.choices[self.p1.id], self.choices[self.p2.id]
            result = random.choice(["正面", "反面"])
            lines = [
                f"🪙 **擲硬幣結果：{result}**",
                f"{self.p1.mention} 選了：{c1}",
                f"{self.p2.mention} 選了：{c2}",
                "",
            ]
            if c1 == c2:
                lines.append("🤝 **平手！**（雙方選了同一面）")
            elif c1 == result:
                lines.append(f"🎉 恭喜 {self.p1.mention} 猜對獲勝！")
            else:
                lines.append(f"🎉 恭喜 {self.p2.mention} 猜對獲勝！")
            self.end()
            await interaction.response.edit_message(content="\n".join(lines), view=self)
        return callback


# ---------------------------------------------------------------------------
# 4. 保險箱 / 猜數字 / 逼近數字 / 反應速度
# ---------------------------------------------------------------------------
class VaultView(DuelView):
    def __init__(self, p1, p2):
        super().__init__(p1, p2)
        self.current = p1
        self.attempts = 0
        button = discord.ui.Button(label="🔐 嘗試開鎖", style=discord.ButtonStyle.success)
        button.callback = self.on_press
        self.add_item(button)

    async def on_press(self, interaction: discord.Interaction):
        if interaction.user.id != self.current.id:
            await interaction.response.send_message("❌ 還沒輪到你！", ephemeral=True)
            return
        self.attempts += 1
        if random.random() < 0.25:
            self.end()
            msg = (f"🔓 **保險箱開啟了！**\n{self.current.mention} 在第 {self.attempts} 次成功開鎖！\n"
                   f"🎉 恭喜 {self.current.mention} 獲勝！")
            await interaction.response.edit_message(content=msg, view=self)
            return
        previous = self.current
        self.current = self.other(self.current)
        msg = (f"🔐 **保險箱**\n{self.p1.mention} VS {self.p2.mention}\n"
               f"❌ {previous.mention} 開鎖失敗（第 {self.attempts} 次）\n👉 輪到 {self.current.mention}")
        await interaction.response.edit_message(content=msg, view=self)


class GuessModal(discord.ui.Modal, title="輸入你的猜測"):
    guess = discord.ui.TextInput(label="數字", placeholder="請輸入整數", max_length=3)

    def __init__(self, view: "PasswordView"):
        super().__init__()
        self.game = view
        self.guess.label = f"請輸入 {view.lo} ~ {view.hi} 的數字"

    async def on_submit(self, interaction: discord.Interaction):
        game = self.game
        if game.finished or interaction.user.id != game.current.id:
            await interaction.response.send_message("❌ 現在不能猜了。", ephemeral=True)
            return
        try:
            value = int(str(self.guess.value).strip())
        except ValueError:
            await interaction.response.send_message("❌ 請輸入整數！", ephemeral=True)
            return
        if not game.lo <= value <= game.hi:
            await interaction.response.send_message(f"❌ 請輸入 {game.lo} ~ {game.hi} 之間的數字！", ephemeral=True)
            return

        if value == game.target:
            winner = game.other(game.current)
            game.end()
            msg = (f"💥 **{game.current.mention} 猜中密碼 {game.target}！**\n"
                   f"💀 {game.current.mention} 輸了！\n🎉 恭喜 {winner.mention} 獲勝！")
            await interaction.response.edit_message(content=msg, view=game)
            return

        hint = "太小了" if value < game.target else "太大了"
        if value < game.target:
            game.lo = value + 1
        else:
            game.hi = value - 1
        previous = game.current
        game.current = game.other(game.current)
        msg = (f"🔢 **猜數字**（猜中密碼的人輸）\n{previous.mention} 猜了 **{value}**：{hint}\n"
               f"📏 範圍縮小為 **{game.lo} ~ {game.hi}**\n👉 輪到 {game.current.mention}")
        await interaction.response.edit_message(content=msg, view=game)


class PasswordView(DuelView):
    def __init__(self, p1, p2):
        super().__init__(p1, p2, timeout=300)
        self.target = random.randint(1, 100)
        self.lo, self.hi = 1, 100
        self.current = p1
        button = discord.ui.Button(label="🔢 輸入猜測", style=discord.ButtonStyle.primary)
        button.callback = self.on_press
        self.add_item(button)

    async def on_press(self, interaction: discord.Interaction):
        if interaction.user.id != self.current.id:
            await interaction.response.send_message("❌ 還沒輪到你！", ephemeral=True)
            return
        await interaction.response.send_modal(GuessModal(self))


class RangeGuessView(DuelView):
    """輪流隨機抽 1-50 的數字（不重複），抽中目標數字的人輸；會提示與目標的差距。"""

    def __init__(self, p1, p2):
        super().__init__(p1, p2, timeout=300)
        self.target = random.randint(1, 50)
        self.pool = list(range(1, 51))
        random.shuffle(self.pool)
        self.current = p1
        self.round = 0
        button = discord.ui.Button(label="🎯 抽數字", style=discord.ButtonStyle.primary)
        button.callback = self.on_press
        self.add_item(button)

    async def on_press(self, interaction: discord.Interaction):
        if interaction.user.id != self.current.id:
            await interaction.response.send_message("❌ 還沒輪到你！", ephemeral=True)
            return
        self.round += 1
        number = self.pool.pop()
        if number == self.target:
            winner = self.other(self.current)
            self.end()
            msg = (f"💥 **{self.current.mention} 抽到了目標數字 {self.target}！**\n"
                   f"💀 {self.current.mention} 輸了！\n🎉 恭喜 {winner.mention} 獲勝！")
            await interaction.response.edit_message(content=msg, view=self)
            return
        gap = abs(number - self.target)
        previous = self.current
        self.current = self.other(self.current)
        msg = (f"🎯 **逼近數字**（1-50，抽中目標的人輸）\n第 {self.round} 輪：{previous.mention} 抽到 **{number}**，"
               f"與目標相差 **{gap}**\n👉 輪到 {self.current.mention}")
        await interaction.response.edit_message(content=msg, view=self)


class ReactionView(DuelView):
    def __init__(self, p1, p2):
        super().__init__(p1, p2, timeout=60)
        self.task = None
        button = discord.ui.Button(label="⏳ 請等待…", style=discord.ButtonStyle.secondary, disabled=True)
        button.callback = self.on_press
        self.button = button
        self.add_item(button)

    async def start(self):
        await asyncio.sleep(random.uniform(2, 6))
        if self.finished or self.message is None:
            return
        self.button.disabled = False
        self.button.label = "⚡ 快按！"
        self.button.style = discord.ButtonStyle.success
        try:
            await self.message.edit(content="⚡ **現在！** 快按下按鈕！", view=self)
            if self.p2.bot:
                await asyncio.sleep(0.65)
                if not self.finished:
                    self.end()
                    await self.message.edit(content=f"⚡ **{self.p2.mention}（AI）反應最快！**（0.65秒搶按成功）", view=self)
        except discord.HTTPException:
            pass

    async def on_press(self, interaction: discord.Interaction):
        if self.finished:
            await interaction.response.send_message("❌ 這局已經結束了！", ephemeral=True)
            return
        self.end()
        loser = self.other(interaction.user)
        msg = f"⚡ **{interaction.user.mention} 反應最快！**\n🎉 恭喜 {interaction.user.mention} 獲勝！\n（{loser.mention} 慢了一步）"
        await interaction.response.edit_message(content=msg, view=self)


# ---------------------------------------------------------------------------
# 5. 井字棋（三子消去法無限變體 ＋ 超級 AI）
# ---------------------------------------------------------------------------
class TicTacToeButton(discord.ui.Button):
    def __init__(self, x: int, y: int):
        super().__init__(style=discord.ButtonStyle.secondary, label="\u200b", row=y)
        self.x, self.y = x, y

    async def callback(self, interaction: discord.Interaction):
        view: "TicTacToeView" = self.view
        if interaction.user.id != view.current.id:
            return await interaction.response.send_message("❌ 還沒輪到你！", ephemeral=True)
        view.place_piece(self.x, self.y, 1 if view.current.id == view.p1.id else 2)
        if view.check_winner() is not None:
            who = view.p1 if view.check_winner() == 1 else view.p2
            view.end()
            return await interaction.response.edit_message(content=f"�� **井字棋（三子消去法）結束！** 恭喜 {who.mention} 獲勝！", view=view)
        view.current = view.other(view.current)
        if getattr(view.current, "bot", False):
            ax, ay = view.best_ai_move()
            if ax is not None:
                view.place_piece(ax, ay, 2)
                if view.check_winner() is not None:
                    view.end()
                    return await interaction.response.edit_message(content=f"�� **井字棋（三子消去法）結束！** {view.p2.mention} 獲勝！", view=view)
                view.current = view.p1
        mark = "X" if view.current.id == view.p1.id else "O"
        await interaction.response.edit_message(content=f"�� **井字棋（三子消去法無限模式）**\n輪到 {view.current.mention}（{mark}）{view.vanish_hint()}", view=view)

class TicTacToeView(DuelView):
    def __init__(self, p1, p2):
        super().__init__(p1, p2, timeout=300)
        self.current, self.board, self.p1_q, self.p2_q = p1, [[0]*3 for _ in range(3)], [], []
        for y in range(3):
            for x in range(3): self.add_item(TicTacToeButton(x, y))

    def place_piece(self, x, y, p):
        q = self.p1_q if p == 1 else self.p2_q
        if len(q) >= 3:
            ox, oy = q.pop(0)
            self.board[oy][ox] = 0
            ob = next((c for c in self.children if isinstance(c, TicTacToeButton) and c.x == ox and c.y == oy), None)
            if ob: ob.label, ob.style, ob.disabled = "\u200b", discord.ButtonStyle.secondary, False
        q.append((x, y)); self.board[y][x] = p
        b = next((c for c in self.children if isinstance(c, TicTacToeButton) and c.x == x and c.y == y), None)
        if b: b.label, b.style, b.disabled = ("X" if p == 1 else "O"), (discord.ButtonStyle.danger if p == 1 else discord.ButtonStyle.success), True

    def vanish_hint(self):
        q = self.p1_q if self.current.id == self.p1.id else self.p2_q
        return f"\n⚠️ 下一步落下後，你最早的第 1 顆棋（第 {q[0][1]+1} 列第 {q[0][0]+1} 格）將自動消失！" if len(q) >= 3 else ""

    def best_ai_move(self):
        empties = [(x, y) for y in range(3) for x in range(3) if self.board[y][x] == 0]
        if not empties: return None, None
        def sim(x, y, p):
            bc, qc = [r[:] for r in self.board], list(self.p1_q if p == 1 else self.p2_q)
            if len(qc) >= 3: ox, oy = qc.pop(0); bc[oy][ox] = 0
            bc[y][x] = p
            return self._chk(bc) == p
        for x, y in empties:
            if sim(x, y, 2): return x, y
        for x, y in empties:
            if sim(x, y, 1): return x, y
        for cx, cy in [(1,1),(0,0),(2,2),(0,2),(2,0)]:
            if (cx, cy) in empties: return cx, cy
        return random.choice(empties)

    def _chk(self, b):
        ls = [b[0],b[1],b[2],[b[0][0],b[1][0],b[2][0]],[b[0][1],b[1][1],b[2][1]],[b[0][2],b[1][2],b[2][2]],[b[0][0],b[1][1],b[2][2]],[b[0][2],b[1][1],b[2][0]]]
        return next((l[0] for l in ls if l[0] != 0 and l[0] == l[1] == l[2]), None)
    def check_winner(self): return self._chk(self.board)
    def is_tie(self): return False

# ---------------------------------------------------------------------------
# 指令註冊
# ---------------------------------------------------------------------------
def _make_command(name, description, builder):
    """建立只有 opponent 參數的斜線指令；builder(p1, p2) 回傳 (內容, view)。"""

    async def callback(interaction: discord.Interaction, opponent: discord.Member):
        error = _guard(interaction, opponent)
        if error:
            await interaction.response.send_message(error, ephemeral=True)
            return
        content, view = builder(interaction.user, opponent)
        await interaction.response.send_message(content, view=view)
        view.message = await interaction.original_response()
        if isinstance(view, ReactionView):
            view.task = asyncio.create_task(view.start())

    callback.__name__ = name
    app_commands.describe(opponent="要挑戰的對手")(callback)
    app_commands.guild_only(callback)
    return app_commands.Command(name=name, description=description, callback=callback)


def _versus(title, p1, p2, extra=""):
    return f"**{title}**\n{p1.mention} VS {p2.mention}\n{extra}"


def _build_commands():
    commands_list = []

    for name, desc, title, emoji, button, roll in SCORE_GAMES:
        def builder(p1, p2, title=title, emoji=emoji, button=button, roll=roll):
            return (_versus(f"{emoji} {title}", p1, p2, "雙方各按一次按鈕，比大小！"),
                    ScoreDuelView(p1, p2, title, emoji, button, roll))
        commands_list.append(_make_command(name, desc, builder))

    for name, desc, title, button, slots, safe, lose in TRAP_GAMES:
        def builder(p1, p2, title=title, button=button, slots=slots, safe=safe, lose=lose):
            view = TrapView(p1, p2, title, button, slots, safe, lose)
            return (_versus(title, p1, p2, f"輪流行動，踩中陷阱的人輸！\n👉 {p1.mention} 先手"), view)
        commands_list.append(_make_command(name, desc, builder))

    extra = [
        ("play_rps", "與對手玩剪刀石頭布的對戰小遊戲", "✂️ 剪刀石頭布", "雙方各選一種拳！", RPSView),
        ("play_fistwheel", "與對手隨機比剪刀石頭布決勝負的對戰小遊戲", "🎡 隨機猜拳", "雙方按下按鈕，由輪盤隨機出拳！", FistWheelView),
        ("play_coinflip", "與對手選正反面後擲硬幣，猜對的人獲勝", "🪙 擲硬幣", "雙方各選正面或反面！", CoinFlipView),
        ("play_vault", "與對手輪流開保險箱（25% 成功率），開啟的人獲勝", "🔐 保險箱", f"輪流嘗試開鎖，每次 25% 成功率！", VaultView),
        ("play_password", "與對手輪流猜 1-100 的數字，猜中目標的人輸", "🔢 猜數字", "輪流猜 1-100 的密碼，猜中的人輸！", PasswordView),
        ("play_rangeguess", "與對手輪流抽數字逼近目標（1-50），猜中的人輸", "🎯 逼近數字", "輪流抽數字，抽中目標的人輸！", RangeGuessView),
        ("play_reaction", "隨機倒數後比反應速度，先點按鈕的人獲勝", "⚡ 反應速度", "等按鈕亮起後，最快按下的人獲勝！", ReactionView),
        ("play_tictactoe", "與對手玩井字棋（OX，先連成三格者勝）", "🎮 井字棋", "", TicTacToeView),
    ]
    for name, desc, title, hint, view_cls in extra:
        def builder(p1, p2, title=title, hint=hint, view_cls=view_cls):
            if view_cls is TicTacToeView:
                return (f"🎮 **井字棋**\n{p1.mention}（X）VS {p2.mention}（O）\n👉 輪到 {p1.mention}", view_cls(p1, p2))
            return (_versus(title, p1, p2, hint), view_cls(p1, p2))
        commands_list.append(_make_command(name, desc, builder))

    return commands_list


class GameDuels(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._commands = _build_commands()

    async def cog_load(self):
        for cmd in self._commands:
            self.bot.tree.add_command(cmd)

    async def cog_unload(self):
        for cmd in self._commands:
            self.bot.tree.remove_command(cmd.name)


async def setup(bot: commands.Bot):
    await bot.add_cog(GameDuels(bot))
