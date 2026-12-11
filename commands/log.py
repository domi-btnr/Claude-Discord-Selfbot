from __future__ import annotations

from utils.replies import send_reply, send_system
from utils.splitting import DISCORD_LIMIT
from .base import BotCommand, Context

DEFAULT_LINES = 20
MAX_LINES = 100
MAX_LINE_LENGTH = 300


async def run(ctx: Context) -> None:
    count = int(ctx.args) if ctx.args.isdigit() else DEFAULT_LINES
    count = max(1, min(count, MAX_LINES))
    lines = [
        line[:MAX_LINE_LENGTH].replace("```", "'''")
        for line in ctx.bot.log_buffer.tail(count)
    ]
    # Drop the oldest lines until the code block fits into one message.
    while lines and len("\n".join(lines)) > DISCORD_LIMIT - len("```\n\n```"):
        lines.pop(0)
    if not lines:
        await send_system(ctx.message, "The log is empty.")
        return
    await send_reply(ctx.message, ["```\n" + "\n".join(lines) + "\n```"])


COMMAND = BotCommand(
    name="log",
    usage="/log [lines]",
    summary="last log lines",
    details=f"""\
Shows the last log lines as a code block, `/log 50` for more \
(default {DEFAULT_LINES}, max {MAX_LINES}, shortened to one message). \
Tokens are redacted.""",
    run=run,
)
