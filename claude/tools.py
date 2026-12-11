"""The three in-process MCP tools Claude can use to read more of the chat.

A ChatTools instance lives for exactly one request, so the per-request
limits (messages, images, excerpts) are simple counters on it.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any
from urllib.parse import urlsplit

import discord
from claude_agent_sdk import McpSdkServerConfig, create_sdk_mcp_server, tool

from core.config import Config
from history.cache import MessageCache
from history.formatter import render_lines
from utils.images import MAX_DOWNLOAD_BYTES, is_image, prepare_image
from .sessions import SessionState

log = logging.getLogger(__name__)

SERVER_NAME = "discord"
TOOL_NAMES = ("load_older_messages", "view_images", "load_messages_around")
ALLOWED_TOOL_NAMES = [f"mcp__{SERVER_NAME}__{name}" for name in TOOL_NAMES]

# Embed images are only loaded through Discord's media proxy.
MEDIA_PROXY_HOSTS = ("discordapp.net", "discordapp.com", "discord.com")

MESSAGE_ID_SCHEMA = {
    "type": "object",
    "properties": {"message_id": {"type": "string", "description": "Discord message ID"}},
    "required": ["message_id"],
}


def _text(text: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}]}


def _parse_id(value: Any) -> int | None:
    try:
        parsed = int(str(value).strip().strip("[]"))
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _is_media_proxy(url: str) -> bool:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and any(
        host == domain or host.endswith(f".{domain}") for domain in MEDIA_PROXY_HOSTS
    )


class ChatTools:
    def __init__(
        self,
        config: Config,
        client: discord.Client,
        cache: MessageCache,
        channel: Any,
        session: SessionState,
        loaded: int,
    ) -> None:
        self._config = config
        self._client = client
        self._cache = cache
        self._channel = channel
        self._session = session
        self.loaded = loaded
        self.images = 0
        self.around_calls = 0

    def server(self) -> McpSdkServerConfig:
        config = self._config
        tools = [
            tool(
                "load_older_messages",
                f"Loads the next {config.history_step} older messages before the "
                "oldest loaded message, in the same format.",
                {"type": "object", "properties": {}},
            )(self.load_older_messages),
            tool(
                "view_images",
                "Loads the images (attachments and embed images) of a message "
                "from the context and shows them to you.",
                MESSAGE_ID_SCHEMA,
            )(self.view_images),
            tool(
                "load_messages_around",
                f"Loads an older message plus {config.around_radius} messages "
                "before and after it. Only for IDs that appear in the context as "
                "a reply reference or message link and are not loaded yet.",
                MESSAGE_ID_SCHEMA,
            )(self.load_messages_around),
        ]
        return create_sdk_mcp_server(name=SERVER_NAME, version="1.0.0", tools=tools)

    async def load_older_messages(self, args: dict[str, Any]) -> dict[str, Any]:
        remaining = self._config.history_max - self.loaded
        if remaining <= 0:
            return _text(
                f"Limit reached: at most {self._config.history_max} messages per "
                "request. Answer with what you have."
            )
        messages = await self._cache.older(
            self._channel, self._session.oldest_id, min(self._config.history_step, remaining)
        )
        if not messages:
            return _text("There are no older messages (start of the channel).")

        self._session.oldest_id = messages[0].id
        self._session.register(messages)
        self.loaded += len(messages)
        log.info("load_older_messages: +%d (total %d)", len(messages), self.loaded)
        return _text(
            f"{len(messages)} older messages (directly before the loaded history):\n"
            f"{render_lines(messages)}"
        )

    async def view_images(self, args: dict[str, Any]) -> dict[str, Any]:
        message_id = _parse_id(args.get("message_id"))
        if message_id is None or message_id not in self._session.shown_ids:
            return _text("Unknown message ID. Use an ID from the context.")
        budget = self._config.max_images_per_request - self.images
        if budget <= 0:
            return _text(
                f"Image budget used up ({self._config.max_images_per_request} per request)."
            )

        # Always fetch fresh: stored CDN URLs are signed and expire.
        try:
            message = await self._cache.fetch_message(self._channel, message_id)
        except discord.NotFound:
            return _text("The message no longer exists.")

        sources = self._image_sources(message)
        if not sources:
            return _text("This message has no images.")

        content: list[dict[str, Any]] = []
        for source in sources[:budget]:
            raw = await self._download(source)
            prepared = await asyncio.to_thread(prepare_image, raw) if raw else None
            if prepared is None:
                continue
            self.images += 1
            content.append(
                {"type": "image", "data": prepared.data_b64, "mimeType": prepared.mime_type}
            )

        log.info("view_images: %d image(s) from %s", len(content), message_id)
        if not content:
            return _text("The images could not be loaded.")
        note = f"{len(content)} image(s) from message {message_id}."
        if len(sources) > budget:
            note += f" {len(sources) - budget} more skipped: image budget used up."
        return {"content": [{"type": "text", "text": note}, *content]}

    @staticmethod
    def _image_sources(message: discord.Message) -> list[discord.Attachment | str]:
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

    async def _download(self, source: discord.Attachment | str) -> bytes | None:
        try:
            if isinstance(source, discord.Attachment):
                return await source.read()
            return await self._client.http.get_from_cdn(source)
        except discord.HTTPException:
            log.warning("Image download failed")
            return None

    async def load_messages_around(self, args: dict[str, Any]) -> dict[str, Any]:
        message_id = _parse_id(args.get("message_id"))
        if message_id is not None and message_id in self._session.seen_ids:
            return _text("This message is already in the loaded history.")
        if message_id is None or message_id not in self._session.referenced_ids:
            return _text(
                "This ID does not appear in the context as a reply reference or "
                "message link."
            )
        if self.around_calls >= self._config.around_max_calls:
            return _text(
                f"Limit reached: at most {self._config.around_max_calls} excerpts per request."
            )

        self.around_calls += 1
        messages = await self._cache.around(
            self._channel, message_id, self._config.around_radius
        )
        if not any(m.id == message_id for m in messages):
            return _text("The message was not found (maybe deleted).")

        self._session.register(messages)
        log.info("load_messages_around: %s (%d messages)", message_id, len(messages))
        return _text(
            f"Excerpt around {message_id} (older history):\n"
            f"{render_lines(messages)}\n(end of excerpt)"
        )
