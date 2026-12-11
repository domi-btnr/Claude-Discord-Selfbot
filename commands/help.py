from __future__ import annotations

from utils.replies import send_system
from .base import BotCommand, Context


async def run(ctx: Context) -> None:
    command = ctx.commands.get(ctx.args.strip().lower().lstrip("/"))
    if command is not None:
        details = command.details.format(default=f"`{ctx.bot.config.claude_model}`")
        await send_system(ctx.message, f"### `{command.usage}`\n{details}")
        return
    lines = ["### Commands", "-# With or without mentioning me."]
    lines += [f"`{c.usage}` – {c.summary}" for c in ctx.commands.values()]
    lines.append("-# `/help <command>` for details, e.g. `/help model`")
    await send_system(ctx.message, "\n".join(lines))


COMMAND = BotCommand(
    name="help",
    usage="/help [command]",
    summary="this list",
    details="""\
Lists all commands. `/help <command>` explains one command, e.g. `/help model`.
Commands work with or without mentioning me and never reach the model.""",
    run=run,
)
