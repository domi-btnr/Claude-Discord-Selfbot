from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}


class ConfigError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Config:
    discord_token: str
    owner_ids: frozenset[int]
    allowed_channel_ids: frozenset[int]
    claude_model: str
    history_start: int
    history_step: int
    history_max: int
    around_radius: int
    around_max_calls: int
    max_images_per_request: int
    session_retention_days: float
    session_max_age_days: float
    log_level: str
    claude_workdir: Path
    state_file: Path
    memory_dir: Path
    # Per-chat file folders; outside ~/.claude, which Claude Code protects.
    files_dir: Path
    max_turns: int
    request_timeout: int
    max_parallel: int

    def __repr__(self) -> str:
        # Keep the token out of logs and tracebacks.
        return (
            f"Config(owner_ids={sorted(self.owner_ids)}, "
            f"allowed_channel_ids={sorted(self.allowed_channel_ids)}, "
            f"model={self.claude_model!r}, "
            f"history={self.history_start}/{self.history_step}/{self.history_max}, "
            f"workdir={str(self.claude_workdir)!r})"
        )

    __str__ = __repr__


def _get(name: str, default: str | None = None) -> str:
    value = os.environ.get(name, "").strip()
    if value:
        return value
    if default is None:
        raise ConfigError(f"{name} is not set (see .env.example)")
    return default


def _get_int(name: str, default: int, minimum: int = 1, maximum: int | None = None) -> int:
    raw = _get(name, str(default))
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from None
    if value < minimum:
        raise ConfigError(f"{name} must be >= {minimum}, got {value}")
    if maximum is not None and value > maximum:
        raise ConfigError(f"{name} must be <= {maximum}, got {value}")
    return value


def _get_float(name: str, default: float) -> float:
    raw = _get(name, str(default))
    try:
        value = float(raw)
    except ValueError:
        raise ConfigError(f"{name} must be a number, got {raw!r}") from None
    if value <= 0:
        raise ConfigError(f"{name} must be > 0, got {value}")
    return value


def _get_ids(name: str, required: bool) -> frozenset[int]:
    parts = [p.strip() for p in os.environ.get(name, "").split(",") if p.strip()]
    for part in parts:
        if not part.isdigit():
            raise ConfigError(f"{name} must be comma-separated numeric IDs, got {part!r}")
    if required and not parts:
        raise ConfigError(f"{name} must contain at least one ID")
    return frozenset(int(p) for p in parts)


def load_config() -> Config:
    """Read the environment (plus a local .env) into a validated Config.

    The Discord token is removed from os.environ afterwards, because the
    Agent SDK passes the whole environment on to the Claude Code CLI.
    """
    load_dotenv(override=False)

    if os.environ.get("ANTHROPIC_API_KEY", "").strip():
        raise ConfigError(
            "ANTHROPIC_API_KEY is set. It would take precedence over "
            "CLAUDE_CODE_OAUTH_TOKEN and bill the API instead of your Claude "
            "plan. Remove it from the environment and from .env."
        )
    _get("CLAUDE_CODE_OAUTH_TOKEN")

    discord_token = _get("DISCORD_USER_TOKEN")
    os.environ.pop("DISCORD_USER_TOKEN", None)

    history_max = _get_int("HISTORY_MAX", 250)
    log_level = _get("LOG_LEVEL", "INFO").upper()
    if log_level not in LOG_LEVELS:
        raise ConfigError(f"LOG_LEVEL must be one of {sorted(LOG_LEVELS)}")
    workdir = Path(_get("CLAUDE_WORKDIR", str(Path.home() / "claude-discord-selfbot-workdir")))
    # Next to the session files, so both live in the same Docker volume.
    claude_dir = Path(_get("CLAUDE_CONFIG_DIR", str(Path.home() / ".claude")))

    return Config(
        discord_token=discord_token,
        owner_ids=_get_ids("OWNER_IDS", required=True),
        allowed_channel_ids=_get_ids("ALLOWED_CHANNEL_IDS", required=False),
        claude_model=_get("CLAUDE_MODEL", "sonnet"),
        history_start=_get_int("HISTORY_START", 50, maximum=history_max),
        history_step=_get_int("HISTORY_STEP", 50, maximum=history_max),
        history_max=history_max,
        # history(around=...) returns at most 100 messages.
        around_radius=_get_int("AROUND_RADIUS", 10, maximum=49),
        around_max_calls=_get_int("AROUND_MAX_CALLS", 3),
        max_images_per_request=_get_int("MAX_IMAGES_PER_REQUEST", 10),
        session_retention_days=_get_float("SESSION_RETENTION_DAYS", 7),
        session_max_age_days=_get_float("SESSION_MAX_AGE_DAYS", 14),
        log_level=log_level,
        claude_workdir=workdir.expanduser().resolve(),
        state_file=claude_dir.expanduser().resolve() / "discord-selfbot-sessions.json",
        memory_dir=claude_dir.expanduser().resolve() / "memory",
        files_dir=Path(_get("FILES_DIR", str(Path.home() / "claude-discord-selfbot-files")))
        .expanduser()
        .resolve(),
        max_turns=_get_int("CLAUDE_MAX_TURNS", 15),
        request_timeout=_get_int("CLAUDE_TIMEOUT_SECONDS", 300),
        max_parallel=_get_int("CLAUDE_MAX_PARALLEL", 2, maximum=10),
    )
