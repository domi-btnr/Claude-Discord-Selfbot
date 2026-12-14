from __future__ import annotations

import time

from utils.replies import send_system
from utils.text import format_reset
from .base import BotCommand, Context

STATUS_LABELS = {"allowed_warning": "close to the limit", "rejected": "limit reached"}
WINDOW_LABELS = {
    "five_hour": "5-hour window",
    "seven_day": "Weekly",
    "seven_day_opus": "Weekly (Opus)",
    "seven_day_sonnet": "Weekly (Sonnet)",
    "seven_day_overage_included": "Weekly (incl. extra usage)",
}


async def run(ctx: Context) -> None:
    claude = ctx.bot.claude
    lines = ["### Claude usage"]

    # Claude only reports plan usage alongside a request, so this shows
    # what the last request saw instead of spending usage on a new one.
    newest = 0.0
    for window, (info, seen_at) in sorted(claude.rate_limits.items()):
        details = []
        if info.utilization is not None:
            details.append(f"{info.utilization:.0%} used")
        if status := STATUS_LABELS.get(info.status):
            details.append(status)
        if reset := format_reset(info.resets_at):
            details.append(f"resets {reset}")
        label = WINDOW_LABELS.get(window, window.replace("_", " "))
        lines.append(f"{label}: {', '.join(details) or 'ok'}")
        newest = max(newest, seen_at)
    if not claude.rate_limits:
        lines.append("No plan usage yet, Claude reports it with each request.")

    session = claude.current_session(ctx.message.channel.id)
    if session is not None and session.cost_usd:
        lines.append(f"This chat: ${session.cost_usd:.2f}")
    lines.append(f"Since start: ${claude.spend_total:.2f}")

    if newest:
        minutes = int((time.time() - newest) // 60)
        lines.append(f"-# Limits as of the last request, {minutes} min ago.")
    lines.append("-# Cost is an estimate at API prices, your plan is not billed per request.")
    await send_system(ctx.message, "\n".join(lines))


COMMAND = BotCommand(
    name="usage",
    usage="/usage",
    summary="plan usage and estimated cost",
    details="""\
Shows the plan limits (5-hour window, weekly) as reported with the last \
request. Claude only reports them alongside a request, so right after a \
restart there is nothing to show yet.
Also shows the estimated cost of this chat's current session (kept across \
restarts) and of all requests since the bot started. That is \
what the requests would cost at API prices; your plan is not billed per \
request.""",
    run=run,
)
