"""Dispatches owner commands; each command is a module in commands/.

Commands work with or without mentioning the account, in every allowed
channel. Unknown commands are ignored.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import discord
from discord.ext import commands

from commands.base import Context, load_commands
from core.triggers import Command, is_owner_message, parse_command
from utils.replies import send_system

if TYPE_CHECKING:
    from core.bot import DiscordClaudeBot

log = logging.getLogger(__name__)


class Commands(commands.Cog):
    def __init__(self, bot: DiscordClaudeBot) -> None:
        self.bot = bot
        self.registry = load_commands()
        log.info("Loaded commands: %s", ", ".join(f"/{name}" for name in self.registry))

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        me = self.bot.user
        if me is None or not is_owner_message(message, self.bot.config, me.id):
            return
        command = parse_command(message, me.id)
        if command is not None:
            await self._dispatch(message, command)

    async def _dispatch(self, message: discord.Message, command: Command) -> None:
        spec = self.registry.get(command.name)
        if spec is None:
            log.info("Ignoring unknown command /%s", command.name)
            return
        log.info("Command /%s from %s", command.name, message.author.id)
        try:
            await spec.run(Context(self.bot, message, command.args, self.registry))
        except Exception:
            log.exception("Command /%s failed", command.name)
            await send_system(message, f"/{command.name} failed, details are in the log.")


async def setup(bot: DiscordClaudeBot) -> None:
    await bot.add_cog(Commands(bot))
