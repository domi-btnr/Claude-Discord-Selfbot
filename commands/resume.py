from __future__ import annotations

import asyncio
import logging

import discord

from claude.sessions import SessionState
from utils.markdown import escape, system_message
from utils.replies import react, send_system
from utils.text import format_reset
from .base import BotCommand, Context

log = logging.getLogger(__name__)

NUMBER_EMOJIS = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣"]
SELECTION_TIMEOUT = 120


async def run(ctx: Context) -> None:
    claude = ctx.bot.claude
    channel_id = ctx.message.channel.id
    sessions = await claude.resumable(channel_id)
    if not sessions:
        await send_system(
            ctx.message,
            "There are no earlier sessions in this chat. `/reset` moves the current one here.",
        )
        return

    if ctx.args.strip().isdigit():
        index = int(ctx.args) - 1
        if not 0 <= index < len(sessions):
            await send_system(ctx.message, f"Pick a number from 1 to {len(sessions)}.")
            return
        await _resume(ctx, sessions[index])
        return

    lines = ["### Earlier sessions"]
    for emoji, session in zip(NUMBER_EMOJIS, sessions):
        started = format_reset(int(session.created_at))
        used = format_reset(int(session.last_used))
        lines.append(f"{emoji} “{escape(session.title)}”")
        lines.append(f"-# started {started}, last used {used}")
    lines.append(
        f"-# React with a number within {SELECTION_TIMEOUT // 60} min to continue it, "
        "or use `/resume <number>`."
    )
    picker = await send_system(ctx.message, "\n".join(lines))
    if picker is None:
        return
    choices = NUMBER_EMOJIS[: len(sessions)]
    for emoji in choices:
        if not await react(picker, emoji):
            break

    def is_choice(payload: discord.RawReactionActionEvent) -> bool:
        # Only the person who asked can pick, every other reaction is ignored.
        return (
            payload.message_id == picker.id
            and payload.user_id == ctx.message.author.id
            and str(payload.emoji) in choices
        )

    try:
        payload = await ctx.bot.wait_for(
            "raw_reaction_add", check=is_choice, timeout=SELECTION_TIMEOUT
        )
    except asyncio.TimeoutError:
        try:
            await picker.edit(content=system_message("\n".join([*lines, "-# Expired."])))
        except discord.HTTPException:
            pass
        return
    await _resume(ctx, sessions[choices.index(str(payload.emoji))])


async def _resume(ctx: Context, session: SessionState) -> None:
    claude = ctx.bot.claude
    channel_id = ctx.message.channel.id
    async with claude.lock(channel_id):
        if session not in await claude.resumable(channel_id):
            await send_system(ctx.message, "That session is no longer available.")
            return
        await claude.resume(channel_id, session)
    log.info("Resumed session %s in %s", session.session_id, channel_id)
    await send_system(
        ctx.message,
        f"Resumed “{escape(session.title)}”, the next ping continues it. "
        "The previous session moved to `/resume`.",
    )


COMMAND = BotCommand(
    name="resume",
    usage="/resume [number]",
    summary="continue an earlier session of this chat",
    details=f"""\
Lists up to {len(NUMBER_EMOJIS)} earlier sessions of this chat (ended by \
`/reset` or by switching). React with the number to continue one; only \
your reaction counts. `/resume 2` picks directly.
Sessions past the maximum age or not used for the retention period are \
not listed.""",
    run=run,
)
