from __future__ import annotations

import asyncio
import logging
from typing import Any

import discord

from .formatter import FormattedMessage, MessageFormatter

log = logging.getLogger(__name__)


class ChannelCache:
    """One contiguous run of the newest formatted messages of a channel."""

    def __init__(self, max_size: int) -> None:
        self._max_size = max_size
        self._messages: dict[int, FormattedMessage] = {}

    def __len__(self) -> int:
        return len(self._messages)

    def __contains__(self, message_id: int) -> bool:
        return message_id in self._messages

    @property
    def newest_id(self) -> int | None:
        return max(self._messages, default=None)

    @property
    def oldest_id(self) -> int | None:
        return min(self._messages, default=None)

    def get(self, message_id: int) -> FormattedMessage | None:
        return self._messages.get(message_id)

    def add(self, messages: list[FormattedMessage]) -> None:
        for message in messages:
            self._messages[message.id] = message
        for message_id in sorted(self._messages)[: max(0, len(self) - self._max_size)]:
            del self._messages[message_id]

    def replace(self, message: FormattedMessage) -> None:
        if message.id in self._messages:
            self._messages[message.id] = message

    def remove(self, message_id: int) -> None:
        self._messages.pop(message_id, None)

    def clear(self) -> None:
        self._messages.clear()

    def last(self, count: int) -> list[FormattedMessage]:
        return [self._messages[i] for i in sorted(self._messages)[-count:]]

    def after(self, message_id: int) -> list[FormattedMessage]:
        return [self._messages[i] for i in sorted(self._messages) if i > message_id]

    def author_ids(self) -> set[int]:
        return {message.author_id for message in self._messages.values()}

    def external_links(self) -> set[tuple[int, int]]:
        return {link for message in self._messages.values() for link in message.external_links}

    def external_channels(self) -> set[int]:
        return {c for message in self._messages.values() for c in message.external_channels}

    def before(self, message_id: int, count: int) -> list[FormattedMessage]:
        ids = [i for i in sorted(self._messages) if i < message_id][-count:]
        return [self._messages[i] for i in ids]


class MessageCache:
    """Per-channel message caches plus all history requests to Discord.

    Requests are serialized through one lock so they never run in parallel;
    discord.py-self handles 429 retries itself.
    """

    def __init__(
        self, formatter: MessageFormatter, history_start: int, history_max: int
    ) -> None:
        self.formatter = formatter
        self._history_start = history_start
        self._history_max = history_max
        self._channels: dict[int, ChannelCache] = {}
        self._lock = asyncio.Lock()

    def channel(self, channel_id: int) -> ChannelCache:
        if channel_id not in self._channels:
            self._channels[channel_id] = ChannelCache(self._history_max)
        return self._channels[channel_id]

    def author_of(self, channel_id: int, message_id: int) -> int | None:
        cache = self._channels.get(channel_id)
        message = cache.get(message_id) if cache else None
        return message.author_id if message else None

    async def _history(self, channel: Any, **kwargs: Any) -> list[discord.Message]:
        async with self._lock:
            messages = [m async for m in channel.history(**kwargs)]
        log.debug("Fetched %d messages from %s", len(messages), channel.id)
        return sorted(messages, key=lambda m: m.id)

    def _format(self, messages: list[discord.Message]) -> list[FormattedMessage]:
        return [self.formatter.format(m) for m in messages]

    async def fetch_message(self, channel: Any, message_id: int) -> discord.Message:
        async with self._lock:
            return await channel.fetch_message(message_id)

    async def sync_until(self, channel: Any, trigger: discord.Message) -> ChannelCache:
        """Bring the cache up to date, up to and including the trigger.

        Only messages after the newest cached one are fetched. If more than
        history_max are missing, the cache starts over with the last
        history_start messages.
        """
        cache = self.channel(channel.id)
        newest = cache.newest_id
        if newest is not None and trigger.id <= newest:
            cache.replace(self.formatter.format(trigger))
            return cache

        if newest is not None:
            missing = await self._history(
                channel,
                limit=self._history_max + 1,
                after=discord.Object(id=newest),
                before=discord.Object(id=trigger.id),
                oldest_first=True,
            )
            if len(missing) <= self._history_max:
                cache.add(self._format([*missing, trigger]))
                return cache
            log.info("Too many new messages in %s, resetting its cache", channel.id)
            cache.clear()

        recent = await self._history(
            channel, limit=self._history_start - 1, before=discord.Object(id=trigger.id)
        )
        cache.add(self._format([*recent, trigger]))
        return cache

    async def older(self, channel: Any, before_id: int, count: int) -> list[FormattedMessage]:
        """Up to ``count`` messages older than ``before_id``, cache first."""
        cache = self.channel(channel.id)
        cached = cache.before(before_id, count)
        if len(cached) == count:
            return cached

        boundary = cached[0].id if cached else before_id
        extends_cache = cache.oldest_id is not None and boundary <= cache.oldest_id
        fetched = self._format(
            await self._history(
                channel, limit=count - len(cached), before=discord.Object(id=boundary)
            )
        )
        if extends_cache:
            cache.add(fetched)
        return fetched + cached

    async def around(self, channel: Any, message_id: int, radius: int) -> list[FormattedMessage]:
        messages = await self._history(
            channel, limit=radius * 2 + 1, around=discord.Object(id=message_id)
        )
        return self._format(messages)

    def on_edit(self, message: discord.Message) -> None:
        cache = self._channels.get(message.channel.id)
        if cache is not None and message.id in cache:
            cache.replace(self.formatter.format(message))

    def on_delete(self, channel_id: int, message_ids: set[int]) -> None:
        cache = self._channels.get(channel_id)
        if cache is not None:
            for message_id in message_ids:
                cache.remove(message_id)
