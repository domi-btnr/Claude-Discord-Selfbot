from __future__ import annotations

import logging
import re

from utils.replies import send_system
from .base import BotCommand, Context

log = logging.getLogger(__name__)

# Claude Code aliases ("sonnet", "opus[1m]", ...) or full model IDs.
MODEL_RE = re.compile(r"^(?:(?:sonnet|opus|haiku|fable|best)(?:\[1m\])?|claude-[a-z0-9.-]+)$")


async def run(ctx: Context) -> None:
    claude = ctx.bot.claude
    default = ctx.bot.config.claude_model
    name = ctx.args.strip().lower()
    if not name:
        note = "" if claude.model == default else f" (default: `{default}`)"
        await send_system(ctx.message, f"Current model: `{claude.model}`{note}")
        return
    if name == "default":
        name = default
    if not MODEL_RE.match(name):
        await send_system(
            ctx.message,
            f"Unknown model `{name}`. Use sonnet, opus, haiku, fable, best, "
            "default or a full model ID.",
        )
        return
    log.info("Model switched from %s to %s", claude.model, name)
    claude.model = name
    await send_system(ctx.message, f"Model switched to `{name}` until the next restart.")


COMMAND = BotCommand(
    name="model",
    usage="/model [name]",
    summary="show or switch the model",
    details="""\
`/model` shows the current model, `/model <name>` switches it until the \
next restart (the .env stays unchanged).
`sonnet` – fast, light on the limits, good default
`opus` – stronger reasoning, uses the limits much faster
`haiku` – fastest and lightest, for simple questions
`fable` – heaviest model, for the hardest research only
`best` – fable if available, otherwise opus
`opus[1m]`, `sonnet[1m]` – with a 1M token context window
`default` – back to {default}
A full model ID like `claude-opus-5-5` works too. If the plan does not \
include a model, the ping fails and I switch back to {default}.""",
    run=run,
)
