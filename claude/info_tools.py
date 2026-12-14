"""Read-only tools: public user profiles and server information."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import discord
from claude_agent_sdk import SdkMcpTool, tool

from .toolkit import (
    INVITE_RE,
    date_with_age,
    image_content,
    parse_id,
    resolve_guild,
    shorten_value,
    stamp,
    text_result,
)

if TYPE_CHECKING:
    from .tools import ChatTools

log = logging.getLogger(__name__)

MAX_LOOKUPS_PER_REQUEST = 10
MAX_LIST_LINES = 150
SECTIONS = ("overview", "emojis", "roles", "channels")
NOTABLE_PERMISSIONS = (
    "administrator",
    "manage_guild",
    "manage_channels",
    "manage_roles",
    "manage_expressions",
    "view_audit_log",
    "manage_messages",
    "kick_members",
    "ban_members",
    "moderate_members",
    "mention_everyone",
)


def _safe(getter: Callable[[], Any]) -> Any:
    """Profile fields differ between users and library versions; never fail on one."""
    try:
        return getter()
    except Exception:
        return None


def _items(getter: Callable[[], Any]) -> list[Any]:
    """A list field; some are methods in discord.py-self (e.g. collectibles)."""
    value = _safe(getter)
    if callable(value):
        value = _safe(value)
    try:
        return list(value or [])
    except TypeError:
        return []


def _colour(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, int):
        value = discord.Colour(value)
    return str(value) if getattr(value, "value", 0) else None


def _enum_name(value: Any) -> str:
    return str(getattr(value, "name", value)).replace("_", " ")


def _permissions(perms: discord.Permissions) -> str:
    names = [name for name in NOTABLE_PERMISSIONS if getattr(perms, name, False)]
    return ", ".join(names) or "none of the notable ones"


def describe_profile(profile: Any) -> str:
    lines: list[str] = []

    def add(label: str, value: Any) -> None:
        if value not in (None, "", [], ()):
            lines.append(f"{label}: {value}")

    add("Username", f"{profile.name} (ID {profile.id}){' [bot]' if profile.bot else ''}")
    add("Display name", _safe(lambda: profile.global_name))
    add("Server nickname", _safe(lambda: profile.nick))
    add("Legacy username", _safe(lambda: profile.legacy_username))
    add("Account created", date_with_age(profile.created_at))
    add("Joined this server", _safe(lambda: date_with_age(profile.joined_at)))

    meta = _safe(lambda: profile.metadata)
    guild_meta = _safe(lambda: profile.guild_metadata)
    add("Pronouns", _safe(lambda: guild_meta.pronouns) or _safe(lambda: meta.pronouns))
    add("Bio", _safe(lambda: meta.bio) or _safe(lambda: profile.bio))
    add("Server bio", _safe(lambda: guild_meta.bio))
    add("Badges", ", ".join(b.description for b in _items(lambda: profile.badges)))

    premium = _safe(lambda: profile.premium_type)
    if premium and getattr(premium, "value", 0):
        since = _safe(lambda: profile.premium_since)
        add("Nitro", f"{_enum_name(premium)}" + (f", since {stamp(since)}" if since else ""))
    boosting = _safe(lambda: profile.premium_guild_since)
    add("Boosting servers since", stamp(boosting) if boosting else None)
    guild_boost = _safe(lambda: profile.guild_premium_since)
    add("Boosting this server since", stamp(guild_boost) if guild_boost else None)

    connections = [
        f"{_enum_name(c.type)}: {c.name}{' (verified)' if c.verified else ''}"
        for c in _items(lambda: profile.connections)
    ]
    add("Connected accounts", "; ".join(connections))

    tag = _safe(lambda: profile.primary_guild)
    if _safe(lambda: tag.tag) and _safe(lambda: tag.identity_enabled):
        add("Server tag", tag.tag)

    add("Avatar", _safe(lambda: profile.display_avatar.url))
    add("Server avatar", _safe(lambda: profile.guild_avatar.url))
    add("Banner", _safe(lambda: profile.display_banner.url) or _safe(lambda: meta.banner.url))
    add("Avatar decoration", _safe(lambda: profile.avatar_decoration.url))
    accent = _safe(lambda: meta.accent_colour) or _safe(lambda: profile.accent_colour)
    add("Accent colour", _colour(accent))
    theme = _safe(lambda: (guild_meta and guild_meta.theme_colours) or meta.theme_colours)
    add("Profile theme colours", " / ".join(filter(None, map(_colour, _items(lambda: theme)))))
    effect = _safe(lambda: (guild_meta and guild_meta.effect_id) or meta.effect_id)
    add("Profile effect", f"yes (ID {effect})" if effect else None)
    add("Profile emoji", _safe(lambda: str(meta.emoji) if meta.emoji else None))

    style = _safe(lambda: profile.display_name_style)
    if style is not None:
        colours = " / ".join(filter(None, map(_colour, _items(lambda: style.colors))))
        add(
            "Display name style",
            f"font {_enum_name(style.font)}, effect {_enum_name(style.effect)}"
            + (f", colours {colours}" if colours else ""),
        )
    collectibles = [
        f"{_enum_name(c.type)} “{c.label}”" for c in _items(lambda: profile.collectibles)
    ]
    add("Collectibles", ", ".join(collectibles))

    roles = [r for r in _items(lambda: profile.roles) if not r.is_default()]
    if roles:
        add("Roles", ", ".join(r.name for r in reversed(roles)))
        add("Name colour", _colour(_safe(lambda: profile.colour)))
    timeout = _safe(lambda: profile.timed_out_until)
    add("Timed out until", stamp(timeout) if timeout else None)

    mutual = _items(lambda: profile.mutual_guilds)
    if mutual:
        names = [g.guild.name for g in mutual if _safe(lambda g=g: g.guild)]
        add("Servers shared with the account", f"{len(mutual)}: " + ", ".join(names[:15]))
    add("App", _safe(lambda: profile.application.name if profile.application else None))
    return "\n".join(lines)


class InfoTools:
    TOOL_NAMES = ("user_profile", "server_info")

    def __init__(self, chat: ChatTools) -> None:
        self._chat = chat
        self.lookups = 0

    def tools(self) -> list[SdkMcpTool]:
        return [
            tool(
                "user_profile",
                "Public Discord profile of a user: names, account age, bio, pronouns, "
                "badges, Nitro, connected accounts, server tag, avatar/banner, colours, "
                "name style, decorations and, on a server, nickname, roles and join date.",
                {
                    "type": "object",
                    "properties": {
                        "user_id": {"type": "string", "description": "Discord user ID"},
                        "show_images": {
                            "type": "boolean",
                            "description": "Also show avatar and banner (uses the image budget)",
                        },
                    },
                    "required": ["user_id"],
                },
            )(self.user_profile),
            tool(
                "server_info",
                "Information about a server the account is on, or about any server "
                "from an invite link. Sections: overview (name, owner, members, "
                "boosts, features, the account's permissions), emojis (emojis and "
                "stickers with IDs), roles, channels.",
                {
                    "type": "object",
                    "properties": {
                        "server": {
                            "type": "string",
                            "description": "Empty = this chat's server; else server ID, "
                            "name or invite link",
                        },
                        "section": {"type": "string", "enum": list(SECTIONS)},
                    },
                },
            )(self.server_info),
        ]

    def _budget_used(self) -> bool:
        if self.lookups >= MAX_LOOKUPS_PER_REQUEST:
            return True
        self.lookups += 1
        return False

    async def user_profile(self, args: dict[str, Any]) -> dict[str, Any]:
        user_id = parse_id(args.get("user_id"))
        if user_id is None:
            return text_result("Give a user ID from the context.")
        if self._budget_used():
            return text_result(f"Limit reached: {MAX_LOOKUPS_PER_REQUEST} lookups per request.")

        client = self._chat.client
        guild = getattr(self._chat.channel, "guild", None)
        profile: Any = None
        try:
            if guild is not None:
                try:
                    profile = await guild.fetch_member_profile(
                        user_id, with_mutual_friends=False
                    )
                except discord.HTTPException:
                    profile = None  # not on this server
            if profile is None:
                profile = await client.fetch_user_profile(user_id, with_mutual_friends=False)
        except discord.NotFound:
            return text_result("There is no user with this ID.")
        except discord.HTTPException as exc:
            log.info("user_profile %s failed: %s", user_id, exc.status)
            # Discord only shows full profiles of people with a shared server or friendship.
            try:
                user = await client.fetch_user(user_id)
            except discord.HTTPException:
                return text_result("Discord does not show this profile to the account.")
            profile = user

        log.info("user_profile: %s", user_id)
        text = describe_profile(profile)
        if not args.get("show_images"):
            return text_result(text)
        content: list[dict[str, Any]] = [{"type": "text", "text": text}]
        for asset in (
            _safe(lambda: profile.display_avatar),
            _safe(lambda: profile.display_banner),
        ):
            if asset is None:
                continue
            url = asset.with_static_format("png").with_size(512).url
            prepared = await self._chat.load_image(url)
            if prepared is not None:
                content.append(image_content(prepared))
        return {"content": content}

    async def server_info(self, args: dict[str, Any]) -> dict[str, Any]:
        if self._budget_used():
            return text_result(f"Limit reached: {MAX_LOOKUPS_PER_REQUEST} lookups per request.")
        value = str(args.get("server") or "").strip()
        section = args.get("section") or "overview"
        if section not in SECTIONS:
            section = "overview"

        invite = INVITE_RE.search(value)
        if invite:
            return text_result(await self._invite(invite.group(1)))
        guild = resolve_guild(self._chat.client, self._chat.channel, value)
        if isinstance(guild, str):
            if value and parse_id(value) is None and " " not in value:
                # Maybe a bare invite code.
                return text_result(await self._invite(value))
            return text_result(guild)

        log.info("server_info: %s (%s)", guild.id, section)
        if section == "emojis":
            return text_result(_emojis(guild))
        if section == "roles":
            return text_result(_roles(guild))
        if section == "channels":
            return text_result(_channels(guild))
        return text_result(await self._overview(guild))

    async def _invite(self, code: str) -> str:
        try:
            invite = await self._chat.client.fetch_invite(code)
        except discord.NotFound:
            return "This invite is invalid or expired."
        except discord.HTTPException as exc:
            return f"Discord error while loading the invite: {exc.status}"
        guild = invite.guild
        lines = [f"Invite {invite.code} (only the invite was looked up, nothing joined)"]
        if guild is not None:
            lines += [
                f"Server: {guild.name} (ID {guild.id})",
                f"Created: {date_with_age(guild.created_at)}",
            ]
            if getattr(guild, "description", None):
                lines.append(f"Description: {guild.description}")
            if getattr(guild, "features", None):
                lines.append(f"Features: {', '.join(sorted(guild.features))}")
            if getattr(guild, "premium_subscription_count", None) is not None:
                lines.append(
                    f"Boosts: {guild.premium_subscription_count} (tier {guild.premium_tier})"
                )
            if getattr(guild, "vanity_url_code", None):
                lines.append(f"Vanity URL: discord.gg/{guild.vanity_url_code}")
            if getattr(guild, "icon", None):
                lines.append(f"Icon: {guild.icon.url}")
        if invite.approximate_member_count is not None:
            lines.append(
                f"Members: about {invite.approximate_member_count}, "
                f"{invite.approximate_presence_count} online"
            )
        if invite.channel is not None:
            lines.append(f"Invite channel: #{invite.channel.name}")
        if invite.inviter is not None:
            lines.append(f"Invited by: {invite.inviter.name} (ID {invite.inviter.id})")
        if invite.expires_at is not None:
            lines.append(f"Expires: {stamp(invite.expires_at)}")
        return "\n".join(lines)

    async def _overview(self, guild: discord.Guild) -> str:
        client = self._chat.client
        members = online = None
        try:
            fetched = await client.fetch_guild(guild.id, with_counts=True)
            members = fetched.approximate_member_count
            online = fetched.approximate_presence_count
        except discord.HTTPException:
            pass
        owner = guild.get_member(guild.owner_id) if guild.owner_id else None
        if owner is None and guild.owner_id:
            try:
                owner = await client.fetch_user(guild.owner_id)
            except discord.HTTPException:
                owner = None

        lines = [f"Server: {guild.name} (ID {guild.id})"]
        if guild.description:
            lines.append(f"Description: {guild.description}")
        owner_name = owner.name if owner else "unknown"
        lines.append(f"Owner: {owner_name} (ID {guild.owner_id})")
        lines.append(f"Created: {date_with_age(guild.created_at)}")
        if members is not None:
            lines.append(f"Members: about {members}, {online} online")
        lines.append(
            f"Boosts: {guild.premium_subscription_count or 0} (tier {guild.premium_tier})"
        )
        lines.append(f"Verification level: {_enum_name(guild.verification_level)}")
        if guild.mfa_level is discord.MFALevel.require_2fa:
            has_2fa = getattr(client.user, "mfa_enabled", None)
            effect = "has 2FA" if has_2fa else "has no 2FA, so its manage permissions do not apply"
            lines.append(f"2FA required for moderation: yes (the account {effect})")
        if guild.vanity_url_code:
            lines.append(f"Vanity URL: discord.gg/{guild.vanity_url_code}")
        lines.append(f"Locale: {guild.preferred_locale}")
        if guild.features:
            lines.append(f"Features: {', '.join(sorted(guild.features))}")
        for label, asset in (("Icon", guild.icon), ("Banner", guild.banner)):
            if asset is not None:
                lines.append(f"{label}: {asset.url}")

        channels = guild.channels
        lines.append(
            f"Channels: {len(guild.text_channels)} text, {len(guild.voice_channels)} voice, "
            f"{len(guild.categories)} categories, {len(channels)} total visible"
        )
        lines.append(f"Roles: {len(guild.roles)}")
        lines.append(
            f"Emojis: {len(guild.emojis)}/{guild.emoji_limit} per type, "
            f"stickers: {len(guild.stickers)}/{guild.sticker_limit}"
        )
        for label, channel in (
            ("Rules channel", guild.rules_channel),
            ("System channel", guild.system_channel),
        ):
            if channel is not None:
                lines.append(f"{label}: #{channel.name}")

        me = guild.me
        if me is not None:
            lines.append(f"The account joined: {date_with_age(me.joined_at)}")
            if me.nick:
                lines.append(f"The account's nickname: {me.nick}")
            lines.append(f"The account's permissions: {_permissions(me.guild_permissions)}")
        return "\n".join(lines)


def _cap(lines: list[str]) -> str:
    if len(lines) > MAX_LIST_LINES:
        lines = [*lines[:MAX_LIST_LINES], f"[… {len(lines) - MAX_LIST_LINES} more]"]
    return "\n".join(lines)


def _emojis(guild: discord.Guild) -> str:
    lines = [f"Emojis of {guild.name} ({len(guild.emojis)}/{guild.emoji_limit} per type):"]
    lines += [
        f"{emoji} (name {emoji.name}, ID {emoji.id}, image {emoji.url})" for emoji in guild.emojis
    ]
    lines.append(f"Stickers ({len(guild.stickers)}/{guild.sticker_limit}):")
    for sticker in guild.stickers:
        description = shorten_value(sticker.description or "", 60)
        lines.append(
            f"{sticker.name} (ID {sticker.id}, emoji :{sticker.emoji}:, image {sticker.url}"
            + (f", “{description}”" if description else "")
            + ")"
        )
    return _cap(lines)


def _roles(guild: discord.Guild) -> str:
    lines = [f"Roles of {guild.name}, highest first:"]
    for role in reversed(guild.roles):
        details = [f"ID {role.id}"]
        if role.colour.value:
            details.append(f"colour {role.colour}")
        if role.hoist:
            details.append("shown separately")
        if role.managed:
            details.append("managed by an integration")
        notable = [n for n in NOTABLE_PERMISSIONS if getattr(role.permissions, n, False)]
        if notable:
            details.append("permissions: " + ", ".join(notable))
        lines.append(f"{role.name} ({'; '.join(details)})")
    return _cap(lines)


def _channels(guild: discord.Guild) -> str:
    lines = [f"Channels of {guild.name} visible to the account:"]
    for category, channels in guild.by_category():
        if category is not None:
            lines.append(f"{category.name} (category, ID {category.id})")
        for channel in channels:
            indent = "  " if category is not None else ""
            lines.append(f"{indent}#{channel.name} ({_enum_name(channel.type)}, ID {channel.id})")
    return _cap(lines)
