from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import discord
from discord.ext import commands

from claude.service import ModelUnavailableError, QuotaExhaustedError
from core.preflight import reply_blocker
from core.triggers import is_addressed, is_owner_message, parse_command
from utils.markdown import to_discord_markdown
from utils.replies import notify_in_dm, react, reply_pings, send_reply, send_system
from utils.splitting import split_message
from utils.text import format_reset

if TYPE_CHECKING:
    from core.bot import DiscordClaudeBot

log = logging.getLogger(__name__)


class Responder(commands.Cog):
    """Answers owner pings with Claude, one at a time per channel."""

    def __init__(self, bot: DiscordClaudeBot) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        me = self.bot.user
        if (
            me is None
            or not is_owner_message(message, self.bot.config, me.id)
            or parse_command(message, me.id) is not None  # handled by the Commands cog
            or not is_addressed(message, me.id, self.bot.cache)
        ):
            return

        lock = self.bot.claude.lock(message.channel.id)
        if lock.locked():
            log.info("Channel %s is busy, queueing %s", message.channel.id, message.id)
        async with lock:
            await self._answer(message)

    async def _answer(self, message: discord.Message) -> None:
        log.info("Answering %s in channel %s", message.id, message.channel.id)
        me = self.bot.user
        blocker = reply_blocker(message.channel, me) if me else None
        if blocker:
            log.warning("Not answering %s: %s", message.id, blocker)
            await self._report_failure(message, f"Can't reply in this channel: {blocker}.")
            return

        try:
            async with message.channel.typing():
                reply = await self.bot.claude.respond(message.channel, message)
        except QuotaExhaustedError as exc:
            log.warning("Usage limit reached: %s", exc)
            reset = format_reset(exc.resets_at)
            await self._notify(
                message,
                "⏳",
                f"Claude usage limit reached, available again at {reset}."
                if reset
                else "Claude usage limit reached.",
            )
            return
        except ModelUnavailableError as exc:
            default = self.bot.config.claude_model
            log.warning("Model %s unavailable, switching back to %s", exc.model, default)
            self.bot.claude.model = default
            await self._notify(
                message,
                "⚠️",
                f"Model `{exc.model}` is not available on this plan. "
                f"Switched back to `{default}`, ping me again.",
            )
            return
        except TimeoutError:
            log.warning("Request for %s timed out", message.id)
            await self._notify(
                message, "⚠️", f"Request timed out after {self.bot.config.request_timeout} s."
            )
            return
        except Exception:
            log.exception("Failed to answer %s", message.id)
            await self._notify(message, "⚠️", "Something went wrong, no reply this time.")
            return

        text = to_discord_markdown(reply.text)
        if reply.notice:
            text += f"\n-# {reply.notice}"
        parts = split_message(text)
        # Only people who wrote in the loaded chat can be pinged, never the account.
        people = self.bot.cache.channel(message.channel.id).author_ids() - {me.id if me else 0}
        try:
            await send_reply(message, parts, reply_pings(text, people), reply.files)
        except discord.HTTPException as exc:
            log.warning("Could not post the reply to %s: %s", message.id, exc)
            # The reply is already paid for, so deliver it by DM instead.
            await self._report_failure(
                message, f"Couldn't post the reply in this channel: {exc.text or exc}.", parts
            )
            return
        log.info("Replied to %s with %d message(s)", message.id, len(parts))

    async def _notify(self, message: discord.Message, emoji: str, text: str) -> None:
        await react(message, emoji)
        if not await send_system(message, text):
            await notify_in_dm(message, text)

    async def _report_failure(
        self, message: discord.Message, reason: str, reply_parts: list[str] | None = None
    ) -> None:
        """React with ⚠️ (if possible) and send the reason, plus any reply, by DM."""
        await react(message, "⚠️")
        await notify_in_dm(message, reason, reply_parts)


async def setup(bot: DiscordClaudeBot) -> None:
    await bot.add_cog(Responder(bot))
