from __future__ import annotations

import logging

from claude.service import NoSessionError, QuotaExhaustedError
from utils.replies import send_system
from utils.text import format_reset
from .base import BotCommand, Context

log = logging.getLogger(__name__)


def _tokens(count: int | None) -> str:
    return f"{count / 1000:.0f}k" if count else "?"


async def run(ctx: Context) -> None:
    claude = ctx.bot.claude
    channel = ctx.message.channel
    try:
        async with claude.lock(channel.id), channel.typing():
            result = await claude.compact(channel.id)
    except NoSessionError:
        await send_system(ctx.message, "There is no session in this chat yet.")
        return
    except QuotaExhaustedError as exc:
        reset = format_reset(exc.resets_at)
        await send_system(
            ctx.message,
            f"Claude usage limit reached, available again at {reset}."
            if reset
            else "Claude usage limit reached.",
        )
        return
    except TimeoutError:
        await send_system(ctx.message, "Compacting timed out, the session is unchanged.")
        return
    size = f"{_tokens(result.pre_tokens)} → {_tokens(result.post_tokens)} tokens"
    await send_system(ctx.message, f"Session compacted ({size}).")


COMMAND = BotCommand(
    name="compact",
    usage="/compact",
    summary="summarize the session of this chat",
    details="""\
Replaces the older part of this chat's session with a summary, so the \
following pings send less context and use less of the limits. Claude Code \
also does this on its own when the context is nearly full.
Compacting is one request itself. The session file on disk does not \
shrink, the summary is appended to it.""",
    run=run,
)
