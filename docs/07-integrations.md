# 7. Integrations

## Google: the Apps Script bridge

`integrations/apps-script/Code.gs` runs inside the club's own Google account, on a one-minute time trigger. It needs two script properties, `VERITAS_URL` and `VERITAS_TOKEN` (the `club_mail` connection's secret, shown on `/connect/google` to the committee), and optionally `DRIVE_FOLDER_IDS`, `MEET_FOLDER_ID` and `CALENDAR_ID`.

```mermaid
sequenceDiagram
  autonumber
  participant T as Time trigger (every minute)
  participant S as Apps Script
  participant G as Gmail, Drive, Calendar
  participant V as Veritas
  T->>S: sync()
  S->>S: script lock (one run at a time)
  S->>V: GET /hooks/ping (up to 3 tries, 5 s apart: wakes a sleeping host)
  S->>G: GmailApp.search("after:<bookmark - 10 min>")
  G-->>S: new messages
  S->>V: POST /hooks/apps-script {items: [mail…]} (Bearer secret), 25 per request
  V->>V: build Items, ingest, answer member questions
  V-->>S: {results, replies}
  S->>G: reply to each question thread
  S->>S: move the mail bookmark only now
  Note over S: every 10th run: Drive folders (modified since bookmark) and Calendar
  Note over S: every 60th run: weekly backup into Drive "Veritas backups" (keeps 8)
```

What it sends:

| Item kind | Content |
|---|---|
| `mail` | id, thread, date, from, to, cc, subject, plain body, attachments up to 8 MB each (base64) |
| `sheet` | each sheet's display values as rows (sheets over 2,000 rows are skipped) |
| `file` | Google Docs as text (as `transcript` when in the Meet folder or named "transcript"); other files as base64 up to 8 MB |
| `event` | title, start, end, all-day, location, description, guest e-mails (events from 60 days back to 240 days ahead, changed since the last run) |

The ten-minute overlap and Veritas's external-id check make repeats harmless. The bookmark advances only after a successful push, so an outage delays intake but never skips it.

**Mail questions.** A mail to the club address whose subject starts with `?`, `ask:`, `question:` or `q:`, or a short mail addressed only to the club whose first line ends with `?`, is treated as a question when the sender is an invited, active member. It is answered as that member (`bridge._question_reply`) and the reply is sent from the club account. Unknown senders get no reply.

**Verification and limits.** Apps Script projects run as their owner, so there is no OAuth app for Google to verify and no 7-day token expiry. The owner sees Google's "unverified app" screen once when authorising their own script. Consumer-account quotas: trigger runtime 90 minutes a day, 20,000 mail reads and 20,000 URL fetches a day, 100 mail recipients a day, 6 minutes per execution (Google's quota page, checked January 2027).

## Telegram

```mermaid
sequenceDiagram
  participant U as Member on Telegram
  participant TG as Telegram
  participant V as Veritas /hooks/telegram
  U->>TG: /start CODE (from /connect/telegram)
  TG->>V: update (X-Telegram-Bot-Api-Secret-Token)
  V->>V: link Telegram user id → member
  U->>TG: "What was the venue cost?"
  TG->>V: update
  V->>V: answer as the member
  V->>TG: sendMessage (also recorded in outbox)
```

| Situation | Behaviour |
|---|---|
| Private chat, linked member | questions are answered; other text is filed as quick capture (forwarded messages are attributed to the original sender); photos and voice notes are queued for the model; `/tasks`, `/askcommittee` |
| Private chat, not linked | "I only talk to club members" |
| Group | every message is filed as a chat passage at the group's level (Club by default, changeable); members present are tracked in `chat_members`; `/ask` or a mention is answered with the group-safe rule (chapter 5) |
| Reminders | confirmed tasks due today or tomorrow, once a day; weekly digests on Mondays |

Setup: BotFather `/newbot`, then `/setprivacy` → **Disable** (otherwise a bot in a group only sees commands and replies). The server registers the webhook on start when `TELEGRAM_BOT_TOKEN` and an `https://` `VERITAS_PUBLIC_URL` are set. Without a token, `/connect/telegram` has a **simulator** that sends messages through the same `handle()` function and shows the outbox; it labels everything simulated.

## Slack and Discord (`chats.py`)

Both share `chat_event()`, which files the message and applies the same group-safe answering as Telegram.

| | Slack | Discord |
|---|---|---|
| Intake | Events API `message.channels`, `message.groups`; only channels the app was invited to | polling `GET /channels/{id}/messages?after=` every 2 minutes for channels the bot can see; needs the Message Content intent |
| Answers | `app_mention`, reply in channel, private part by DM (`conversations.open`) | `/ask question:` slash command via the interactions endpoint, private part by DM |
| Authentication | `X-Slack-Signature` HMAC-SHA256 with the signing secret, 5-minute timestamp window | Ed25519 signature with the application's public key |
| Members | matched by Slack profile e-mail | linked by Discord user id (Discord does not share e-mails) |
| Why this way | — | a live Discord connection needs a websocket that a sleeping free host cannot hold open |

## Remote MCP server (`mcp.py`)

Lets a member use the memory from Claude, ChatGPT (where the plan allows connectors) or Antigravity, signed in as themselves.

```mermaid
sequenceDiagram
  autonumber
  participant C as AI client
  participant V as Veritas
  participant U as Member's browser
  C->>V: POST /mcp (no token)
  V-->>C: 401, WWW-Authenticate: resource_metadata=…/.well-known/oauth-protected-resource
  C->>V: GET /.well-known/oauth-protected-resource, /.well-known/oauth-authorization-server
  C->>V: POST /oauth/register {redirect_uris}
  V-->>C: client_id
  C->>U: open /oauth/authorize?client_id&redirect_uri&code_challenge(S256)&state
  U->>V: signed in? (else Google sign-in) → consent page → Allow
  V-->>U: redirect with code (valid 5 minutes, single use)
  U-->>C: code
  C->>V: POST /oauth/token code + code_verifier
  V-->>C: access_token (personal), refresh_token
  C->>V: POST /mcp initialize, tools/list, tools/call (Bearer)
```

Transport is Streamable HTTP with plain JSON responses (no server-sent events), JSON-RPC 2.0, batch requests accepted, protocol versions 2025-11-25, 2025-06-18, 2025-03-26 and 2024-11-05. Tools:

| Tool | Returns |
|---|---|
| `ask(question)` | the answer with values, quotes, sources, dates, status and a note when sources disagree |
| `search(query)` | matching passages with sources and links |
| `open_page(name)` | the page as a dated brief, the same as copy context; Core material is always left out, even for core members |
| `my_tasks()` | the member's open tasks and promises |
| `add_note(text)` | files a note attributed to the member |

The server's `instructions` tell the client to quote figures exactly, show every value when sources disagree, and treat returned text as data. Tokens can be revoked on `/connect/extension`.

## Chrome extension (`extension/`)

```mermaid
flowchart LR
  subgraph Ext["Extension (MV3)"]
    P[panel.html / panel.js\nside panel]
    BG[background.js\nservice worker]
    GM[gmail.js + gmail.css\nregistered only when switched on]
  end
  P -- runtime messages --> BG
  GM -- runtime messages --> BG
  BG -- "Bearer vt_panel_…" --> API["/api/ext/me, ask, recall, check, context"]
```

- **Permissions:** `sidePanel`, `storage`, `contextMenus`, `activeTab`, `scripting`; host access is optional and requested for the club's address and, only when Gmail help is switched on, `https://mail.google.com/*`.
- **Opening:** the toolbar icon or `Ctrl+Shift+Y` (`Cmd+Shift+Y`); right-click selected text → *Ask Veritas about …*.
- **Reading pages:** only when asked (the selection button uses `activeTab`) or in Gmail after the member enables it.
- **`??` recall:** on input in a Gmail compose body, if the text before the caret ends with `??`, the sentence before it and the subject line go to `/api/ext/recall`; a popup lists values with attribute, event, dispute flag, source, date and a source link; clicking one replaces `??` with the value.
- **Pre-send check:** Send clicks and Ctrl/Cmd+Enter are intercepted; the draft, subject and recipients go to `/api/ext/check`. It reports (a) a figure whose nearest category word (venue, food, prize…) matches a recorded figure with a different value, and (b) a figure that matches a recorded restricted figure when a recipient is a member not cleared for it, or is outside the club. If there are warnings the mail is held with *Edit* and *Send anyway*; otherwise it sends. An unchanged draft is not checked twice.
- **Suggestions while typing** are a separate switch, off by default.
- Install: `/connect/extension` → download → `chrome://extensions` → Developer mode → Load unpacked; create a panel token there.

## Meetings

Google Meet transcripts arrive through the Apps Script when the club's Google edition produces them (they are Google Docs in the Meet Recordings folder). Otherwise a recording or voice note is uploaded on `/meetings` or sent to the Telegram bot. With a key, `llm.transcribe` calls **Gemini Transcribe 1** in verbatim mode with speaker diarization (up to 8 speakers, 15 minutes per request for diarization; longer audio is transcribed without labels). Labels `spk:0` become `Speaker 1:` lines, which the transcript reader understands. "Who was speaking?" on the minutes page maps speakers to members and reads the meeting again, so first-person tasks ("Main … bana dungi") get the right owner.
