import discord
if not discord.opus.is_loaded(): discord.opus.load_opus('/usr/lib64/libopus.so.0')
# -*- coding: utf-8 -*-
import os
import discord
from discord.ext import commands
from dotenv import load_dotenv  # Import dotenv to load .env file

# Load .env file
load_dotenv()

# -------------------------------------------------------------
# [SETTING] Configuration Area (Adjust as needed)
# -------------------------------------------------------------
# Guild-specific sync makes slash commands available immediately in this server.
TEST_GUILD_ID = 1270912509850812426

class MicroBot(commands.Bot):
    def __init__(self):
        # Set bot complete Intents permissions
        intents = discord.Intents.default()
        intents.message_content = True  # Allow reading messages
        intents.members = True          # Allow reading members

        super().__init__(
            command_prefix="!",
            intents=intents,
            help_command=None
        )

    async def setup_hook(self):
        print("==========================================")
        print("[System] Starting recursive scan of all 99+ command modules in cogs/ folder...")

        cogs_dir = "./cogs"
        loaded_count = 0
        failed_count = 0

        if os.path.exists(cogs_dir):
            # Use os.walk to recursively search all subfolders (e.g., cogs/ai/, cogs/tools/)
            for root, _, files in os.walk(cogs_dir):
                for filename in files:
                    if filename.endswith(".py") and not filename.startswith("__"):
                        # Convert file path to Python module format (e.g., cogs.ai.chat_bot)
                        filepath = os.path.join(root, filename)
                        rel_path = os.path.relpath(filepath, ".")
                        module_name = rel_path.replace(os.sep, ".")[:-3]
                        if module_name == "cogs.openai_voice":
                            print("  - [INFO] Skipping legacy OpenAI Live voice module; using cogs.custom_voice", flush=True)
                            continue
                        if module_name == "cogs.border_control":
                            print("  - [INFO] Skipping customs-only module; move it to the Customs bot project", flush=True)
                            continue

                        try:
                            await self.load_extension(module_name)
                            print(f"  - [OK] Successfully loaded module: {module_name}", flush=True)
                            loaded_count += 1
                        except Exception as e:
                            print(f"  - [ERROR] Loading failed [{module_name}]: {e}", flush=True)
                            import traceback
                            traceback.print_exc()
                            failed_count += 1
        else:
            print("[WARNING] cogs folder not found, please check directory structure!")

        print(f"[System] Module loading complete: {loaded_count} successful, {failed_count} failed.")
        print("==========================================")

        # Execute slash command tree sync
        print("[System] Syncing slash commands to Discord...", flush=True)
        try:
            registered_commands = self.tree.get_commands()
            command_names = {command.name for command in registered_commands}
            missing_voice_commands = {"voice"} - command_names
            print(f"[System] Registered {len(registered_commands)} top-level slash commands.", flush=True)
            if missing_voice_commands:
                print(f"[ERROR] Voice slash commands are not registered: {', '.join(sorted(missing_voice_commands))}", flush=True)
            if len(registered_commands) > 100:
                raise RuntimeError(f"Discord allows at most 100 top-level slash commands; found {len(registered_commands)}.")
            if TEST_GUILD_ID:
                guild = discord.Object(id=TEST_GUILD_ID)
                print("[DEBUG] Syncing commands globally so they remain available in every server.", flush=True)
                synced = await self.tree.sync()
                print(f"[OK] [Global Sync] Synced {len(synced)} slash commands globally.", flush=True)
                self.tree.clear_commands(guild=guild)
                guild_synced = await self.tree.sync(guild=guild)
                print(f"[OK] [Guild Cleanup] Synced {len(guild_synced)} remaining server-specific commands for {TEST_GUILD_ID}.", flush=True)
            else:
                # Global sync (takes effect across Discord, requires about 1 hour)
                print("[DEBUG] Using global sync (may take up to 1 hour to appear)", flush=True)
                synced = await self.tree.sync()
                print(f"[OK] [Global Sync] Global sync request sent! Synced {len(synced)} slash commands (global effect takes about 1 hour).", flush=True)
        except Exception as e:
            print(f"[ERROR] Error during slash command sync: {e}", flush=True)
            import traceback
            traceback.print_exc()

    async def on_app_command_completion(self, interaction: discord.Interaction, command):
        guild_id = interaction.guild_id or "DM"
        channel_id = interaction.channel_id or "unknown"
        user_id = interaction.user.id
        print(
            f"[COMMAND] success command=/{command.qualified_name} "
            f"guild_id={guild_id} channel_id={channel_id} user_id={user_id}",
            flush=True
        )

    async def on_app_command_error(self, interaction: discord.Interaction, error):
        command = interaction.command.qualified_name if interaction.command else "unknown"
        cause = getattr(error, "original", error)
        guild_id = interaction.guild_id or "DM"
        channel_id = interaction.channel_id or "unknown"
        user_id = interaction.user.id
        print(
            f"[COMMAND] error command=/{command} error_type={type(error).__name__} "
            f"cause_type={type(cause).__name__} guild_id={guild_id} channel_id={channel_id} user_id={user_id}",
            flush=True
        )

    async def on_ready(self):
        print("==========================================")
        print(f"[BOT] Bot successfully online!")
        print(f"Account: {self.user.name} (ID: {self.user.id})")
        print("==========================================")

# Create Bot instance
bot = MicroBot()

if __name__ == "__main__":
    TOKEN = os.getenv("DISCORD_TOKEN")
    if TOKEN:
        print(f"[INFO] DISCORD_TOKEN found (length: {len(TOKEN)})")
        print(f"[INFO] Token prefix: {TOKEN[:10]}...")

        # AWS/systemd 直接在主線程執行 Discord bot；不需要 Flask 子程序保活。
        print("[INFO] Discord bot 開始連線...", flush=True)
        try:
            bot.run(TOKEN)
        except Exception as e:
            print(f"[ERROR] Bot failed to start: {e}", flush=True)
            import traceback
            traceback.print_exc()
    else:
        print("[ERROR] DISCORD_TOKEN environment variable not found!")
