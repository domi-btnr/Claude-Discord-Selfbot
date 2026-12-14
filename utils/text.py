from __future__ import annotations

import re
from datetime import datetime

import discord

USER_MENTION_RE = re.compile(r"<@!?(\d+)>")
ROLE_MENTION_RE = re.compile(r"<@&(\d+)>")
CHANNEL_MENTION_RE = re.compile(r"<#(\d+)>")
CUSTOM_EMOJI_RE = re.compile(r"<a?:(\w+):\d+>")
TIMESTAMP_RE = re.compile(r"<t:(-?\d+)(?::[tTdDfFsSR])?>")
CHANNEL_LINK_RE = re.compile(
    r"https?://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/channels/(?:\d+|@me)/(\d+)"
)
MESSAGE_LINK_RE = re.compile(
    r"https?://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/channels/(?:\d+|@me)/(\d+)/(\d+)"
)


def display_name(user: discord.abc.User | None) -> str:
    if user is None:
        return "Unknown"
    return getattr(user, "display_name", None) or user.name


def resolve_content(message: discord.Message, client: discord.Client) -> str:
    """Message content with readable mentions, ``:name:`` emojis and dates."""
    mentioned = {user.id: user for user in message.mentions}

    def user_name(match: re.Match[str]) -> str:
        user_id = int(match.group(1))
        user = mentioned.get(user_id) or client.get_user(user_id)
        return f"@{display_name(user)}" if user else "@unknown-user"

    def role_name(match: re.Match[str]) -> str:
        role = message.guild.get_role(int(match.group(1))) if message.guild else None
        return f"@{role.name}" if role else "@unknown-role"

    def channel_name(match: re.Match[str]) -> str:
        channel_id = match.group(1)
        name = getattr(client.get_channel(int(channel_id)), "name", None) or "unknown-channel"
        return f"#{name} ({channel_id})"

    def timestamp(match: re.Match[str]) -> str:
        try:
            moment = datetime.fromtimestamp(int(match.group(1))).astimezone()
        except (OverflowError, OSError, ValueError):
            return match.group(0)
        return f"{moment:%Y-%m-%d %H:%M}"

    content = message.content or ""
    content = USER_MENTION_RE.sub(user_name, content)
    content = ROLE_MENTION_RE.sub(role_name, content)
    content = CHANNEL_MENTION_RE.sub(channel_name, content)
    content = CUSTOM_EMOJI_RE.sub(r":\1:", content)
    return TIMESTAMP_RE.sub(timestamp, content)


def one_line(text: str) -> str:
    return " ⏎ ".join(part.strip() for part in text.splitlines() if part.strip())


def shorten(text: str, limit: int) -> str:
    text = one_line(text)
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def find_linked_message_ids(text: str, channel_id: int) -> set[int]:
    """IDs from Discord message links that point into the given channel."""
    return {
        int(message_id)
        for link_channel, message_id in MESSAGE_LINK_RE.findall(text)
        if int(link_channel) == channel_id
    }


def find_external_channels(text: str, channel_id: int) -> set[int]:
    """Other chats a text points to: channel/message links and #channel mentions."""
    found = {int(c) for c in CHANNEL_LINK_RE.findall(text)}
    found |= {int(c) for c in CHANNEL_MENTION_RE.findall(text)}
    found.discard(channel_id)
    return found


def find_external_links(text: str, channel_id: int) -> set[tuple[int, int]]:
    """(channel ID, message ID) of message links into other channels."""
    return {
        (int(link_channel), int(message_id))
        for link_channel, message_id in MESSAGE_LINK_RE.findall(text)
        if int(link_channel) != channel_id
    }


def format_reset(timestamp: int | None) -> str | None:
    """'HH:MM' if the reset is today, otherwise 'Mon DD, HH:MM' (local time)."""
    if not timestamp:
        return None
    moment = datetime.fromtimestamp(timestamp).astimezone()
    if moment.date() == datetime.now().astimezone().date():
        return f"{moment:%H:%M}"
    return f"{moment:%b %d, %H:%M}"


def human_size(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    value = float(size)
    for unit in ("KB", "MB", "GB"):
        value /= 1024
        if value < 1024 or unit == "GB":
            break
    return f"{value:.1f} {unit}"
