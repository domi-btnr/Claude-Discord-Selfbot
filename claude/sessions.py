from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from claude_agent_sdk import delete_session, get_session_info, list_sessions

from history.formatter import FormattedMessage

log = logging.getLogger(__name__)

# Upper bound for the stored ID sets, so long-lived sessions stay small.
MAX_STORED_IDS = 2000
# Earlier sessions per channel that /resume can bring back.
MAX_PREVIOUS_SESSIONS = 5


@dataclass(slots=True)
class SessionState:
    """What one Claude session in one channel has seen so far."""

    session_id: str | None = None
    created_at: float = field(default_factory=time.time)
    last_used: float = 0.0
    # First ping of the session, shortened; shown in /resume.
    title: str = ""
    newest_id: int = 0
    oldest_id: int = 0
    # Messages of the contiguous history and excerpts, for "already loaded".
    seen_ids: set[int] = field(default_factory=set)
    # Everything shown to Claude, incl. the out-of-window reply target.
    shown_ids: set[int] = field(default_factory=set)
    # Reply references and message links that load_messages_around accepts.
    referenced_ids: set[int] = field(default_factory=set)
    # Estimated cost of the whole session at API prices.
    cost_usd: float = 0.0
    # Memory revision per scope this session has seen; None = never shown.
    memory_revs: dict[str, str] | None = None

    def register(self, messages: list[FormattedMessage], in_history: bool = True) -> None:
        for message in messages:
            self.shown_ids.add(message.id)
            self.referenced_ids |= message.referenced_ids
            if in_history:
                self.seen_ids.add(message.id)

    def add_cost(self, reported_usd: float | None, resumed: bool) -> float:
        """Take a result's total_cost_usd and return what this request added.

        A resumed session reports the running total its transcript saved, so
        the first result already includes the earlier requests. If the total
        is lower than what is stored, the transcript had no saved total and
        the value only covers this request.
        """
        reported = reported_usd or 0.0
        if resumed and reported >= self.cost_usd:
            added = reported - self.cost_usd
            self.cost_usd = reported
        else:
            added = reported
            self.cost_usd += reported
        return added

    def age_days(self) -> float:
        return (time.time() - self.created_at) / 86400

    def copy(self) -> SessionState:
        return replace(
            self,
            seen_ids=set(self.seen_ids),
            shown_ids=set(self.shown_ids),
            referenced_ids=set(self.referenced_ids),
            memory_revs=dict(self.memory_revs) if self.memory_revs is not None else None,
        )

    def to_dict(self) -> dict[str, Any]:
        def newest(ids: set[int]) -> list[int]:
            return sorted(ids)[-MAX_STORED_IDS:]

        return {
            "session_id": self.session_id,
            "created_at": self.created_at,
            "last_used": self.last_used,
            "title": self.title,
            "newest_id": self.newest_id,
            "oldest_id": self.oldest_id,
            "seen_ids": newest(self.seen_ids),
            "shown_ids": newest(self.shown_ids),
            "referenced_ids": newest(self.referenced_ids),
            "cost_usd": self.cost_usd,
            "memory_revs": self.memory_revs,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SessionState:
        last_used = float(data.get("last_used", 0))
        return cls(
            session_id=data.get("session_id"),
            created_at=float(data.get("created_at") or last_used or time.time()),
            last_used=last_used,
            title=str(data.get("title", "")),
            newest_id=int(data.get("newest_id", 0)),
            oldest_id=int(data.get("oldest_id", 0)),
            seen_ids=set(data.get("seen_ids", [])),
            shown_ids=set(data.get("shown_ids", [])),
            referenced_ids=set(data.get("referenced_ids", [])),
            cost_usd=float(data.get("cost_usd") or 0),
            memory_revs=(
                {str(k): str(v) for k, v in data["memory_revs"].items()}
                if isinstance(data.get("memory_revs"), dict)
                else None
            ),
        )


@dataclass(slots=True)
class ChannelSessions:
    """The active session of a channel plus earlier ones for /resume."""

    current: SessionState | None = None
    previous: list[SessionState] = field(default_factory=list)

    def archive_current(self) -> None:
        if self.current is not None and self.current.session_id:
            self.previous.insert(0, self.current)
            del self.previous[MAX_PREVIOUS_SESSIONS:]
        self.current = None

    def switch_to(self, session: SessionState) -> None:
        self.previous.remove(session)
        self.archive_current()
        self.current = session

    def to_dict(self) -> dict[str, Any]:
        return {
            "current": self.current.to_dict() if self.current else None,
            "previous": [s.to_dict() for s in self.previous],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ChannelSessions:
        if "session_id" in data:  # older format: only the current session
            return cls(current=SessionState.from_dict(data))
        current = data.get("current")
        return cls(
            current=SessionState.from_dict(current) if current else None,
            previous=[SessionState.from_dict(s) for s in data.get("previous", [])],
        )


def load_sessions(path: Path) -> dict[int, ChannelSessions]:
    """Channel -> sessions from the state file; unreadable entries are skipped."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("not an object")
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        log.warning("Could not read %s (%s), starting without saved sessions", path, exc)
        return {}
    channels: dict[int, ChannelSessions] = {}
    for key, value in raw.items():
        try:
            channels[int(key)] = ChannelSessions.from_dict(value)
        except (ValueError, TypeError, AttributeError, KeyError) as exc:
            log.warning("Skipping the saved sessions of channel %s: %s", key, exc)
    return channels


def save_sessions(path: Path, channels: dict[int, ChannelSessions]) -> None:
    data = {str(k): v.to_dict() for k, v in channels.items() if v.current or v.previous}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)


def session_exists(workdir: Path, session_id: str) -> bool:
    """Blocking. False if the session file is gone (e.g. the volume was reset)."""
    return get_session_info(session_id, directory=str(workdir)) is not None


def transcript_size(workdir: Path, session_id: str) -> int | None:
    """Blocking. Size of the session's transcript file, None if it is gone."""
    info = get_session_info(session_id, directory=str(workdir))
    return info.file_size if info else None


def delete_old_sessions(workdir: Path, retention_days: float) -> set[str]:
    """Delete the session files of ``workdir`` older than the retention period.

    Blocking (file I/O), run it in a thread. Worktrees are excluded so that
    sessions of other projects are never touched.
    """
    directory = str(workdir)
    cutoff_ms = (time.time() - retention_days * 86400) * 1000
    deleted: set[str] = set()
    for info in list_sessions(directory=directory, include_worktrees=False):
        if info.last_modified >= cutoff_ms:
            continue
        try:
            delete_session(info.session_id, directory=directory)
        except (FileNotFoundError, ValueError, OSError):
            log.warning("Could not delete session %s", info.session_id)
        else:
            deleted.add(info.session_id)
    return deleted
