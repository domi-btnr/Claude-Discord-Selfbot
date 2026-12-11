from __future__ import annotations

import importlib
import pkgutil
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import discord

if TYPE_CHECKING:
    from core.bot import DiscordClaudeBot


@dataclass(frozen=True, slots=True)
class Context:
    bot: DiscordClaudeBot
    message: discord.Message
    args: str
    commands: Mapping[str, BotCommand]


@dataclass(frozen=True, slots=True)
class BotCommand:
    name: str
    usage: str
    summary: str
    # Shown by /help <name>; {default} is replaced with the default model.
    details: str
    run: Callable[[Context], Awaitable[None]]


def load_commands() -> dict[str, BotCommand]:
    """Every module in commands/ that exports COMMAND; /help first, then A-Z."""
    found: list[BotCommand] = []
    for module_info in pkgutil.iter_modules([str(Path(__file__).parent)]):
        module = importlib.import_module(f"commands.{module_info.name}")
        command = getattr(module, "COMMAND", None)
        if isinstance(command, BotCommand):
            found.append(command)
    found.sort(key=lambda c: (c.name != "help", c.name))
    return {command.name: command for command in found}
