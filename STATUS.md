# Status

Branch `club/shared-memory` (independent history). Local worktree: `.cache/club` inside the original checkout.
Run: `./run.sh` → http://127.0.0.1:8000. Tests: `.venv/bin/python -m pytest -q tests` (uses database `veritas_test`).

## Works (stage 1)
- Three layers in one PostgreSQL store (`veritas/schema.sql`): sources kept as received (who, when, where from), facts with exact quote, passage link, date, status and level, wiki pages composed per viewer.
- Demo club "Resonance" (13 members, two terms of posts) and a year of material: mail, WhatsApp and Telegram exports, budget sheet, meeting transcript, calendar, reports. Loaded through the real bulk import.
- Bulk import (zip or files) with progress and a summary of what was found; forwarded copies recognised; secrets masked; embedded instructions flagged and ignored.
- Rule-based reader for English mixed with Hindi and Marathi: amounts (quoted exactly), dates, decisions, tasks and promises with owner and due date, turnout, lessons, responsibilities, contacts. Sheets read row by row. Outsider claims recorded as "X said".
- Updates vs contradictions: a clear update ("revised", "instead of", a vendor revising its own quote) replaces with history; otherwise both values are kept and flagged Disputed with a review item.
- Names: nicknames from the member list, acronyms, "Sai Decor" = "Shree Sai Decorators", event years resolved from dates; merge and split on the page.
- Access: posts with terms, five roles, four levels, money gate (never juniors; leads for their own team; members only per-item override), strictest-level rule, filtering in SQL before anything renders, identical "nothing here" for missing and forbidden, core views logged, view-as that only narrows. 12 access tests.
- Screens: home (ask, what needs you, what changed, coming up, quick capture), wiki with sidebar, contents and source markers opening the original passage highlighted, money index, timeline, connections map in columns, review queue with one-key actions, tasks, sources with pause and remove-and-forget, people with handover, handover pack, settings with key, tier, cap and usage, first-run setup, "did we try this before?". Light and dark. Installable (manifest and service worker).

## Works (stage 2)
- Apps Script bridge (`integrations/apps-script/Code.gs`) for the club account: mail with attachments every minute, Drive folders and later edits, Sheets as displayed values, Calendar, Meet transcript docs; wakes a sleeping host and only advances its bookmark after the server accepts. Setup page: `/connect/google`.
- Intake endpoint `/hooks/apps-script` authenticated by the connection secret. Unknown senders go to quarantine (trust sender / file once / delete). Known vendors and mail forwarded by a member are accepted; forwarded mail is attributed to the original sender.
- Members can mail a question to the club address and get a reply built from what they may see; unknown senders get nothing.
- Drive/Sheet edits create a new version; removed figures are kept as history. Chat exports dropped in again add only new messages.
- Review only asks about recent money and future deadlines; old history is filed without questions. `scripts/simulate_bridge.py` pushes mail exactly as the script would, marked simulated.

## Works (stage 3)
- Chrome side panel (`extension/`, MV3): icon or Ctrl/Cmd+Shift+Y on any site, right-click “Ask Veritas about …”, ask box with sources, status and level, copy context. Signs in with a personal panel token (`/connect/extension`), so it sees what that member sees.
- Gmail help (off until switched on; reads only the draft): type `??` for the value, its source and date, one click inserts it. Before sending, a quiet check holds the mail when a figure differs from the record, or a restricted figure is addressed to a member not cleared for it or to someone outside the club. Suggestions while typing are a separate switch, off by default.
- Verified in Chromium on a mock compose window (`scripts/check_gmail.py`); not yet run inside real Gmail.

## Works (stage 4)
- Remote MCP server at `/mcp` (Streamable HTTP, JSON responses) with OAuth 2.1 + PKCE, dynamic client registration and protected-resource metadata; each person signs in as themselves (`/connect/ai`). Tools: ask, search, open_page, my_tasks, add_note.
- Copy context: dated brief per page, filtered to the role; Core left out unless a core member deliberately includes it, with a warning.
- Telegram bot (`veritas/telegram.py`): webhook with secret, member linking by one-time link, private answers as the member, group answers limited to what every member of the group may see (rest sent privately), group messages filed, quick capture, voice notes and photos queued for the model, /tasks, /askcommittee, daily reminders for confirmed tasks. Without a token, a labelled simulator on `/connect/telegram` runs the same code.

## Works (stage 5)
- Meetings (`/meetings`): Meet transcript docs arrive through the Apps Script; recordings and phone voice notes are uploaded (or sent to the Telegram bot), transcribed with Gemini Transcribe 1 with speakers separated (diarization up to 15 minutes per request), then turned into minutes: present, topics, decisions, tasks with owners and dates, figures, dates, open questions, transcript. “Who was speaking?” names speakers and re-reads the meeting so tasks get the right owners.
- Demo recording `demo/live/Sprint 2027 planning call 2027-01-03.m4a` (34 s, English and Hindi, two macOS voices). The full pipeline is tested with a stand-in transcription; a real transcription needs the key.
- WhatsApp exports: repeated drops add only new messages (tested). Calendar: Apps Script and .ics files.
- Slack: Events API with signature check, only invited channels, messages filed, mentions answered group-safe with the rest sent by DM. Discord: signed /ask interactions and a two-minute poller of channels the bot can see (a sleeping host can't keep Discord's websocket open). Both tested with signed or simulated events; not connected to real workspaces.

## Works (stage 6)
- Handover pack per post (open work, promises, money still open, deadlines, contacts, organisations, how last year went) — from People or after a handover.
- Exit interview (`/exit/<person>`): gaps in what a senior handled (open tasks, events with no cost, turnout or lessons, disputed figures, vendor contacts) as questions; answers filed with them as the source; can be sent on Telegram.
- Did we try this before (`/ideas`, or ask “did we ever…”), event playbook (`/playbook/<event>`: checklist with target dates counted back from the next edition, week-by-week of past editions, lessons), sponsor and vendor memory (who dealt with them, what they asked, what is still owed), promise tracker (`/tasks` + reminders), who knows what (`/knows` and “Knows about” on person pages), what changed (home) and weekly digest per role (`/digest`, Mondays on Telegram), time machine (`/time-machine`: a page as it stood on any date, side by side with today), new member start (`/start`).

## Works (stage 7)
- Install guide `docs/INSTALL.md`: laptop, free hosting (Render free web service + Neon free PostgreSQL, with the real limits), company server (`docker-compose.yml`: pgvector, app, nightly `pg_dump` kept 14 days). `render.yaml`, `.env.example`, `Dockerfile`.
- Files (uploads, recordings, photos) are stored in PostgreSQL, because free hosts wipe their disk; removing a source deletes its recording too. The pool lets Neon scale to zero; the Apps Script ping keeps Render awake within its 750 hours.
- Full export (`/export.zip`, core only): wiki as Markdown, every source, facts CSV, tables JSON. The Apps Script saves one to the club's Drive weekly and keeps eight.
- Vector search: with a key, passages get Gemini embeddings (768 dimensions, HNSW index) and search merges them with full text, under the same access filter. Core is never embedded on the free tier.
- Telegram webhook registers itself on start. 49 tests (`tests/`), GitHub Actions workflow `.github/workflows/tests.yml` with a pgvector service.

## Simulated or untested
- The demo club's Club mail, Drive, Calendar, Telegram and Meetings cards are marked Simulated.
- Not run against real services yet (need credentials): Google sign-in, Apps Script in a real Google account, Gemini (answers phrasing, photo reading, transcription, embeddings), Telegram, Slack, Discord, hosted MCP clients, the extension inside real Gmail (tested on a mock compose window), the Docker image (Docker was not running on the build machine).
- Scenario 6 uses a stand-in transcript for the demo recording until a key is added.

## Next
1. With the credentials below: deploy to Render + Neon, connect the club account, run the ten scenarios live.
2. Tune the rule-based reader on the club's real material (it is tuned on the demo); with a paid key, add model extraction checked against exact quotes.
3. Personal mailboxes (off by default, per-label, owner-only until shared) are designed in the access layer (Personal level) but have no connector yet.

## Needed from the owner
1. Gemini API key, and whether the club will use the paid tier (real data) or free (dummy data only).
2. The club's Google account (the club mail address) to install the Apps Script; the Drive folder IDs to watch; whether it is Workspace (Meet transcripts) or gmail.com.
3. A Google Cloud OAuth client (Web) for sign-in, or permission to create one in the club account.
4. Telegram bot token from @BotFather (privacy mode disabled) and the groups to add it to.
5. Neon and Render accounts (or another host), and a domain if wanted.
6. The real member list with posts, teams and terms; who is the technical admin.
7. Optional: Slack or Discord admin access; one old WhatsApp export and a budget sheet to tune the reader.
