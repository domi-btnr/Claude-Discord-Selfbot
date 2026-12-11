"""Keeps WebFetch away from the local network.

The CLI fetches pages from this machine, so a prompt injection in the chat
or in a search result could point it at internal services (e.g. the cloud
metadata endpoint). Every URL is resolved first and only public addresses
pass. Redirects to another host come back to Claude as a new WebFetch call
and are checked again.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import socket
from typing import Any
from urllib.parse import urlsplit

from claude_agent_sdk import HookMatcher

log = logging.getLogger(__name__)


async def _blocked_reason(url: str) -> str | None:
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return "only public http(s) URLs can be fetched"
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(
            parts.hostname, parts.port or 443, type=socket.SOCK_STREAM
        )
    except (socket.gaierror, UnicodeError, ValueError):
        return "the host could not be resolved"
    for info in infos:
        address = ipaddress.ip_address(info[4][0].split("%", 1)[0])
        if not address.is_global:
            return "the host points to a private or local address"
    return None


async def guard_web_fetch(
    input_data: dict[str, Any], tool_use_id: str | None, context: Any
) -> dict[str, Any]:
    url = str(input_data.get("tool_input", {}).get("url", ""))
    reason = await _blocked_reason(url)
    if reason is None:
        return {}
    log.warning("Blocked WebFetch: %s", reason)
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": f"Blocked: {reason}.",
        }
    }


HOOKS = {"PreToolUse": [HookMatcher(matcher="WebFetch", hooks=[guard_web_fetch])]}
