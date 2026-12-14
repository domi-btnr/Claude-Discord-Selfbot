"""Decides which messages the account reacts to."""

from __future__ import annotations

import re
from dataclasses import dataclass

import discord

from core.config import Config
from history.cache import MessageCache

COMMAND_RE = re.compile(r"^/(\w+)(?:\s+(.*))?$", re.DOTALL)
CHAT_TYPES = (discord.MessageType.default, discord.MessageType.reply)
LEADING_MENTIONS_RE = re.compile(r"^(?:\s*<@!?\d+>)*\s*")


@dataclass(frozen=True, slots=True)
class Command:
    name: str
    args: str


def is_owner_message(message: discord.Message, config: Config, me_id: int) -> bool:
    """From an owner (never the account itself), in an allowed channel."""
    if message.author.id == me_id or message.author.id not in config.owner_ids:
        return False
    if config.allowed_channel_ids and message.channel.id not in config.allowed_channel_ids:
        return False
    return message.type in CHAT_TYPES


def is_silenced(message: discord.Message) -> bool:
    """Starts with '!' (after leading mentions): a note for others, not for Claude."""
    return LEADING_MENTIONS_RE.sub("", message.content or "", count=1).startswith("!")


def is_addressed(message: discord.Message, me_id: int, cache: MessageCache) -> bool:
    """A 1:1 DM, a direct @-mention or a reply to one of the account's messages."""
    if is_silenced(message):
        return False
    if isinstance(message.channel, discord.DMChannel):
        return True
    # raw_mentions only holds real <@id> mentions from the text, so
    # @everyone, @here and role pings do not count.
    if me_id in message.raw_mentions:
        return True
    return _replies_to(message, me_id, cache)


def _replies_to(message: discord.Message, me_id: int, cache: MessageCache) -> bool:
    reference = message.reference
    if message.type is not discord.MessageType.reply or reference is None:
        return False
    if isinstance(reference.resolved, discord.Message):
        return reference.resolved.author.id == me_id
    if reference.message_id is not None:
        author_id = cache.author_of(message.channel.id, reference.message_id)
        if author_id is not None:
            return author_id == me_id
    # A pinging reply puts the replied-to user into the mentions.
    return any(user.id == me_id for user in message.mentions)


def parse_command(message: discord.Message, me_id: int) -> Command | None:
    """'/name args', optionally preceded or followed by a mention of the account."""
    text = re.sub(rf"<@!?{me_id}>", "", message.content or "").strip()
    match = COMMAND_RE.match(text)
    if match is None:
        return None
    return Command(match.group(1).lower(), (match.group(2) or "").strip())
