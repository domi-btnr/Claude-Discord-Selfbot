from __future__ import annotations

import logging

import discord

from .markdown import system_message
from .splitting import DISCORD_LIMIT

log = logging.getLogger(__name__)

NO_PINGS = discord.AllowedMentions.none()


async def send_reply(message: discord.Message, parts: list[str]) -> discord.Message:
    """First part as a reply without ping, the rest right after it."""
    first, *rest = parts
    sent = await message.reply(
        first, mention_author=False, allowed_mentions=NO_PINGS, suppress_embeds=True
    )
    for part in rest:
        await message.channel.send(part, allowed_mentions=NO_PINGS, suppress_embeds=True)
    return sent


def quote(text: str) -> str:
    quoted = system_message(text)
    if len(quoted) > DISCORD_LIMIT:
        quoted = quoted[: DISCORD_LIMIT - 4].rsplit("\n", 1)[0] + "\n> …"
    return quoted


async def send_system(message: discord.Message, text: str) -> discord.Message | None:
    """A non-AI status message (English, block quote). None if it failed."""
    try:
        return await send_reply(message, [quote(text)])
    except discord.HTTPException as exc:
        log.warning("Could not send a system message to %s: %s", message.id, exc)
        return None


async def react(message: discord.Message, emoji: str) -> bool:
    try:
        await message.add_reaction(emoji)
    except discord.HTTPException as exc:
        log.warning("Could not react to %s: %s", message.id, exc)
        return False
    return True


async def notify_in_dm(
    message: discord.Message, reason: str, reply_parts: list[str] | None = None
) -> None:
    """Forward the message to its author's DMs with the reason and the reply."""
    try:
        dm = message.author.dm_channel or await message.author.create_dm()
    except discord.HTTPException as exc:
        log.warning("Could not open a DM with %s: %s", message.author.id, exc)
        return
    try:
        await message.forward(dm)
    except discord.HTTPException as exc:
        log.warning("Could not forward %s: %s", message.id, exc)
    try:
        await dm.send(quote(reason), allowed_mentions=NO_PINGS, suppress_embeds=True)
        for part in reply_parts or []:
            await dm.send(part, allowed_mentions=NO_PINGS, suppress_embeds=True)
    except discord.HTTPException as exc:
        log.warning("Could not send the DM notice: %s", exc)
