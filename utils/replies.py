from __future__ import annotations

import logging
import re
from pathlib import Path

import discord

from .markdown import system_message
from .splitting import DISCORD_LIMIT
from .text import USER_MENTION_RE

log = logging.getLogger(__name__)

NO_PINGS = discord.AllowedMentions.none()
MAX_PINGS = 5

# Emoji and sticker images are the only links that may show a preview.
ASSET_URL_RE = re.compile(
    r"https://(?:cdn|media)\.discordapp\.(?:com|net)/(?:emojis|stickers)/\d+\.\w+"
    r"(?:\?[^\s<>()]*)?"
)
URL_RE = re.compile(r"(?<!<)https?://[^\s<>()\[\]]+")
CODE_RE = re.compile(r"```.*?```|`[^`\n]*`", re.DOTALL)
TRAILING = ".,!?;:'\"”"


def _wrap_links(text: str) -> str:
    def wrap(match: re.Match[str]) -> str:
        core = match.group(0).rstrip(TRAILING)
        tail = match.group(0)[len(core):]
        return match.group(0) if ASSET_URL_RE.fullmatch(core) else f"<{core}>{tail}"

    return URL_RE.sub(wrap, text)


def with_previews(part: str) -> tuple[str, bool]:
    """(text, suppress_embeds): emoji/sticker image links keep their preview.

    Every other link of such a message gets <…>, which hides its preview
    while the message itself allows embeds.
    """
    if not ASSET_URL_RE.search(part):
        return part, True
    pieces: list[str] = []
    position = 0
    for code in CODE_RE.finditer(part):
        pieces += [_wrap_links(part[position:code.start()]), code.group(0)]
        position = code.end()
    pieces.append(_wrap_links(part[position:]))
    return "".join(pieces), False


def reply_pings(text: str, allowed_ids: set[int]) -> discord.AllowedMentions:
    """User pings Claude wrote, limited to people from the chat; never roles or @everyone."""
    ids = [int(i) for i in USER_MENTION_RE.findall(text)]
    users = [discord.Object(id=i) for i in dict.fromkeys(ids) if i in allowed_ids]
    return discord.AllowedMentions(
        everyone=False, roles=False, replied_user=False, users=users[:MAX_PINGS]
    )


class ReplyError(Exception):
    """Posting failed after ``sent`` of the parts went out."""

    def __init__(self, sent: int, cause: discord.HTTPException) -> None:
        super().__init__(str(cause))
        self.sent = sent
        self.cause = cause

    @property
    def files_too_large(self) -> bool:
        return self.cause.status == 413 or self.cause.code == 40005


def _files(files: list[Path | discord.File] | None) -> list[discord.File]:
    return [
        f if isinstance(f, discord.File) else discord.File(f, filename=f.name)
        for f in files or []
    ]


async def send_reply(
    message: discord.Message,
    parts: list[str],
    pings: discord.AllowedMentions = NO_PINGS,
    files: list[Path | discord.File] | None = None,
) -> discord.Message:
    """First part as a reply without pinging the author (with any files), the
    rest right after it. Raises ReplyError."""
    first, *rest = [with_previews(part) for part in parts]
    try:
        sent = await message.reply(
            first[0],
            mention_author=False,
            allowed_mentions=pings,
            suppress_embeds=first[1],
            files=_files(files),
        )
    except discord.HTTPException as exc:
        raise ReplyError(0, exc) from exc
    for number, (text, suppress) in enumerate(rest, start=1):
        try:
            await message.channel.send(text, allowed_mentions=pings, suppress_embeds=suppress)
        except discord.HTTPException as exc:
            raise ReplyError(number, exc) from exc
    return sent


def quote(text: str) -> str:
    quoted = system_message(text)
    if len(quoted) > DISCORD_LIMIT:
        quoted = quoted[: DISCORD_LIMIT - 4].rsplit("\n", 1)[0] + "\n> …"
    return quoted


async def send_system(
    message: discord.Message, text: str, files: list[discord.File] | None = None
) -> discord.Message | None:
    """A non-AI status message (English, block quote). None if it failed."""
    try:
        return await send_reply(message, [quote(text)], files=list(files or []))
    except ReplyError as exc:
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
    message: discord.Message,
    reason: str,
    reply_parts: list[str] | None = None,
    files: list[Path] | None = None,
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
        return
    if files:
        try:
            await dm.send(files=_files(files))
        except discord.HTTPException as exc:
            log.warning("Could not send the files by DM: %s", exc)
            try:
                await dm.send(quote("The files could not be sent either."))
            except discord.HTTPException:
                pass
