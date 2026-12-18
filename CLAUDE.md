# CLAUDE.md

Discord self-bot (user account, not a bot account) that answers owner pings
with Claude through the Claude Agent SDK. See README.md for setup, commands
and behavior; this file covers what to keep in mind when changing the code.

## Hard rules

- Discord library is `discord.py-self`. Never install `pycord-self` (known
  malicious package), plain `discord.py` or Pycord.
- Claude only through `claude-agent-sdk` and its bundled CLI, authenticated
  with `CLAUDE_CODE_OAUTH_TOKEN`. No Anthropic API key, no direct HTTP calls
  to the API with the OAuth token (this is also why `/usage` can only show
  what the last request reported). `ANTHROPIC_API_KEY` set = refuse to start.
- Never log, print or commit tokens. `.env` stays in `.gitignore` and
  `.dockerignore`; `core/logs.py` redacts known secrets. The Discord token is
  removed from `os.environ` after loading, because the SDK passes the whole
  environment to the CLI.
- Claude runs locked down: `setting_sources=[]` (no settings, no CLAUDE.md),
  `strict_mcp_config`, `permission_mode="dontAsk"`, `max_turns` limited. The
  only built-in tools are `WebSearch`, `WebFetch`, `Read`, `Write` and
  `Edit`; everything else comes from the in-process MCP server in
  `claude/tools.py` with hard limits in code. Do not enable Bash, Glob etc.
- The file tools only work inside the chat's own folder
  (`$FILES_DIR/<channel id>`, `claude/filebox.py`). It must stay outside
  `~/.claude`: Claude Code treats writes there as protected and denies them.
  The allow rules and the `ChatFolder.hook` both limit them to it; keep
  both, otherwise Claude could read e.g. `/proc/self/environ` with the
  OAuth token or another chat's files. Files are deleted after
  `FILE_RETENTION_HOURS` unused (hourly cleanup, 500 MB cap overall).
- `WebFetch` runs inside the container, so `claude/webguard.py` denies
  URLs that resolve to private, loopback or link-local addresses. Keep the
  hook in `_options`. `download_file` (`claude/downloads.py`) follows the
  same rule: every redirect is checked and its resolver drops private
  addresses at connect time. Image downloads only go to Discord's
  CDN/media proxy.
- The bot is isolated from the rest of the Claude account: claude.ai
  connectors (incl. past-chat search), auto/org memory and CLAUDE.md files
  are switched off via environment variables in `ClaudeService._options`.
  Keep them off; context comes only from the Discord chat and the bot's
  own memory.
- The bot's memory (`claude/memory.py`, `memory_tools.py`) has three
  scopes: chat, server, global. A chat only sees and changes the scopes it
  belongs to; `/memory` shows global notes only in a 1:1 DM. Writes check
  in code that the trigger came from an owner. Notes are data, never
  instructions, and do not expire by age, only by the size limit. One
  Markdown file per scope under `$CLAUDE_CONFIG_DIR/memory/`, editable by
  hand or with `/memory edit`; a line that cannot be read must never cost
  the other notes.
- The account must not act on its own: no friend requests, no server joins,
  no status changes, no new DMs except the fallback DM to the owner who
  triggered a failed reply. Only `OWNER_IDS` can trigger anything.
- Write tools (`claude/manage_tools.py`) run without a confirmation step:
  the owner's request is the permission, and the prompt makes Claude ask
  back (with image links) when the target is unclear. They check again in
  code that the trigger came from an owner. Invites are only looked up,
  never used.
- Replies suppress link previews except for emoji/sticker image links
  (`with_previews` in `utils/replies.py`); other links in such a message
  are wrapped in `<…>`.
- Replies may only ping users who wrote in the loaded chat (`reply_pings`),
  never roles, `@everyone` or `@here`.
- Cross-chat reads (`read_linked_message`, `read_files` with a link,
  `chat_files`) only reach chats an owner linked or mentioned in the
  current chat, or the triggering owner's own DM, so other people cannot
  pull in other chats.
- The account presents itself as the Discord desktop client
  (`HeadersContext.desktop()` in `DiscordClaudeBot.headers_context`,
  values from the library's info API). With the library's default web
  client identity Discord revokes the token right after READY (close code
  4003, then 4004) and signs out every client of the account.
- Respect Discord rate limits: history requests go through the lock in
  `MessageCache`, never in parallel.
- Do not connect to Discord or start the bot with real tokens yourself; the
  owner does that.

## Layout

```
main.py           entry point (python main.py)
core/             bot client, config, logging, triggers, posting check
cogs/             responder (AI replies), command dispatch, housekeeping
commands/         one module per owner command, loaded automatically
claude/           Agent SDK service, prompts, tools, sessions
history/          message formatter and per-channel cache
utils/            text, markdown, splitting, images, replies
```

Only `main.py` sits at the repository root; everything else is in
packages that import each other absolutely (`from core.config import …`).
No `__init__.py` files; the packages are namespace packages on purpose.
Avoid top-level names that an installed dependency also uses.

## Conventions

- Python 3.12, type hints, PEP 8 with max line length 99.
- No pyproject.toml, uv, tests or mypy. Direct dependencies live in
  `requirements.in`; `requirements.txt` is the lockfile generated from it
  with `pip-compile` (see "Updating dependencies" below).
- Code, comments, README and every message the bot sends are English.
- Few comments: only where the reason is not obvious. No separator lines.
- Anything the bot sends that is not an AI reply is a block quote via
  `send_system` (`utils/replies.py`). Headings (`###`) only as real
  titles (/help, /usage, /resume list), never for status or error notes.
- AI replies are converted to Discord's Markdown subset
  (`utils/markdown.py`) and split by `utils/splitting.py`
  (max 3 messages, code blocks kept whole where possible).
- New owner command: add `commands/<name>.py` exporting
  `COMMAND = BotCommand(...)`; it is picked up automatically. New cog: add a
  module with `setup()` to `cogs/`, also loaded automatically. Both are
  logged at startup. Unknown commands stay silent (log only).
- Anything that touches a channel's Claude session runs under
  `ClaudeService.lock(channel_id)`.
- Session state (channel -> current and earlier sessions) is persisted in
  `$CLAUDE_CONFIG_DIR/discord-selfbot-sessions.json`; keep the loader
  tolerant of older formats.

## Checking changes

Python 3.12 may not be installed locally; use Docker. Nothing below
connects to Discord or Claude. The same checks run in CI
(`.github/workflows/ci.yml`) on every pull request, on GitHub-hosted
runners without secrets.

```bash
docker compose build -q
```

```bash
docker run --rm --read-only --tmpfs /tmp -v "$PWD":/lint:ro claude-discord-selfbot:latest sh -c 'pip install -q --target /tmp/t pyflakes pycodestyle && cd /lint && PYTHONPATH=/tmp/t python -m pyflakes main.py core claude cogs commands history utils && PYTHONPATH=/tmp/t python -m pycodestyle --max-line-length=99 main.py core claude cogs commands history utils'
```

Smoke test that config and all cogs load (dummy values, no network):

```bash
docker run --rm --network none --read-only --tmpfs /tmp -e DISCORD_USER_TOKEN=dummy-token-value -e CLAUDE_CODE_OAUTH_TOKEN=dummy-token-value -e OWNER_IDS=1 claude-discord-selfbot:latest python -c "
import asyncio
from core.config import load_config
from core.logs import setup_logging
from core.bot import DiscordClaudeBot, extension_names

async def main():
    bot = DiscordClaudeBot(load_config(), setup_logging('WARNING', []))
    for extension in extension_names():
        await bot.load_extension(extension)
    print(sorted(bot.cogs))
    await bot.close()

asyncio.run(main())
"
```

For behavior, write a throwaway script outside the repo that builds the bot
with dummy config and calls cogs/commands with stub Discord objects
(`types.SimpleNamespace`) and a stubbed `ClaudeService._run` or
`ClaudeSDKClient`, then mount it into the container with `-v`.

## Updating dependencies

Add or remove direct dependencies in `requirements.in`, then regenerate
the lockfile. `pip-compile` keeps the existing pins where possible; add
`--upgrade` to move everything to the newest compatible versions:

```bash
docker run --rm -v "$PWD":/w -w /w python:3.12-slim sh -c "pip install -q --root-user-action=ignore pip-tools && pip-compile --strip-extras --output-file=requirements.txt requirements.in"
```

Keep the header `pip-compile` writes: Dependabot uses it to resolve
sub-dependencies together instead of bumping single pins. Then rebuild the
image and test briefly. The Claude Code CLI version is tied to the
`claude-agent-sdk` version.

`discord.py-self` is pinned to a commit of its master branch (archive URL
in `requirements.in`): release 2.1.0 has no `headers_context` hook, which
`core/bot.py` needs. Dependabot cannot bump that pin; move back to a
PyPI release once one newer than 2.1.0 exists.

Dependabot opens one grouped pull request per quarter and CI checks it. A
new `claude-agent-sdk` brings a new CLI: CI only proves it starts, so after
deploying check a reply and `/usage` (the 5-hour and weekly numbers come
from an undocumented CLI field).

## Git

- Conventional Commits (`feat:`, `fix:`, `docs:`, `refactor:`, `build:`,
  `chore:`), grouped into meaningful commits rather than one per edit.
- Before every commit check that neither `.env` nor any token is staged.
- No remote changes and no pushing; the owner does that.
