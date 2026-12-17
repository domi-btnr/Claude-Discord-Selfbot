from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import discord
from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    RateLimitEvent,
    RateLimitInfo,
    ResultError,
    ResultMessage,
    SystemMessage,
    TextBlock,
)

from core.config import Config
from history.cache import MessageCache
from history.formatter import FormattedMessage
from utils.text import display_name, format_reset, shorten
from . import prompts
from .sessions import (
    MAX_PREVIOUS_SESSIONS,
    ChannelSessions,
    SessionState,
    delete_old_sessions,
    load_sessions,
    save_sessions,
    session_exists,
    transcript_size,
)
from .filebox import FILE_TOOLS, ChatFolder, cleanup_files
from .memory import MemoryStore, render_memory, scopes_for
from .tools import ALLOWED_TOOL_NAMES, ChatTools
from .webguard import WEB_FETCH_HOOK

log = logging.getLogger(__name__)

# The only built-in Claude Code tools enabled. Bash etc. stay off; the file
# tools only work inside the chat's own folder (see filebox.py).
WEB_TOOLS = ["WebSearch", "WebFetch"]
MAX_CLI_LINE_BYTES = 64 * 1024 * 1024


class QuotaExhaustedError(Exception):
    def __init__(self, reason: str, resets_at: int | None = None, plan: bool = True) -> None:
        super().__init__(reason)
        self.resets_at = resets_at
        # False: a short API rate limit, not the plan's usage limit.
        self.plan = plan

    def user_message(self) -> str:
        if not self.plan:
            return "Claude is rate limited right now, try again in a minute."
        reset = format_reset(self.resets_at)
        if reset:
            return f"Claude usage limit reached, available again at {reset}."
        return "Claude usage limit reached."


class EmptyResponseError(Exception):
    pass


class ModelUnavailableError(Exception):
    def __init__(self, model: str) -> None:
        super().__init__(f"model {model!r} is not available")
        self.model = model


@dataclass(slots=True)
class Reply:
    text: str
    # Short info shown below the reply, e.g. that a new session started.
    notice: str | None = None
    # Files Claude attached with send_file.
    files: list[Path] = field(default_factory=list)


@dataclass(slots=True)
class CompactResult:
    pre_tokens: int | None
    post_tokens: int | None


class NoSessionError(Exception):
    pass


def _session_title(trigger: discord.Message) -> str:
    text = re.sub(r"<@!?\d+>", "", trigger.content).strip()
    return shorten(text, 60) if text else "(no text)"


class ClaudeService:
    def __init__(self, config: Config, client: discord.Client, cache: MessageCache) -> None:
        self._config = config
        self._client = client
        self._cache = cache
        # One active Claude session per channel, kept across restarts.
        self._channels = load_sessions(config.state_file)
        self.memory = MemoryStore(config.memory_dir)
        if self._channels:
            log.info("Loaded saved sessions of %d channel(s)", len(self._channels))
        # Requests and session commands run one at a time per channel.
        self._locks: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        # Each request starts a CLI process (~200-400 MB), so cap them overall.
        self._slots = asyncio.Semaphore(config.max_parallel)
        # Plan usage per limit window, as last reported with a request.
        self.rate_limits: dict[str, tuple[RateLimitInfo, float]] = {}
        # Estimated cost at API prices since the bot started; the cost per
        # session is in SessionState. The plan is not billed per request.
        self.spend_total = 0.0
        # Can be switched at runtime with /model; the config value is the default.
        self.model = config.claude_model
        config.claude_workdir.mkdir(parents=True, exist_ok=True)

    def lock(self, channel_id: int) -> asyncio.Lock:
        return self._locks[channel_id]

    async def respond(self, channel: Any, trigger: discord.Message) -> Reply:
        """Run Claude for one trigger message. Call it with the channel lock held."""
        channel_id = trigger.channel.id
        cache = await self._cache.sync_until(channel, trigger)
        channels = self._channels.setdefault(channel_id, ChannelSessions())
        saved, notice = await self._usable_session(channels)

        if saved is None:
            session = SessionState(title=_session_title(trigger))
            history = cache.last(self._config.history_start)
            session.oldest_id = history[0].id
            session.register(history)
            reply_target = self._reply_target(trigger, session)
            prompt = prompts.new_session_prompt(
                trigger, history, reply_target, self._memory_block(session, trigger.channel)
            )
            loaded = len(history)
            log.info("New session in %s with %d messages", channel_id, loaded)
        else:
            session = saved.copy()
            new_messages = cache.after(session.newest_id)
            # After a restart or a long pause the cache may start later than
            # the last reply; the messages in between are left out.
            gap = cache.oldest_id is not None and session.newest_id < cache.oldest_id
            if gap:
                session.oldest_id = new_messages[0].id
            session.register(new_messages)
            prompt = prompts.follow_up_prompt(
                trigger, new_messages, gap, self._memory_block(session, trigger.channel)
            )
            loaded = len(new_messages)
            log.info(
                "Resuming session in %s with %d new messages%s",
                channel_id,
                loaded,
                " after a gap" if gap else "",
            )
        session.newest_id = trigger.id

        folder = ChatFolder(self._config.files_dir, channel_id)
        await asyncio.to_thread(folder.ensure)
        tools = ChatTools(
            self._config,
            self._client,
            self._cache,
            channel,
            session,
            loaded,
            trigger,
            folder,
            self.memory,
        )
        size_before = await self._transcript_size(saved)
        try:
            text, session_id = await self._run(prompt, session, tools, channel_id)
        except Exception:
            await self._keep_failed_run(channels, saved, session, size_before)
            raise
        session.session_id = session_id
        session.last_used = time.time()
        channels.current = session
        await self.save()
        return Reply(text, notice, tools.outgoing)

    async def _transcript_size(self, session: SessionState | None) -> int | None:
        if session is None or not session.session_id:
            return None
        return await asyncio.to_thread(
            transcript_size, self._config.claude_workdir, session.session_id
        )

    async def _keep_failed_run(
        self,
        channels: ChannelSessions,
        saved: SessionState | None,
        attempt: SessionState,
        size_before: int | None,
    ) -> None:
        """After a failed run on an existing session, keep what it changed.

        Its cost always counts. If the transcript grew, Claude got the
        prompt, so its messages count as sent; otherwise the next ping
        sends them again.
        """
        if saved is None:
            return
        saved.cost_usd = attempt.cost_usd
        size_after = await self._transcript_size(saved)
        if size_before is not None and size_after is not None and size_after != size_before:
            attempt.last_used = time.time()
            channels.current = attempt
            log.info("The failed run is in session %s, keeping its state", saved.session_id)
        await self.save()

    def _memory_block(self, session: SessionState, channel: Any) -> str | None:
        """The memory notes, if the session has not seen their current state."""
        refs = scopes_for(channel)
        revs = {ref.key: self.memory.rev(ref) for ref in refs}
        if session.memory_revs is not None and all(
            session.memory_revs.get(key) == rev for key, rev in revs.items()
        ):
            return None
        session.memory_revs = revs
        return render_memory(self.memory, refs)

    async def _usable_session(
        self, channels: ChannelSessions
    ) -> tuple[SessionState | None, str | None]:
        """The current session, unless it is too old or its file is gone."""
        current = channels.current
        if current is None or not current.session_id:
            return None, None
        max_age = self._config.session_max_age_days
        if current.age_days() >= max_age:
            log.info("Session %s is older than %g days", current.session_id, max_age)
            channels.current = None
            return None, f"New session started, the last one was {max_age:g} days old."
        if not await asyncio.to_thread(
            session_exists, self._config.claude_workdir, current.session_id
        ):
            log.info("Session %s is gone", current.session_id)
            channels.current = None
            return None, "New session started, the last one was no longer available."
        return current, None

    def current_session(self, channel_id: int) -> SessionState | None:
        channels = self._channels.get(channel_id)
        return channels.current if channels else None

    async def reset(self, channel_id: int) -> bool:
        """Move the channel's session to the /resume list; the next ping starts fresh."""
        channels = self._channels.get(channel_id)
        if channels is None or channels.current is None:
            return False
        channels.archive_current()
        await self.save()
        return True

    async def resumable(self, channel_id: int) -> list[SessionState]:
        """Earlier sessions of the channel that can still be resumed, newest first."""
        channels = self._channels.get(channel_id)
        found: list[SessionState] = []
        for session in channels.previous if channels else []:
            if (
                session.session_id
                and session.age_days() < self._config.session_max_age_days
                and await asyncio.to_thread(
                    session_exists, self._config.claude_workdir, session.session_id
                )
            ):
                found.append(session)
        return found[:MAX_PREVIOUS_SESSIONS]

    async def resume(self, channel_id: int, session: SessionState) -> None:
        self._channels[channel_id].switch_to(session)
        await self.save()

    async def save(self) -> None:
        try:
            await asyncio.to_thread(save_sessions, self._config.state_file, self._channels)
        except OSError:
            log.exception("Could not save the sessions to %s", self._config.state_file)

    def _reply_target(
        self, trigger: discord.Message, session: SessionState
    ) -> FormattedMessage | None:
        """The replied-to message if it lies outside the history window."""
        resolved = trigger.reference.resolved if trigger.reference else None
        if not isinstance(resolved, discord.Message) or resolved.id in session.seen_ids:
            return None
        target = self._cache.formatter.format(resolved)
        session.register([target], in_history=False)
        return target

    def _options(self, **overrides: Any) -> ClaudeAgentOptions:
        values: dict[str, Any] = {
            "model": self.model,
            "tools": [],
            "allowed_tools": [],
            "strict_mcp_config": True,
            "permission_mode": "dontAsk",
            "setting_sources": [],
            "cwd": str(self._config.claude_workdir),
            "env": {
                "DISABLE_AUTOUPDATER": "1",
                "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
                # Keep the bot apart from everything else on the Claude account:
                # no claude.ai connectors (incl. past-chat search), no memory
                # across sessions, no CLAUDE.md files.
                "ENABLE_CLAUDEAI_MCP_SERVERS": "false",
                "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
                "CLAUDE_CODE_DISABLE_ORG_MEMORY": "1",
                "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1",
            },
            "stderr": lambda line: log.debug("claude-cli: %s", line.rstrip()),
            # Tool results with images arrive as one JSON line; the default
            # limit of 1 MB is too small for several images.
            "max_buffer_size": MAX_CLI_LINE_BYTES,
        }
        return ClaudeAgentOptions(**(values | overrides))

    async def _run(
        self, prompt: str, session: SessionState, tools: ChatTools, channel_id: int
    ) -> tuple[str, str]:
        options = self._options(
            system_prompt=prompts.system_prompt(
                display_name(self._client.user), tools.folder.path
            ),
            tools=[*WEB_TOOLS, *FILE_TOOLS],
            allowed_tools=[*WEB_TOOLS, *tools.folder.allow_rules(), *ALLOWED_TOOL_NAMES],
            mcp_servers={"discord": tools.server()},
            hooks={"PreToolUse": [WEB_FETCH_HOOK, tools.folder.hook()]},
            max_turns=self._config.max_turns,
            resume=session.session_id,
        )
        result: ResultMessage | None = None
        last_text = ""
        try:
            # Leaving the client context stops the CLI process, so any abort
            # (limit, timeout) is clean.
            async with self._slots, asyncio.timeout(self._config.request_timeout):
                async with ClaudeSDKClient(options=options) as client:
                    await client.query(prompt)
                    async for message in client.receive_response():
                        if isinstance(message, RateLimitEvent):
                            self._on_rate_limit(message.rate_limit_info)
                        elif isinstance(message, AssistantMessage):
                            if message.error == "rate_limit":
                                raise self._quota_error("rate limit from API")
                            texts = [b.text for b in message.content if isinstance(b, TextBlock)]
                            last_text = "\n".join(texts) or last_text
                        elif (
                            isinstance(message, SystemMessage)
                            and message.subtype == "compact_boundary"
                        ):
                            # Older messages are only a summary now, so allow
                            # load_messages_around to fetch them again.
                            log.info("Session context was compacted")
                            session.seen_ids.clear()
                        elif isinstance(message, ResultMessage):
                            result = message
        except ResultError as exc:
            if exc.api_error_status == 429:
                raise self._quota_error("usage limit (429)") from exc
            self._check_model_error(exc.result, exc.errors)
            raise

        if result is None:
            raise RuntimeError("Claude finished without a result message")
        self._record_spend(session, result.total_cost_usd)
        if result.is_error:
            if result.api_error_status == 429:
                raise self._quota_error("usage limit (429)")
            self._check_model_error(result.result, result.errors)
            raise RuntimeError(
                f"Claude run failed: {result.subtype}, status={result.api_error_status}, "
                f"errors={result.errors}"
            )
        log.info(
            "Claude done in %.1fs: %d turns, %d messages loaded, %d images, %d files, "
            "%d excerpts, %d lookups, %d changes",
            result.duration_ms / 1000,
            result.num_turns,
            tools.loaded,
            tools.images,
            tools.files,
            tools.around_calls,
            tools.info.lookups,
            tools.manage.changes,
        )
        reply = (result.result or last_text).strip()
        if not reply:
            raise EmptyResponseError("Claude returned no text")
        return reply, result.session_id

    async def compact(self, channel_id: int) -> CompactResult:
        """Summarize the channel's session context. Call it with the channel lock held."""
        session = self.current_session(channel_id)
        if session is None or not session.session_id:
            raise NoSessionError
        options = self._options(
            system_prompt=prompts.system_prompt(
                display_name(self._client.user),
                ChatFolder(self._config.files_dir, channel_id).path,
            ),
            max_turns=1,
            resume=session.session_id,
        )
        metadata: dict[str, Any] = {}
        result: ResultMessage | None = None
        try:
            async with self._slots, asyncio.timeout(self._config.request_timeout):
                async with ClaudeSDKClient(options=options) as client:
                    await client.query("/compact")
                    async for message in client.receive_response():
                        if isinstance(message, RateLimitEvent):
                            self._on_rate_limit(message.rate_limit_info)
                        elif (
                            isinstance(message, SystemMessage)
                            and message.subtype == "compact_boundary"
                        ):
                            metadata = message.data.get("compact_metadata") or {}
                        elif isinstance(message, ResultMessage):
                            result = message
        except ResultError as exc:
            if exc.api_error_status == 429:
                raise self._quota_error("usage limit (429)") from exc
            raise

        if result is not None:
            self._record_spend(session, result.total_cost_usd)
            if result.api_error_status == 429:
                raise self._quota_error("usage limit (429)")
            if result.session_id:
                session.session_id = result.session_id
        if not metadata:
            raise RuntimeError("Claude did not compact the session")
        session.seen_ids.clear()
        session.last_used = time.time()
        await self.save()
        log.info("Compacted session in %s: %s", channel_id, metadata)
        return CompactResult(metadata.get("pre_tokens"), metadata.get("post_tokens"))

    def _record_spend(self, session: SessionState, usd: float | None) -> None:
        self.spend_total += session.add_cost(usd, resumed=bool(session.session_id))

    def _check_model_error(self, result: str | None, errors: list[str] | None) -> None:
        # e.g. "Claude Opus is not available with the Claude Pro plan"
        text = " ".join([result or "", *(errors or [])]).lower()
        if ("not available" in text and ("plan" in text or "model" in text)) or (
            "model" in text and "not found" in text
        ):
            raise ModelUnavailableError(self.model)

    def _on_rate_limit(self, info: RateLimitInfo) -> None:
        now = time.time()
        # The event names one window; the CLI adds all windows (5-hour, weekly)
        # in an undocumented field, so read it tolerantly.
        windows = info.raw.get("unifiedWindows")
        for name, window in (windows if isinstance(windows, dict) else {}).items():
            if not isinstance(window, dict) or name == info.rate_limit_type:
                continue
            try:
                self.rate_limits[name] = (
                    RateLimitInfo(
                        status=window.get("status") or "allowed",
                        resets_at=int(window["resetsAt"]),
                        rate_limit_type=name,
                        utilization=float(window["utilization"]),
                    ),
                    now,
                )
            except (KeyError, TypeError, ValueError):
                continue
        own = windows.get(info.rate_limit_type) if isinstance(windows, dict) else None
        if info.utilization is None and isinstance(own, dict):
            if isinstance(own.get("utilization"), (int, float)):
                info.utilization = float(own["utilization"])
        key = info.rate_limit_type or "unknown"
        previous = self.rate_limits.get(key)
        # Not every event carries the numbers; keep them while the window lasts.
        if previous is not None and (previous[0].resets_at or 0) > now:
            if info.utilization is None:
                info.utilization = previous[0].utilization
            info.resets_at = info.resets_at or previous[0].resets_at
        self.rate_limits[key] = (info, now)
        log.info(
            "Rate limit: %s (%s, utilization=%s, overage=%s)",
            info.status,
            info.rate_limit_type,
            info.utilization,
            info.overage_status,
        )
        # With extra usage enabled the CLI keeps going on overage credits.
        overage_ok = info.overage_status in ("allowed", "allowed_warning")
        if info.status == "rejected" and not overage_ok:
            raise QuotaExhaustedError("plan usage limit reached", info.resets_at)

    def _quota_error(self, reason: str) -> QuotaExhaustedError:
        rejected = [i for i, _ in self.rate_limits.values() if i.status == "rejected"]
        resets_at = max((i.resets_at or 0 for i in rejected), default=0)
        # Without a rejected window it was a short rate limit, not the plan.
        return QuotaExhaustedError(reason, resets_at or None, plan=bool(rejected))

    async def cleanup_files(self) -> int:
        return await asyncio.to_thread(cleanup_files, self._config.files_dir)

    async def cleanup_sessions(self) -> int:
        deleted = await asyncio.to_thread(
            delete_old_sessions,
            self._config.claude_workdir,
            self._config.session_retention_days,
        )
        if deleted:
            for channels in self._channels.values():
                if channels.current and channels.current.session_id in deleted:
                    channels.current = None
                channels.previous = [s for s in channels.previous if s.session_id not in deleted]
            await self.save()
        return len(deleted)
