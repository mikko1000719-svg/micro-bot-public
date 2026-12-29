import random
# -*- coding: utf-8 -*-
import discord
from discord import app_commands
from discord.ext import commands

BOARD_SIZE = 15          # 標準五子棋棋盤 15x15
WIN_LENGTH = 5           # 連成五子（或以上）獲勝
COL_LETTERS = "ABCDEFGHIJKLMNO"
FENCE = "```\n"        # Discord 程式碼區塊（等寬字型，讓棋盤對齊）


class GomokuView(discord.ui.View):
    """標準五子棋（15x15，連五獲勝）。
    Discord 元件上限為 25 顆按鈕，改用「行／列下拉選單 + 落子按鈕」操作。"""

    def __init__(self, p1: discord.Member, p2: discord.Member):
        super().__init__(timeout=600)  # 10 分鐘未動作自動結束
        self.p1 = p1  # 🔵 先手
        self.p2 = p2  # ⚫ 後手
        self.current_turn = p1
        self.board = [[0 for _ in range(BOARD_SIZE)] for _ in range(BOARD_SIZE)]
        self.game_over = False
        self.sel_row = None
        self.sel_col = None
        self.message = None

    # ---------- 棋盤渲染 ----------
    def get_label(self, val):
        if val == 1:
            return "🔵"
        elif val == 2:
            return "⚫"
        return "·"

    def render_board(self) -> str:
        lines = ["    " + " ".join(COL_LETTERS)]
        for r in range(BOARD_SIZE):
            row_cells = " ".join(self.get_label(self.board[r][c]) for c in range(BOARD_SIZE))
            lines.append(f"{r + 1:02d}  " + row_cells)
        return "\n".join(lines)

    def board_text(self) -> str:
        return FENCE + self.render_board() + "\n```"

    def build_embed(self) -> discord.Embed:
        turn_icon = "🔵" if self.current_turn == self.p1 else "⚫"
        embed = discord.Embed(
            title="⚫ 五子棋（Gomoku）",
            description="**15x15 標準棋盤，先連成五子（或以上）者獲勝。**\n\n" + self.board_text(),
            color=discord.Color.blue()
        )
        embed.add_field(name="🔵 先手", value=self.p1.mention, inline=True)
        embed.add_field(name="⚫ 後手", value=self.p2.mention, inline=True)
        embed.add_field(name="🎯 輪到", value=f"{turn_icon} {self.current_turn.mention}", inline=True)
        embed.set_footer(text="玩法：先選「行」「列」再按「落子」｜範例：第 3 行 C 列")
        return embed

    # ---------- 勝負判定：五連（含以上） ----------
    def check_win(self, val) -> bool:
        b = self.board
        n = BOARD_SIZE
        for r in range(n):
            for c in range(n):
                for dr, dc in ((0, 1), (1, 0), (1, 1), (1, -1)):
                    rr, cc, count = r, c, 0
                    while 0 <= rr < n and 0 <= cc < n and b[rr][cc] == val:
                        count += 1
                        rr += dr
                        cc += dc
                    if count >= WIN_LENGTH:
                        return True
        return False

    def board_full(self) -> bool:
        return all(self.board[r][c] != 0 for r in range(BOARD_SIZE) for c in range(BOARD_SIZE))

    async def refresh(self, interaction: discord.Interaction, embed=None, view='KEEP'):
        await interaction.response.edit_message(
            embed=embed if embed is not None else self.build_embed(),
            view=self if view == 'KEEP' else view
        )

    # ---------- 元件 ----------
    @discord.ui.select(placeholder="選擇行（1–15）", min_values=1, max_values=1, row=0,
                       options=[discord.SelectOption(label=f"第 {i} 行", value=str(i)) for i in range(1, BOARD_SIZE + 1)])
    async def select_row(self, interaction: discord.Interaction, select: discord.ui.Select):
        self.sel_row = int(select.values[0])
        select.placeholder = f"已選第 {self.sel_row} 行"
        await interaction.response.defer()

    @discord.ui.select(placeholder="選擇列（A–O）", min_values=1, max_values=1, row=1,
                       options=[discord.SelectOption(label=f"{ch} 列", value=ch) for ch in COL_LETTERS])
    async def select_col(self, interaction: discord.Interaction, select: discord.ui.Select):
        self.sel_col = select.values[0]
        select.placeholder = f"已選 {self.sel_col} 列"
        await interaction.response.defer()

    @discord.ui.button(label="⚫ 落子", style=discord.ButtonStyle.primary, row=2)
    async def place(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.game_over:
            await interaction.response.send_message("❌ 這局棋已經結束了！", ephemeral=True)
            return

        if interaction.user != self.current_turn:
            await interaction.response.send_message("❌ 還沒輪到你！", ephemeral=True)
            return

        if self.sel_row is None or self.sel_col is None:
            await interaction.response.send_message("❌ 請先選擇「行」與「列」再按落子！", ephemeral=True)
            return

        r = self.sel_row - 1
        c = COL_LETTERS.index(self.sel_col)

        if self.board[r][c] != 0:
            await interaction.response.send_message("❌ 這個格子已經有棋子了！", ephemeral=True)
            return

        player_val = 1 if self.current_turn == self.p1 else 2
        self.board[r][c] = player_val

        if self.check_win(player_val):
            self.game_over = True
            winner_icon = "🔵" if player_val == 1 else "⚫"
            winner = self.p1 if player_val == 1 else self.p2
            embed = discord.Embed(
                title="🎉 五子棋比賽結束！",
                description=self.board_text(),
                color=discord.Color.gold()
            )
            embed.add_field(name="🏆 勝利者", value=f"{winner_icon} {winner.mention}（連成五子！）", inline=False)
            await self.refresh(interaction, embed=embed, view=None)
            return

        if self.board_full():
            self.game_over = True
            embed = discord.Embed(
                title="🤝 五子棋比賽結束！",
                description=self.board_text() + "\n\n棋盤已滿，本局平手！",
                color=discord.Color.greyple()
            )
            await self.refresh(interaction, embed=embed, view=None)
            return

        # 換手（若對手是機器人 AI，自動在玩家落子周圍尋找高價值空位落子）
        self.current_turn = self.p2 if self.current_turn == self.p1 else self.p1
        if self.current_turn.bot:
            candidates = []
            for dr in (-1, 0, 1):
                for dc in (-1, 0, 1):
                    nr, nc = r + dr, c + dc
                    if 0 <= nr < 15 and 0 <= nc < 15 and self.board[nr][nc] == 0:
                        candidates.append((nr, nc))
            if not candidates:
                candidates = [(rr, cc) for rr in range(15) for cc in range(15) if self.board[rr][cc] == 0]
            if candidates:
                ar, ac = random.choice(candidates)
                self.board[ar][ac] = 2
                if self.check_win(2):
                    self.game_over = True
                    embed = discord.Embed(title="�� 五子棋比賽結束！", description=self.board_text(), color=discord.Color.gold())
                    embed.add_field(name="�� 勝利者", value=f"⚫ {self.p2.mention}（AI 連成五子！）", inline=False)
                    await self.refresh(interaction, embed=embed, view=None)
                    return
                if self.board_full():
                    self.game_over = True
                    embed = discord.Embed(title="�� 五子棋比賽結束！", description=self.board_text() + "\n\n棋盤已滿，平手！", color=discord.Color.greyple())
                    await self.refresh(interaction, embed=embed, view=None)
                    return
                self.current_turn = self.p1
        await self.refresh(interaction)

    @discord.ui.button(label="🏳️ 認輸", style=discord.ButtonStyle.danger, row=2)
    async def resign(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.game_over:
            await interaction.response.send_message("❌ 這局棋已經結束了！", ephemeral=True)
            return
        if interaction.user not in (self.p1, self.p2):
            await interaction.response.send_message("❌ 你不是這局棋的玩家！", ephemeral=True)
            return

        self.game_over = True
        loser = interaction.user
        winner = self.p2 if loser == self.p1 else self.p1
        embed = discord.Embed(
            title="🏳️ 五子棋比賽結束！",
            description=self.board_text(),
            color=discord.Color.red()
        )
        embed.add_field(name="🏆 勝利者", value=f"{winner.mention}（{loser.mention} 認輸）", inline=False)
        await self.refresh(interaction, embed=embed, view=None)

    async def on_timeout(self):
        if self.game_over:
            return
        self.game_over = True
        if self.message:
            try:
                await self.message.edit(
                    content="⏰ 五子棋對局因超時（10 分鐘未動作）自動結束。",
                    embed=None,
                    view=None
                )
            except Exception:
                pass


class Games(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="gomoku", description="玩五子棋（標準 15x15 棋盤，連成五子獲勝）")
    @app_commands.describe(opponent="選擇你的對手")
    async def gomoku(self, interaction: discord.Interaction, opponent: discord.Member):
        if opponent.bot and opponent.id != interaction.client.user.id:
            await interaction.response.send_message("❌ 只能選擇真人或微國機器人本身下棋！", ephemeral=True)
            return
        if opponent == interaction.user:
            await interaction.response.send_message("❌ 不能和自己下棋！", ephemeral=True)
            return

        view = GomokuView(p1=interaction.user, p2=opponent)
        await interaction.response.send_message(
            f"⚔️ **五子棋對決！**\n🔵 {interaction.user.mention} vs ⚫ {opponent.mention}\n🔵 先手，先連成五子者獲勝！",
            embed=view.build_embed(),
            view=view
        )
        view.message = await interaction.original_response()


async def setup(bot):
    await bot.add_cog(Games(bot))
