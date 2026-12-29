import discord
import ast
from discord.ext import commands
from discord import app_commands

class ToolCalc(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="calc", description="計算數學運算式（支援 + - * / 與括號）")
    @app_commands.describe(expression="運算式，例如：(5 + 3) * 4")
    async def calc(self, interaction: discord.Interaction, expression: str):
        # SecurityFunction
        allowed_operators = {
            ast.Add: lambda a, b: a + b,
            ast.Sub: lambda a, b: a - b,
            ast.Mult: lambda a, b: a * b,
            ast.Div: lambda a, b: a / b,
            ast.USub: lambda a: -a
        }

        def eval_expr(node):
            if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
                return node.value
            elif isinstance(node, ast.BinOp) and type(node.op) in allowed_operators:
                return allowed_operators[type(node.op)](eval_expr(node.left), eval_expr(node.right))
            elif isinstance(node, ast.UnaryOp) and type(node.op) in allowed_operators:
                return allowed_operators[type(node.op)](eval_expr(node.operand))
            else:
                raise ValueError("")

        try:
            node = ast.parse(expression, mode='eval')
            result = eval_expr(node.body)
            
            embed = discord.Embed(title="🧮 計算結果", color=discord.Color.blue())
            embed.add_field(name="算式", value=f"`{expression}`", inline=False)
            embed.add_field(name="結果", value=f"**{result}**", inline=False)
            await interaction.response.send_message(embed=embed)
        except Exception:
            await interaction.response.send_message("❌ 計算失敗，請確認算式格式與數字是否正確", ephemeral=True)

async def setup(bot):
    await bot.add_cog(ToolCalc(bot))