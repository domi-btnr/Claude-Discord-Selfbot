from __future__ import annotations

from utils.replies import send_system
from .base import BotCommand, Context


async def run(ctx: Context) -> None:
    claude = ctx.bot.claude
    async with claude.lock(ctx.message.channel.id):
        cleared = await claude.reset(ctx.message.channel.id)
    await send_system(
        ctx.message,
        "Session cleared, the next ping starts fresh. `/resume` brings it back."
        if cleared
        else "There is no session in this chat yet.",
    )


COMMAND = BotCommand(
    name="reset",
    usage="/reset",
    summary="start a new session in this chat",
    details="""\
Ends the Claude session of this chat, so the next ping starts fresh with \
only the recent messages. Useful when the topic changes or the context got \
long, which makes every ping heavier on the limits. The old session can be \
brought back with `/resume`. Other chats keep their sessions.""",
    run=run,
)
