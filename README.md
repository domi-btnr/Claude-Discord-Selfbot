# Claude Discord Selfbot

Connects a Discord account to Claude through the Claude Agent SDK, using a
Claude Pro or Max subscription.
The account only reacts when an account listed in `OWNER_IDS` @-mentions
it, replies to one of its messages, or sends it a 1:1 DM. Everything else
is silently ignored.

> [!CAUTION]
> Self-bots violate Discord's Terms of Service and can get the account
> banned.

## Configuration

Copy `.env.example` to `.env` and fill it in:

| Variable | Meaning |
| --- | --- |
| `DISCORD_USER_TOKEN` | token of the Discord account |
| `CLAUDE_CODE_OAUTH_TOKEN` | from `claude setup-token` (see below) |
| `OWNER_IDS` | comma-separated user IDs that may trigger the bot |
| `ALLOWED_CHANNEL_IDS` | optional, empty = everywhere |
| `CLAUDE_MODEL` | default model, e.g. `sonnet` (switch at runtime with `/model`) |
| `HISTORY_START` / `HISTORY_STEP` / `HISTORY_MAX` | start window, load step, hard maximum per request |
| `AROUND_RADIUS` / `AROUND_MAX_CALLS` | excerpts around old messages |
| `MAX_IMAGES_PER_REQUEST` | image budget per request |
| `SESSION_MAX_AGE_DAYS` | a chat starts a new session once its current one is this old (default 14) |
| `SESSION_RETENTION_DAYS` | sessions not used for this many days are deleted |
| `LOG_LEVEL` | `DEBUG`, `INFO`, … |
| `TZ` | optional, time zone for timestamps, e.g. `Europe/Berlin` (default UTC) |
| `CLAUDE_MAX_TURNS` | optional, agent turns per ping (default 15, each web search or fetch is one) |
| `CLAUDE_TIMEOUT_SECONDS` | optional, abort a request after this time (default 300) |
| `CLAUDE_MAX_PARALLEL` | optional, Claude requests at the same time across all chats (default 2, each needs about 200–400 MB RAM) |
| `FILES_DIR` | optional, folder for the per-chat files when running locally (default `~/claude-discord-selfbot-files`, set by the Dockerfile in Docker) |
| `CLAUDE_WORKDIR` | optional, working directory for Claude sessions when running locally (set by the Dockerfile in Docker) |

> [!IMPORTANT]
> `ANTHROPIC_API_KEY` must **not** be set. It would take precedence over the
> OAuth token and bill the API instead of your plan, so the bot refuses to
> start.

## Creating the OAuth token

On a machine with a browser and the Claude Code CLI installed:

```bash
claude setup-token
```

> [!WARNING]
> The token is valid for one year. Create a new one before it expires and
> replace it in `.env` or the Actions secret.

Put the printed token into `.env` as `CLAUDE_CODE_OAUTH_TOKEN`. Without a
separate CLI, the one bundled with the SDK works too (after the local
install below):

```bash
.venv/bin/python -c "import claude_agent_sdk, pathlib, subprocess; subprocess.run([str(pathlib.Path(claude_agent_sdk.__file__).parent / '_bundled' / 'claude'), 'setup-token'])"
```

## Running locally (venv)

Requires Python 3.12.

```bash
python3.12 -m venv .venv
```

```bash
.venv/bin/pip install -r requirements.txt
```

```bash
.venv/bin/python main.py
```

## Running with Docker

Create `.env` next to `docker-compose.yml`, then:

```bash
docker compose up -d --build
```

Sessions live in the volume `claude-discord-selfbot-data`, the per-chat
files in `claude-discord-selfbot-files`. The container is
limited to 1 GB RAM; lower `CLAUDE_MAX_PARALLEL` on small hosts.

### Deploying with GitHub Actions

`.github/workflows/deploy.yml` builds and restarts the container on a
self-hosted runner on every push to `main` (or by hand via *Run workflow*).
Instead of a `.env` on the host it uses the environment `production`
(*Settings → Environments*, deployment branches limited to `main`):

- **Secrets:** `DISCORD_USER_TOKEN`, `CLAUDE_CODE_OAUTH_TOKEN`
- **Variables:** `OWNER_IDS` and optionally any other setting from the table
  above

After changing a secret or variable, run the workflow again.

> [!CAUTION]
> In a public repository, set *Settings → Actions → General → Approval for
> running fork pull request workflows* to *Require approval for all external
> contributors*. Otherwise a pull request can add its own workflow and run
> it on the self-hosted runner.

## Commands

Owner only, in every allowed channel, with or without mentioning the
account (`/usage` or `@account /usage`). Commands never reach the model;
unknown commands are ignored and only logged.

| Command | Description |
| --- | --- |
| `/help [command]` | list of commands, or details for one, e.g. `/help model` |
| `/usage` | plan usage per limit window (5-hour, weekly) as reported with the last request, plus the estimated cost of the chat's current session (kept across restarts) and since start |
| `/model [name]` | show the current model, or switch it until the next restart (`sonnet`, `opus`, `haiku`, `fable`, `best`, `default` or a full model ID) |
| `/reset` | end the session of this chat, the next ping starts fresh |
| `/resume [number]` | list up to five earlier sessions of this chat and continue one (react with its number) |
| `/memory [view\|edit\|forget]` | Claude's long-term notes this chat sees (global ones only in a DM); `view` sends them as Markdown files, `edit` with the edited files attached replaces them, `forget M12` deletes one |
| `/compact` | summarize the session of this chat so later pings send less context |
| `/log [lines]` | last log lines as a code block (default 20, max 100) |

## How it works

- **Triggers:** author in `OWNER_IDS` (never the account itself), channel
  allowed, and a direct @-mention (`@everyone`, `@here` and role pings do
  not count), a reply to one of the account's messages, or a 1:1 DM.
  Messages starting with `!` (after any mentions) never trigger a reply,
  e.g. a reply to the account that only tells someone else what to do.
- **Sessions:** every chat (DM, group, server channel) has its own Claude
  session that survives restarts. A new session starts with the last
  `HISTORY_START` messages; follow-up pings only send new messages. Claude
  Code compacts the context automatically when it gets close to the limit.
- **Tools:** `WebSearch` and `WebFetch` (no private or local addresses),
  `Read`, `Write` and `Edit` only inside the chat's own file folder,
  plus Discord tools with hard limits in code:
  - chat: `load_older_messages`, `load_messages_around`, `view_images`,
    `read_files` (saves attachments of any type in the chat's folder and
    returns the text of PDF and text/code files; `Read` opens any saved
    file, PDF pages up to 10 MB when tables, images or layout matter),
    `send_file` (attaches a file from the folder, e.g. a Markdown summary
    Claude wrote, to the reply), `download_file` (saves a file from a
    public URL, e.g. a data sheet found while researching, max 25 MB),
    `chat_files` (lists or copies files from
    another chat's folder: the owner's DM with the account, or a chat an
    owner linked or mentioned), `message_details` (exact times, stickers,
    emojis, files, reactions) and `read_linked_message` (message links
    into other chats, only if an owner posted them)
  - info: `user_profile` (public profile incl. bio, connections, badges,
    colours, decorations) and `server_info` (overview, emojis, roles,
    channels; any server via invite link)
  - management: `audit_log`, `manage_emoji`, `manage_sticker`. Changes run
    right away; if it is unclear which emoji or sticker is meant, Claude
    asks back and shows the candidates' image links. Copies keep the
    original name, emoji and description unless told otherwise.
 All other Claude Code tools, claude.ai connectors
  (including past-chat search), Claude Code's own memory and `CLAUDE.md`
  files are disabled, so the bot never sees other chats of the Claude
  account.
- **Memory:** Claude keeps short notes that outlive sessions (e.g. the PC
  specs someone posted), in three scopes: this chat, this server and
  global. It saves, updates and deletes them itself with `remember` and
  `forget`, without being asked; new sessions start with the notes of
  their scopes. Notes have no expiry date (Claude drops them for age only
  after about a year, if they seem unlikely to matter again); each scope
  has a size limit
  (6000/4000/4000 characters). Each scope is a Markdown file, one note
  per line, in `$CLAUDE_CONFIG_DIR/memory/`: `global.md`,
  `<server id>/server.md`, `<server id>/<channel id>.md` and
  `<DM or group id>.md`. Edit them with `/memory view` and `/memory edit`
  or by hand while the bot runs; a line without an `M<id>` becomes a new
  note.
- **Names and pings:** people appear under their server nickname plus
  their display name when the two differ. Claude may ping people who wrote
  in the loaded chat (at most 5 per reply, never roles or `@everyone`) and
  uses Discord timestamps, channel mentions and message links. Link
  previews stay off except for emoji and sticker images.
- **Replies:** Discord-compatible Markdown, sent as a reply without ping and
  split into at most three messages. Anything that is not an AI reply
  (limits, errors) is an English block quote with a ⏳ or ⚠️ reaction.
- **Can't post:** before asking Claude, the bot checks whether it may post
  in the channel. If not, it reacts with ⚠️ where possible, spends no usage
  and sends the message and the reason to the owner by DM. A finished reply
  that cannot be posted is delivered the same way (only the parts that did
  not go out, with its files). Files too large for Discord are left off and
  the reply says so.
- **Cleanup:** sessions not used for `SESSION_RETENTION_DAYS` are deleted on
  start and then daily. Files in the chat folders unused for 6 hours are
  deleted hourly.
