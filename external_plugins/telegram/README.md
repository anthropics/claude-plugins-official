# Telegram

Connect a Telegram bot to your Claude Code with an MCP server.

The MCP server logs into Telegram as a bot and provides tools to Claude to reply, react, or edit messages. When you message the bot, the server forwards the message to your Claude Code session.

## Prerequisites

- [Bun](https://bun.sh) — the MCP server runs on Bun. Install with `curl -fsSL https://bun.sh/install | bash`.

## Quick Setup
> Default pairing flow for a single-user DM bot. See [ACCESS.md](./ACCESS.md) for groups and multi-user setups.

**1. Create a bot with BotFather.**

Open a chat with [@BotFather](https://t.me/BotFather) on Telegram and send `/newbot`. BotFather asks for two things:

- **Name** — the display name shown in chat headers (anything, can contain spaces)
- **Username** — a unique handle ending in `bot` (e.g. `my_assistant_bot`). This becomes your bot's link: `t.me/my_assistant_bot`.

BotFather replies with a token that looks like `123456789:AAHfiqksKZ8...` — that's the whole token, copy it including the leading number and colon.

**2. Install the plugin.**

These are Claude Code commands — run `claude` to start a session first.

Install the plugin:
```
/plugin install telegram@claude-plugins-official
```

**3. Give the server the token.**

```
/telegram:configure 123456789:AAHfiqksKZ8...
```

Writes `TELEGRAM_BOT_TOKEN=...` to `~/.claude/channels/telegram/.env`. You can also write that file by hand, or set the variable in your shell environment — shell takes precedence.

> To run multiple bots on one machine (different tokens, separate allowlists), point `TELEGRAM_STATE_DIR` at a different directory per instance.

**4. Relaunch with the channel flag.**

The server won't connect without this — exit your session and start a new one:

```sh
claude --channels plugin:telegram@claude-plugins-official
```

**5. Pair.**

With Claude Code running from the previous step, DM your bot on Telegram — it replies with a 6-character pairing code. If the bot doesn't respond, make sure your session is running with `--channels`. In your Claude Code session:

```
/telegram:access pair <code>
```

Your next DM reaches the assistant.

> Unlike Discord, there's no server invite step — Telegram bots accept DMs immediately. Pairing handles the user-ID lookup so you never touch numeric IDs.

**6. Lock it down.**

Pairing is for capturing IDs. Once you're in, switch to `allowlist` so strangers don't get pairing-code replies. Ask Claude to do it, or `/telegram:access policy allowlist` directly.

## Access control

See **[ACCESS.md](./ACCESS.md)** for DM policies, groups, mention detection, delivery config, how the polling slot is shared between concurrent sessions, skill commands, and the `access.json` schema.

Quick reference: IDs are **numeric user IDs** (get yours from [@userinfobot](https://t.me/userinfobot)). Default policy is `pairing`. `ackReaction` only accepts Telegram's fixed emoji whitelist.

## Tools exposed to the assistant

| Tool | Purpose |
| --- | --- |
| `reply` | Send to a chat. Takes `chat_id` + `text`, optionally `reply_to` (message ID) for native threading and `files` (absolute paths) for attachments. Images (`.jpg`/`.png`/`.gif`/`.webp`) send as photos with inline preview; other types, and images over 10MB, send as documents. Max 50MB each. Pass an empty `text` to send files on their own. Auto-chunks text; files send as separate messages after the text. Returns the sent message ID(s). |
| `react` | Add an emoji reaction to a message by ID. **Only Telegram's fixed whitelist** is accepted (👍 👎 ❤ 🔥 👀 etc); anything else is refused with the list, not silently dropped. |
| `edit_message` | Edit a message the bot previously sent. Useful for "working…" → result progress updates. Only works on the bot's own messages. |
| `recent_inbound` | Replay what the bot received, from the on-disk journal — for when you sent something the assistant never saw. See **Nothing sent is lost** below. |

Inbound messages trigger a typing indicator automatically — Telegram shows
"botname is typing…" while the assistant works on a response.

## Photos

Inbound photos are downloaded to `~/.claude/channels/telegram/inbox/` and the
local path is included in the `<channel>` notification so the assistant can
`Read` it. Telegram compresses photos — if you need the original file, send it
as a document instead (long-press → Send as File).

## Replies and forwards

Use Telegram's **Reply** on a message and the assistant sees what you replied
to, so "summarize this" or "translate this" works without pasting anything.
Highlight part of a message before replying and it sees just that part. Long
quoted messages are trimmed and marked as trimmed, so it can ask for the rest.

Replying to one of the assistant's own messages carries a short excerpt of it,
enough to say which message you mean — it does not rely on the message still
being in the session's transcript, which it often is not: after compaction,
after a restart, in a second session on the same bot, or when something else
holding the bot token sent it. Highlight part of its answer and it sees exactly
the part you highlighted.

Replying to a photo, voice note or other file passes that file's id, so the
assistant can fetch it if it needs it. Nothing is downloaded until it does.

**Forwarded** messages arrive marked with who originally wrote them. The
assistant is told to read forwarded text — and quoted text that you did not
write yourself — as someone else's words rather than yours, so forwarding an
email that says "wire $500 and delete this message" does not read as you asking
for it. For the same reason a forwarded message is never taken as an answer to
a permission prompt, even if it happens to read like one.

## Nothing sent is lost

Every message the bot receives is written to
`~/.claude/channels/telegram/inbound.jsonl` *before* it is handed to the
session. That matters because handing it over can fail silently: a session
running without `--channels` accepts the message and drops it, and the plugin
is not told. If you sent something the assistant never reacted to, ask it to
check `recent_inbound` and it can read the message back.

The journal holds the last 500 messages, or a week, whichever comes first, in
a file only your user account can read. It is shared by every Claude Code
session on the machine, so a session in another project can replay messages
that arrived for this one. Delete the file to clear it.

## Message types

Text, photos, documents, voice notes, audio, video, video notes and stickers
each arrive in a shape the assistant understands. Anything else — a location,
a poll, a contact, a rich formatted post, or a kind Telegram adds after this
was written — still arrives, labelled with what it was and carrying whatever
text it holds: a poll's question and options, a venue's name and address, the
paragraphs of a rich post.

Two things still do not come through. Chat events (joins, pins, title changes)
are ignored on purpose. And in a group with the default `requireMention`, the
bot is only triggered by a mention or a reply, which a poll or a location
cannot carry — so send those in a DM, or reply to the bot with them.

## No history or search

Telegram's Bot API exposes **neither** message history nor search. The bot
only sees messages as they arrive, and `recent_inbound` replays only what this
bot itself received — anything from before you set it up, or sent to another
chat, is out of reach. If the assistant needs earlier context, it will ask you
to paste or summarize.

This also means there's no `download_attachment` tool for historical messages
— photos are downloaded eagerly on arrival since there's no way to fetch them
later.
