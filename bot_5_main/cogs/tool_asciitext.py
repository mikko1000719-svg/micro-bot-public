import discord
from discord.ext import commands
from discord import app_commands

class ToolAsciiText(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="asciitext", description="將英文字轉成特殊符號藝術字（最多 15 字）")
    @app_commands.describe(text="要轉換的文字（a-z，最多 15 字）")
    async def asciitext(self, interaction: discord.Interaction, text: str):
        if len(text) > 15:
            await interaction.response.send_message("❌ Limit 15 ", ephemeral=True)
            return

        # 
        char_map = {
            'a': '', 'b': '', 'c': '', 'd': '', 'e': '',
            'f': '', 'g': '', 'h': '', 'i': '', 'j': '',
            'k': '', 'l': '', 'm': '', 'n': '', 'o': '',
            'p': '', 'q': '', 'r': '', 's': '', 't': '',
            'u': '', 'v': '', 'w': '', 'x': '', 'y': '', 'z': ''
        }

        result = []
        for char in text.lower():
            if char in char_map:
                result.append(char_map[char])
            elif char == ' ':
                result.append(' ')
            else:
                result.append(char)

        formatted_text = "".join(result)
        embed = discord.Embed(title=" Convert", description=formatted_text, color=discord.Color.purple())
        await interaction.response.send_message(embed=embed)

async def setup(bot):
    await bot.add_cog(ToolAsciiText(bot))