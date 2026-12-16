from __future__ import annotations

import io
import logging
import re

import discord

from claude.memory import SCOPE_LIMITS, ScopeRef, scopes_for
from utils.markdown import escape
from utils.replies import send_system
from .base import BotCommand, Context

log = logging.getLogger(__name__)

MAX_MESSAGE_CHARS = 1800
MAX_UPLOAD_BYTES = 64 * 1024
SCOPE_FILE_RE = re.compile(r"^(chat|server|global)\b", re.IGNORECASE)


def _chunks(lines: list[str]) -> list[str]:
    chunks: list[str] = []
    current = ""
    for line in lines:
        if current and len(current) + len(line) + 1 > MAX_MESSAGE_CHARS:
            chunks.append(current)
            current = ""
        current = f"{current}\n{line}" if current else line
    return [*chunks, current] if current else chunks


def _private(ctx: Context) -> bool:
    return isinstance(ctx.message.channel, discord.DMChannel)


def _scopes(ctx: Context, wanted: str) -> list[ScopeRef] | str:
    """The scopes this chat may show or edit, or why not."""
    refs = {ref.scope: ref for ref in scopes_for(ctx.message.channel)}
    if not _private(ctx):
        refs.pop("global")
    wanted = wanted.strip().lower()
    if not wanted:
        return list(refs.values())
    if wanted in refs:
        return [refs[wanted]]
    if wanted == "global":
        return "Global notes can only be viewed and edited in a DM."
    if wanted == "server":
        return "This chat is not on a server."
    return "Use chat, server or global."


def _scope_lines(ctx: Context, ref: ScopeRef) -> list[str]:
    memory = ctx.bot.claude.memory
    notes = memory.notes(ref)
    lines = [f"**{escape(ref.label)}** ({memory.used(ref)}/{SCOPE_LIMITS[ref.scope]} chars)"]
    lines += [f"`M{note.id}` {escape(note.text)}" for note in notes] or ["-# none"]
    return lines


async def _list(ctx: Context) -> None:
    lines = ["### Memory"]
    for ref in scopes_for(ctx.message.channel):
        if ref.scope == "global" and not _private(ctx):
            count = len(ctx.bot.claude.memory.notes(ref))
            lines += [f"**{ref.label}**", f"-# {count} note(s), shown only in a DM"]
            continue
        lines += _scope_lines(ctx, ref)
    lines.append(
        "-# Claude keeps these notes itself. `/memory forget M12` deletes one, "
        "`/memory view` sends them as files to edit."
    )
    for chunk in _chunks(lines):
        await send_system(ctx.message, chunk)


async def _forget(ctx: Context, value: str) -> None:
    claude = ctx.bot.claude
    channel = ctx.message.channel
    digits = re.sub(r"\D", "", value)
    async with claude.lock(channel.id):
        found = claude.memory.find(scopes_for(channel), int(digits)) if digits else None
        if found is None or not claude.memory.remove(*found):
            await send_system(ctx.message, "No such note in the memory this chat sees.")
            return
        await claude.memory.save()
    ref, note = found
    log.info("Memory: M%d in %s deleted by command", note.id, ref.key)
    await send_system(ctx.message, f"Deleted `M{note.id}`.")


async def _view(ctx: Context, wanted: str) -> None:
    refs = _scopes(ctx, wanted)
    if isinstance(refs, str):
        await send_system(ctx.message, refs)
        return
    memory = ctx.bot.claude.memory
    files = [
        discord.File(io.BytesIO(memory.render(ref).encode()), filename=f"{ref.scope}.md")
        for ref in refs
    ]
    await send_system(
        ctx.message,
        "Edit a file and send it back with `/memory edit`; the file name says which "
        "memory it replaces.",
        files,
    )


async def _edit(ctx: Context, wanted: str) -> None:
    wanted = wanted.strip()
    attachments = ctx.message.attachments
    if not attachments:
        await send_system(
            ctx.message, "Attach the edited file(s) from `/memory view` to `/memory edit`."
        )
        return
    if wanted and len(attachments) > 1:
        await send_system(ctx.message, "With a scope given, attach exactly one file.")
        return

    jobs: list[tuple[ScopeRef, discord.Attachment]] = []
    for attachment in attachments:
        match = SCOPE_FILE_RE.match(attachment.filename)
        scope = wanted or (match.group(1) if match else "")
        if not scope:
            await send_system(
                ctx.message,
                f"`{attachment.filename}`: name the file chat.md, server.md or global.md, "
                "or give the scope: `/memory edit chat`.",
            )
            return
        refs = _scopes(ctx, scope)
        if isinstance(refs, str):
            await send_system(ctx.message, f"`{attachment.filename}`: {refs}")
            return
        if attachment.size > MAX_UPLOAD_BYTES:
            await send_system(ctx.message, f"`{attachment.filename}` is too large.")
            return
        jobs.append((refs[0], attachment))
    if len({ref.key for ref, _ in jobs}) < len(jobs):
        await send_system(ctx.message, "Two files are for the same memory.")
        return

    contents: list[str] = []
    for ref, attachment in jobs:
        try:
            contents.append((await attachment.read()).decode("utf-8-sig"))
        except UnicodeDecodeError:
            await send_system(ctx.message, f"`{attachment.filename}` is not a text file.")
            return

    claude = ctx.bot.claude
    lines: list[str] = []
    async with claude.lock(ctx.message.channel.id):
        for (ref, attachment), content in zip(jobs, contents):
            result = claude.memory.replace(ref, content, ctx.message.channel.id)
            if isinstance(result, str):
                lines.append(f"{ref.label}: not changed. {result}")
                continue
            count, added, removed = result
            lines.append(
                f"{ref.label}: {count} note(s), {added} new, {removed} removed."
            )
            log.info("Memory: %s replaced by command (%d notes)", ref.key, count)
        await claude.memory.save()
    await send_system(ctx.message, "\n".join(lines))


async def run(ctx: Context) -> None:
    command, _, rest = ctx.args.strip().partition(" ")
    command = command.lower()
    if command == "forget":
        await _forget(ctx, rest)
    elif command == "view":
        await _view(ctx, rest)
    elif command == "edit":
        await _edit(ctx, rest)
    else:
        await _list(ctx)


COMMAND = BotCommand(
    name="memory",
    usage="/memory [view|edit|forget]",
    summary="show, edit or delete Claude's long-term notes",
    details="""\
Claude keeps short notes that outlive sessions, in three scopes: this \
chat, this server and global. It saves, updates and deletes them itself; \
new sessions start with them. Global notes are only shown and edited in a DM.
`/memory` lists the notes this chat sees.
`/memory view [chat|server|global]` sends them as Markdown files.
`/memory edit [chat|server|global]` with the edited file(s) attached \
replaces those notes: change a line's text, delete a line, or add \
`- new note`. The file name (chat.md, server.md, global.md) picks the \
memory unless a scope is given.
`/memory forget M12` deletes one note.""",
    run=run,
)
