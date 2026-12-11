from __future__ import annotations

import logging
import os
import sys

from core.bot import DiscordClaudeBot
from core.config import ConfigError, load_config
from core.logs import setup_logging


def main() -> int:
    try:
        config = load_config()
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    secrets = [config.discord_token, os.environ.get("CLAUDE_CODE_OAUTH_TOKEN", "")]
    log_buffer = setup_logging(config.log_level, secrets)
    logging.getLogger(__name__).info("Starting with %s", config)

    bot = DiscordClaudeBot(config, log_buffer)
    bot.run(config.discord_token, log_handler=None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
