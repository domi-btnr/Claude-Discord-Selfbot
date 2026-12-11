"""Keeps the message cache in sync and deletes old Claude sessions."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import discord
from discord.ext import commands, tasks

if TYPE_CHECKING:
    from core.bot import DiscordClaudeBot

log = logging.getLogger(__name__)


class Housekeeping(commands.Cog):
    def __init__(self, bot: DiscordClaudeBot) -> None:
        self.bot = bot

    async def cog_load(self) -> None:
        self.cleanup_sessions.start()

    async def cog_unload(self) -> None:
        self.cleanup_sessions.cancel()

    @commands.Cog.listener()
    async def on_raw_message_edit(self, payload: discord.RawMessageUpdateEvent) -> None:
        self.bot.cache.on_edit(payload.message)

    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent) -> None:
        self.bot.cache.on_delete(payload.channel_id, {payload.message_id})

    @commands.Cog.listener()
    async def on_raw_bulk_message_delete(
        self, payload: discord.RawBulkMessageDeleteEvent
    ) -> None:
        self.bot.cache.on_delete(payload.channel_id, set(payload.message_ids))

    @tasks.loop(hours=24)
    async def cleanup_sessions(self) -> None:
        try:
            deleted = await self.bot.claude.cleanup_sessions()
        except Exception:
            log.exception("Session cleanup failed")
        else:
            log.info("Session cleanup: %d old session(s) deleted", deleted)


async def setup(bot: DiscordClaudeBot) -> None:
    await bot.add_cog(Housekeeping(bot))
