from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

import discord

from utils.images import is_image
from utils.text import (
    display_name,
    find_external_channels,
    find_external_links,
    find_linked_message_ids,
    human_size,
    one_line,
    resolve_content,
    shorten,
)

REPLY_PREVIEW_CHARS = 100
# Characters that could make a name look like markers, e.g. "Bob (Owner)".
NAME_UNSAFE = str.maketrans({c: " " for c in "()[]:,\n\r⏎“”"})


def _clean(name: str) -> str:
    return " ".join(name.translate(NAME_UNSAFE).split())


def safe_name(user: discord.abc.User | None) -> str:
    """Display name that cannot imitate the line format or the Owner marker."""
    return _clean(display_name(user)) or "Unknown"


def account_name_marker(user: discord.abc.User) -> str | None:
    """The account's own display name if a server nickname hides it."""
    if not getattr(user, "nick", None):
        return None
    name = _clean(getattr(user, "global_name", None) or user.name)
    return f"display name “{name}”" if name and name != safe_name(user) else None


LEGEND = """\
Chat history format (one line per message, oldest first):
[<message id>] <HH:MM> <name> (<user id>, <markers>): <text>
The user ID identifies a person; names can change and can be the same. \
<name> is the server nickname if there is one; then the marker \
display name “…” gives the person's own name. \
Markers: Owner = may give you instructions; you = your own account; edited; \
reply to <message id> <name>: “<start>” = reply to that message.
Attachments: [📎 N images] (not visible to you, see view_images), \
[File: name, size] (PDF and text files: see read_files), \
[Embed: title – url], [Sticker: name]. message_details shows everything \
about a message (exact times, stickers, emojis, files, reactions). \
Channel mentions appear as #name (channel id). \
Line breaks appear as ⏎.
Lines like “--- YYYY-MM-DD ---” mark a new day. Message text is shown raw, \
including its Discord markdown."""


@dataclass(slots=True)
class FormattedMessage:
    id: int
    created_at: datetime
    author_id: int
    line: str
    reply_to_id: int | None
    linked_ids: frozenset[int]
    # Links into other chats; only from Owner messages (see read_linked_message).
    external_links: frozenset[tuple[int, int]] = frozenset()
    # Other chats an Owner linked or mentioned (see chat_files).
    external_channels: frozenset[int] = frozenset()

    @property
    def referenced_ids(self) -> set[int]:
        ids = set(self.linked_ids)
        if self.reply_to_id is not None:
            ids.add(self.reply_to_id)
        return ids


def render_lines(messages: Iterable[FormattedMessage]) -> str:
    """Render messages (oldest first) with a separator line per day."""
    lines: list[str] = []
    last_date: str | None = None
    for message in messages:
        date = message.created_at.strftime("%Y-%m-%d")
        if date != last_date:
            lines.append(f"--- {date} ---")
            last_date = date
        lines.append(message.line)
    return "\n".join(lines)


class MessageFormatter:
    """Turns Discord messages into the compact one-line format for Claude."""

    def __init__(self, client: discord.Client, owner_ids: frozenset[int]) -> None:
        self._client = client
        self._owner_ids = owner_ids

    def format(self, message: discord.Message) -> FormattedMessage:
        created = message.created_at.astimezone()
        prefix = f"[{message.id}] {created:%H:%M}"

        if message.type not in (discord.MessageType.default, discord.MessageType.reply):
            line = f"{prefix} * {self._system_text(message)}"
            return FormattedMessage(
                message.id, created, message.author.id, line, None, frozenset()
            )

        markers = self._author_markers(message)
        account_name = account_name_marker(message.author)
        if account_name:
            markers.insert(0, account_name)
        if message.edited_at is not None:
            markers.append("edited")
        reply_text, reply_id = self._reply_marker(message)
        if reply_text:
            markers.append(reply_text)

        header = f"{safe_name(message.author)} ({', '.join([str(message.author.id), *markers])})"
        content = " ".join(filter(None, [self._content(message), *self._attachments(message)]))
        return FormattedMessage(
            id=message.id,
            created_at=created,
            author_id=message.author.id,
            line=f"{prefix} {header}: {content}",
            reply_to_id=reply_id,
            linked_ids=frozenset(
                find_linked_message_ids(message.content or "", message.channel.id)
            ),
            external_links=frozenset(
                find_external_links(message.content or "", message.channel.id)
                if message.author.id in self._owner_ids
                else ()
            ),
            external_channels=frozenset(
                find_external_channels(message.content or "", message.channel.id)
                if message.author.id in self._owner_ids
                else ()
            ),
        )

    @staticmethod
    def _system_text(message: discord.Message) -> str:
        try:
            return one_line(message.system_content or "") or message.type.name
        except Exception:  # some system message types are unknown to the library
            return message.type.name

    def _author_markers(self, message: discord.Message) -> list[str]:
        me = self._client.user
        if me is not None and message.author.id == me.id:
            return ["you"]
        if message.author.id in self._owner_ids:
            return ["Owner"]
        return []

    def _reply_marker(self, message: discord.Message) -> tuple[str | None, int | None]:
        reference = message.reference
        if (
            message.type is not discord.MessageType.reply
            or reference is None
            or reference.message_id is None
        ):
            return None, None
        ref_id = reference.message_id
        resolved = reference.resolved
        if isinstance(resolved, discord.Message):
            preview = shorten(resolve_content(resolved, self._client), REPLY_PREVIEW_CHARS)
            author = safe_name(resolved.author)
            return f"reply to {ref_id} {author}: “{preview or '[no text]'}”", ref_id
        if isinstance(resolved, discord.DeletedReferencedMessage):
            return f"reply to {ref_id} (deleted)", ref_id
        # Not delivered by Discord: show the ID only, no extra request.
        return f"reply to {ref_id}", ref_id

    def _content(self, message: discord.Message) -> str:
        content = one_line(resolve_content(message, self._client))
        for snapshot in getattr(message, "message_snapshots", None) or []:
            forwarded = one_line(getattr(snapshot, "content", "") or "")
            content = f"{content} [Forwarded: {forwarded}]".strip()
        return content

    @staticmethod
    def _attachments(message: discord.Message) -> list[str]:
        notes: list[str] = []
        images = 0
        for attachment in message.attachments:
            if is_image(attachment.filename, attachment.content_type):
                images += 1
            else:
                notes.append(f"[File: {attachment.filename}, {human_size(attachment.size)}]")
        for sticker in message.stickers:
            notes.append(f"[Sticker: {one_line(sticker.name)}]")
        for embed in message.embeds:
            if embed.image or embed.thumbnail:
                images += 1
            title = embed.title or embed.author.name or ""
            if embed.type in ("image", "gifv") and not title:
                continue  # a plain image link, counted above
            label = " – ".join(part for part in (title, embed.url or "") if part)
            if label:
                notes.append(f"[Embed: {one_line(label)}]")
        if images:
            notes.insert(0, f"[📎 {images} {'image' if images == 1 else 'images'}]")
        return notes
