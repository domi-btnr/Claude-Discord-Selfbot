"""A private file folder per chat that Claude can read and write.

read_files saves attachments there, and Claude may write its own files there
(e.g. a Markdown comparison) and attach them with send_file. Read, Write and
Edit are the only built-in file tools enabled; the allow rules and a
PreToolUse hook both limit them to the current chat's folder. The hook
resolves symlinks, so other chats' folders and paths like /proc/self/environ
(which holds the OAuth token) are always denied. The folders live in the
data volume, not in RAM, and files are deleted after some hours unused.
"""

from __future__ import annotations

import logging
import os
import re
import time
from pathlib import Path
from typing import Any

from claude_agent_sdk import HookMatcher

log = logging.getLogger(__name__)

FILE_TOOLS = ("Read", "Write", "Edit")
FILE_RETENTION_HOURS = 6
MAX_TOTAL_BYTES = 500 * 1024 * 1024
# A Read result holds a PDF's base64 twice and the API accepts at most
# 32 MB per request, so larger PDFs only get their text extracted.
MAX_READ_PDF_BYTES = 10 * 1024 * 1024
UNSAFE_CHARS_RE = re.compile(r"[\x00-\x1f/\\]+")


def safe_filename(filename: str) -> str:
    """The original name, minus path separators and control characters."""
    name = UNSAFE_CHARS_RE.sub("_", filename).strip(" .")
    return name[-150:] or "file"


class ChatFolder:
    def __init__(self, root: Path, channel_id: int) -> None:
        self.path = root.resolve() / str(channel_id)

    def ensure(self) -> None:
        self.path.mkdir(mode=0o700, parents=True, exist_ok=True)

    def attachment_path(self, attachment_id: int, filename: str) -> Path:
        # One folder per attachment keeps the original name without collisions.
        return self.path / "attachments" / str(attachment_id) / safe_filename(filename)

    def save(self, path: Path, raw: bytes) -> None:
        """Blocking."""
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.write_bytes(raw)

    def existing_file(self, file_path: str) -> Path | None:
        """The resolved file if it exists inside this folder."""
        if not file_path or not os.path.isabs(file_path):
            return None
        try:
            path = Path(file_path).resolve(strict=True)
        except (OSError, RuntimeError):
            return None
        return path if path.is_relative_to(self.path) and path.is_file() else None

    def allow_rules(self) -> list[str]:
        # "//" marks an absolute path in permission rules.
        return [f"{tool}(/{self.path}/**)" for tool in FILE_TOOLS]

    def blocked_reason(self, tool: str, file_path: str) -> str | None:
        if not file_path or not os.path.isabs(file_path):
            return f"use an absolute path inside {self.path}"
        if tool == "Read":
            path = self.existing_file(file_path)
            if path is None:
                return (
                    f"only existing files inside {self.path} can be read (files are "
                    f"deleted after {FILE_RETENTION_HOURS} hours unused, use read_files again)"
                )
            if path.suffix.lower() == ".pdf" and path.stat().st_size > MAX_READ_PDF_BYTES:
                return "PDFs over 10 MB cannot be read, use the text from read_files"
            os.utime(path)  # counts as use for the cleanup
            return None
        try:
            path = Path(file_path).resolve()
        except (OSError, RuntimeError):
            return "invalid path"
        if not path.is_relative_to(self.path) or path == self.path or path.is_dir():
            return f"files can only be written inside {self.path}"
        return None

    def hook(self) -> HookMatcher:
        async def guard(
            input_data: dict[str, Any], tool_use_id: str | None, context: Any
        ) -> dict[str, Any]:
            tool = str(input_data.get("tool_name", ""))
            file_path = str(input_data.get("tool_input", {}).get("file_path", ""))
            reason = self.blocked_reason(tool, file_path)
            if reason is None:
                return {}
            log.warning("Blocked %s of %r: %s", tool, file_path, reason)
            return {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": f"Blocked: {reason}.",
                }
            }

        return HookMatcher(matcher="|".join(FILE_TOOLS), hooks=[guard])


def cleanup_files(root: Path) -> int:
    """Blocking. Delete files unused for the retention period, then the oldest
    ones while all chats together use more than MAX_TOTAL_BYTES."""
    if not root.is_dir():
        return 0
    cutoff = time.time() - FILE_RETENTION_HOURS * 3600
    files = sorted(
        (p for p in root.rglob("*") if p.is_file() and not p.is_symlink()),
        key=lambda p: p.stat().st_mtime,
    )
    total = sum(p.stat().st_size for p in files)
    deleted = 0
    for path in files:
        if path.stat().st_mtime >= cutoff and total <= MAX_TOTAL_BYTES:
            break
        total -= path.stat().st_size
        path.unlink(missing_ok=True)
        deleted += 1
    for directory in sorted((p for p in root.rglob("*") if p.is_dir()), reverse=True):
        try:
            directory.rmdir()  # only empty ones
        except OSError:
            pass
    return deleted
