"""Checks whether the account can post in a channel before asking Claude.

A failed send after the request would waste usage, and the typing request
succeeds even when sending is blocked (e.g. by the verification level).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import discord


def reply_blocker(channel: discord.abc.Messageable, me: discord.ClientUser) -> str | None:
    """Why the account cannot reply in ``channel``, or None if it can."""
    guild = getattr(channel, "guild", None)
    member = guild.me if guild else None
    if guild is None or member is None:
        return None

    if member.is_timed_out():
        return "the account is timed out in this server"
    if getattr(member, "pending", False):
        return "the account has not completed the server's membership screening"

    permissions = channel.permissions_for(member)  # type: ignore[attr-defined]
    can_send = (
        permissions.send_messages_in_threads
        if isinstance(channel, discord.Thread)
        else permissions.send_messages
    )
    if not can_send:
        return "missing permission to send messages"
    if not permissions.read_message_history:
        return "missing permission to read the message history"
    return _verification_blocker(guild, member, me)


def _verification_blocker(
    guild: discord.Guild, member: discord.Member, me: discord.ClientUser
) -> str | None:
    level = guild.verification_level
    # Members with any role (besides @everyone) skip the verification level.
    if level is discord.VerificationLevel.none or len(member.roles) > 1:
        return None

    now = datetime.now(timezone.utc)
    if not me.verified:
        return "the server requires a verified email address"
    if level >= discord.VerificationLevel.medium and now - me.created_at < timedelta(minutes=5):
        return "the server requires an account older than 5 minutes"
    if (
        level >= discord.VerificationLevel.high
        and member.joined_at is not None
        and now - member.joined_at < timedelta(minutes=10)
    ):
        return "the server requires being a member for 10 minutes"
    if level >= discord.VerificationLevel.highest and not me.phone:
        return "the server requires a verified phone number"
    return None
