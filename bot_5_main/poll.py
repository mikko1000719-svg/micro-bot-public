# -*- coding: utf-8 -*-
import discord
from discord import app_commands
from discord.ext import commands

AGREE, DISAGREE, ABSTAIN = "贊成", "反對", "棄權"


class PollReasonModal(discord.ui.Modal, title="投票理由"):
    reason_input = discord.ui.TextInput(
        label="理由（可不填）",
        style=discord.TextStyle.paragraph,
        placeholder="說說你為什麼這樣投…",
        required=False,
        max_length=300,
    )

    def __init__(self, vote_type: str, view_instance: "PollView"):
        super().__init__()
        self.vote_type = vote_type
        self.view_instance = view_instance

    async def on_submit(self, interaction: discord.Interaction):
        self.view_instance.user_votes[interaction.user.id] = {
            "choice": self.vote_type,
            "reason": self.reason_input.value or "",
            "name": interaction.user.display_name,
        }
        self.view_instance.calculate_votes()
        await self.view_instance.update_poll_message(interaction)


class PollView(discord.ui.View):
    def __init__(self, question: str):
        super().__init__(timeout=86400)  # 24 小時後停止投票
        self.question = question
        self.user_votes = {}  # {user_id: {"choice": 贊成/反對/棄權, "reason": 理由, "name": 名稱}}
        self.agree_count = 0
        self.disagree_count = 0
        self.abstain_count = 0

    def calculate_votes(self):
        votes = [v["choice"] for v in self.user_votes.values()]
        self.agree_count = votes.count(AGREE)
        self.disagree_count = votes.count(DISAGREE)
        self.abstain_count = votes.count(ABSTAIN)

    @discord.ui.button(label="👍 贊成", style=discord.ButtonStyle.green)
    async def vote_agree(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(PollReasonModal(AGREE, self))

    @discord.ui.button(label="👎 反對", style=discord.ButtonStyle.red)
    async def vote_disagree(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(PollReasonModal(DISAGREE, self))

    @discord.ui.button(label="🤔 棄權", style=discord.ButtonStyle.grey)
    async def vote_abstain(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(PollReasonModal(ABSTAIN, self))

    def build_embed(self) -> discord.Embed:
        embed = discord.Embed(title="📊 伺服器投票", description=f"**題目：**{self.question}", color=discord.Color.blue())
        embed.add_field(name="✅ 贊成", value=f"**{self.agree_count}** 票", inline=True)
        embed.add_field(name="🛑 反對", value=f"**{self.disagree_count}** 票", inline=True)
        embed.add_field(name="⏳ 棄權", value=f"**{self.abstain_count}** 票", inline=True)
        reasons = [v for v in list(self.user_votes.values())[-5:] if v["reason"]]
        if reasons:
            text = "\n".join(f"• **{v['name']}**（{v['choice']}）：{v['reason']}" for v in reasons)
            embed.add_field(name="💬 最近的理由", value=text[:1000], inline=False)
        embed.set_footer(text=f"共 {len(self.user_votes)} 人投票（可重複按按鈕修改自己的投票）")
        return embed

    async def update_poll_message(self, interaction: discord.Interaction):
        await interaction.response.edit_message(embed=self.build_embed(), view=self)


class Poll(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="poll", description="建立可點按按鈕投票的意見調查")
    @app_commands.describe(question="投票的問題")
    async def poll(self, interaction: discord.Interaction, question: str):
        view = PollView(question=question)
        await interaction.response.send_message(embed=view.build_embed(), view=view)


async def setup(bot):
    await bot.add_cog(Poll(bot))
