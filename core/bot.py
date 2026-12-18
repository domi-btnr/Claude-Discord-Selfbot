from __future__ import annotations

import logging
import pkgutil
from pathlib import Path

import discord
from discord.ext import commands

from claude.service import ClaudeService
from core.config import Config
from history.cache import MessageCache
from history.formatter import MessageFormatter
from core.logs import MemoryHandler

log = logging.getLogger(__name__)

COGS_DIR = Path(__file__).parent.parent / "cogs"


def extension_names() -> list[str]:
    """Every module in cogs/ is an extension with a setup() function."""
    return sorted(f"cogs.{module.name}" for module in pkgutil.iter_modules([str(COGS_DIR)]))


class DiscordClaudeBot(commands.Bot):
    def __init__(self, config: Config, log_buffer: MemoryHandler) -> None:
        super().__init__(
            # commands.Bot requires a prefix, but the ext.commands framework is
            # not used: /commands are parsed by the Commands cog.
            command_prefix=commands.when_mentioned,
            help_command=None,
            self_bot=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        self.config = config
        self.log_buffer = log_buffer
        self.cache = MessageCache(
            MessageFormatter(self, config.owner_ids),
            history_start=config.history_start,
            history_max=config.history_max,
        )
        self.claude = ClaudeService(config, self, self.cache)

    async def setup_hook(self) -> None:
        for extension in extension_names():
            await self.load_extension(extension)
        log.info("Loaded cogs: %s", ", ".join(sorted(self.cogs)))

    async def headers_context(self) -> discord.HeadersContext:
        # Discord revokes the token right after READY for the library's
        # default web client identity; the desktop client one is accepted.
        http = self.http
        session = http._HTTPClient__asession  # type: ignore[attr-defined]
        return await discord.HeadersContext.desktop(session, http.proxy, http.proxy_auth)

    async def on_message(self, message: discord.Message, /) -> None:
        pass  # handled by the cogs; never process ext.commands

    async def on_ready(self) -> None:
        log.info("Logged in as %s (%s)", self.user, self.user.id if self.user else "?")
