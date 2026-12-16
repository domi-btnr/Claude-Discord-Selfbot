"""remember and forget: Claude keeps its long-term notes itself (memory.py)."""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Any

from claude_agent_sdk import SdkMcpTool, tool

from .memory import (
    MAX_NOTE_CHARS,
    SCOPE_LIMITS,
    SCOPES,
    MemoryStore,
    Note,
    ScopeRef,
    scopes_for,
)
from .toolkit import parse_id, text_result

if TYPE_CHECKING:
    from .tools import ChatTools

log = logging.getLogger(__name__)

MAX_CHANGES_PER_REQUEST = 10
WHITESPACE_RE = re.compile(r"\s+")


class MemoryTools:
    TOOL_NAMES = ("remember", "forget")

    def __init__(self, chat: ChatTools, store: MemoryStore) -> None:
        self._chat = chat
        self._store = store
        self._refs = {ref.scope: ref for ref in scopes_for(chat.channel)}
        self.changes = 0

    def tools(self) -> list[SdkMcpTool[Any]]:
        return [
            tool(
                "remember",
                "Saves a short note in your long-term memory, or replaces note M<id> "
                f"when id is given. Max {MAX_NOTE_CHARS} characters, one topic per note.",
                {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string"},
                        "scope": {
                            "type": "string",
                            "enum": list(SCOPES),
                            "description": "Default chat",
                        },
                        "id": {"type": "string", "description": "Note to replace, e.g. M12"},
                    },
                    "required": ["text"],
                },
            )(self.remember),
            tool(
                "forget",
                "Deletes note M<id> from your long-term memory.",
                {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string", "description": "e.g. M12"},
                        "reason": {"type": "string"},
                    },
                    "required": ["id", "reason"],
                },
            )(self.forget),
        ]

    def _refused(self) -> str | None:
        if self._chat.trigger.author.id not in self._chat.config.owner_ids:
            return "Only an Owner's request can change the memory."
        if self.changes >= MAX_CHANGES_PER_REQUEST:
            return f"Limit reached: {MAX_CHANGES_PER_REQUEST} memory changes per request."
        return None

    def _find(self, value: Any) -> tuple[ScopeRef, Note] | None:
        note_id = parse_id(re.sub(r"\D", "", str(value or "")))
        if note_id is None:
            return None
        return self._store.find(list(self._refs.values()), note_id)

    async def _saved(self, refs: list[ScopeRef], revs_before: dict[str, str]) -> None:
        """Persist, and keep the session's view current for its own changes."""
        self.changes += 1
        await self._store.save()
        seen = self._chat.session.memory_revs
        if seen is None:
            return
        for ref in refs:
            if seen.get(ref.key) == revs_before[ref.key]:
                seen[ref.key] = self._store.rev(ref)

    async def remember(self, args: dict[str, Any]) -> dict[str, Any]:
        if reason := self._refused():
            return text_result(reason)
        text = WHITESPACE_RE.sub(" ", str(args.get("text") or "")).strip()
        if not text:
            return text_result("The note is empty.")
        if len(text) > MAX_NOTE_CHARS:
            return text_result(f"Too long ({len(text)} characters, max {MAX_NOTE_CHARS}).")
        old = None
        if args.get("id"):
            old = self._find(args["id"])
            if old is None:
                return text_result(f"No note {args['id']} in the memory this chat sees.")
        scope = str(args.get("scope") or (old[0].scope if old else "chat"))
        ref = self._refs.get(scope)
        if ref is None:
            return text_result(
                "This chat is not on a server." if scope == "server" else "Unknown scope."
            )

        limit = SCOPE_LIMITS[scope]
        freed = len(old[1].text) if old and old[0].key == ref.key else 0
        if self._store.used(ref) - freed + len(text) > limit:
            return text_result(
                f"The {scope} memory is full ({self._store.used(ref)}/{limit} "
                "characters). Merge related notes or forget outdated ones first; "
                "nothing was saved."
            )

        touched = [ref] + ([old[0]] if old and old[0].key != ref.key else [])
        revs_before = {r.key: self._store.rev(r) for r in touched}
        source = self._chat.channel.id
        if old and old[0].key == ref.key:
            self._store.update(ref, old[1], text, source)
            note_id, action = old[1].id, "Updated"
        else:
            if old:
                self._store.remove(old[0], old[1])
            note_id, action = self._store.add(ref, text, source).id, "Saved"
        await self._saved(touched, revs_before)
        log.info("Memory: %s M%d in %s", action.lower(), note_id, ref.key)
        return text_result(f"{action} as M{note_id} in the {scope} memory.")

    async def forget(self, args: dict[str, Any]) -> dict[str, Any]:
        if reason := self._refused():
            return text_result(reason)
        found = self._find(args.get("id"))
        if found is None:
            return text_result(f"No note {args.get('id')} in the memory this chat sees.")
        ref, note = found
        revs_before = {ref.key: self._store.rev(ref)}
        if not self._store.remove(ref, note):
            return text_result(f"M{note.id} was already deleted.")
        await self._saved([ref], revs_before)
        log.info("Memory: forgot M%d in %s (%s)", note.id, ref.key, args.get("reason", ""))
        return text_result(f"Forgot M{note.id}.")
