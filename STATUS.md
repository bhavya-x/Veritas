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

## Simulated
- Club mail, Drive, Calendar, Telegram and Meetings cards in the demo are marked Simulated: demo items were filed as if they came that way.
- Google sign-in is implemented but needs a client ID; the demo uses a labelled demo sign-in.
- No Gemini key yet: the rule-based reader does all reading; model phrasing, photo reading and audio transcription wait.

## Next
Stage 2: Apps Script bridge for club mail, Drive, Sheets and Calendar; live quarantine flow. Then the Chrome panel, MCP server, Telegram bot.

## Needed from the owner
See the list in the latest session message (Gemini key, club Google account, OAuth client, Telegram bot token, hosting accounts, real member list).
