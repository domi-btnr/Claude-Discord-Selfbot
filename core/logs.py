from __future__ import annotations

import logging
import sys
from collections import deque

FORMAT = "%(asctime)s %(levelname)-8s %(name)s: %(message)s"


class RedactingFormatter(logging.Formatter):
    """Replaces secret values in the formatted output, tracebacks included."""

    def __init__(self, secrets: list[str]) -> None:
        super().__init__(FORMAT)
        self._secrets = [s for s in secrets if len(s) >= 8]

    def format(self, record: logging.LogRecord) -> str:
        text = super().format(record)
        for secret in self._secrets:
            text = text.replace(secret, "[REDACTED]")
        return text


class MemoryHandler(logging.Handler):
    """Keeps the most recent log lines in memory for the /log command."""

    def __init__(self, capacity: int = 500) -> None:
        super().__init__()
        self._lines: deque[str] = deque(maxlen=capacity)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._lines.extend(self.format(record).splitlines())
        except Exception:
            self.handleError(record)

    def tail(self, count: int) -> list[str]:
        return list(self._lines)[-count:]


def setup_logging(level: str, secrets: list[str]) -> MemoryHandler:
    formatter = RedactingFormatter(secrets)
    stream = logging.StreamHandler(sys.stdout)
    memory = MemoryHandler()
    for handler in (stream, memory):
        handler.setFormatter(formatter)

    root = logging.getLogger()
    root.handlers[:] = [stream, memory]
    root.setLevel(level)
    # discord.py-self logs whole gateway payloads on DEBUG.
    logging.getLogger("discord").setLevel(max(logging.INFO, root.level))
    return memory
