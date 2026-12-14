"""Helpers shared by the Discord tools in tools.py, info_tools.py and manage_tools.py."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

import discord

from utils.images import MAX_DOWNLOAD_BYTES, PreparedImage, is_image

# Embed images are only loaded through Discord's media proxy.
MEDIA_PROXY_HOSTS = ("discordapp.net", "discordapp.com", "discord.com")

INVITE_RE = re.compile(
    r"(?:https?://)?(?:www\.)?(?:discord\.gg|discord(?:app)?\.com/invite)/([\w-]+)"
)


def text_result(text: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}]}


def image_content(image: PreparedImage) -> dict[str, Any]:
    return {"type": "image", "data": image.data_b64, "mimeType": image.mime_type}


def _is_media_proxy(url: str) -> bool:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and any(
        host == domain or host.endswith(f".{domain}") for domain in MEDIA_PROXY_HOSTS
    )


def image_sources(message: discord.Message) -> list[discord.Attachment | str]:
    """Image attachments and embed images (via the media proxy) of a message."""
    sources: list[discord.Attachment | str] = [
        a
        for a in message.attachments
        if is_image(a.filename, a.content_type) and a.size <= MAX_DOWNLOAD_BYTES
    ]
    for embed in message.embeds:
        media = embed.image or embed.thumbnail
        if media and media.proxy_url and _is_media_proxy(media.proxy_url):
            sources.append(media.proxy_url)
    return sources


def parse_id(value: Any) -> int | None:
    try:
        parsed = int(str(value).strip().strip("[]<>@!#&"))
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def shorten_value(value: Any, limit: int = 80) -> str:
    text = " ".join(str(value).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def stamp(moment: datetime | None) -> str:
    """Local time plus the Unix time Claude needs for Discord timestamps."""
    if moment is None:
        return "unknown"
    return f"{moment.astimezone():%Y-%m-%d %H:%M} (unix {int(moment.timestamp())})"


def date_with_age(moment: datetime | None) -> str:
    if moment is None:
        return "unknown"
    days = (datetime.now(timezone.utc) - moment).days
    age = f"{days / 365.25:.1f} years" if days >= 365 else f"{days} days"
    return f"{stamp(moment)}, {age} ago"


def resolve_guild(client: discord.Client, channel: Any, value: Any) -> discord.Guild | str:
    """Current server for an empty value, else a server of the account by ID or name."""
    value = str(value or "").strip()
    if not value:
        guild = getattr(channel, "guild", None)
        return guild or "This chat is not on a server; name the server (ID or name)."
    guild_id = parse_id(value)
    if guild_id is not None:
        guild = client.get_guild(guild_id)
        return guild or "The account is not on a server with this ID."
    matches = [g for g in client.guilds if g.name.casefold() == value.casefold()]
    if len(matches) == 1:
        return matches[0]
    if matches:
        ids = ", ".join(str(g.id) for g in matches)
        return f"Several servers are called “{value}”, use the ID: {ids}"
    return f"The account is not on a server called “{value}”."
