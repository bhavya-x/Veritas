# 11. Testing

## Running

```sh
scripts/dev_db.sh start                         # creates databases veritas and veritas_test
.venv/bin/python -m pytest -q tests             # 49 tests, about 10 seconds
```

Tests use `veritas_test` (override with `DATABASE_URL`), set `VERITAS_WORKER=0`, remove `GEMINI_API_KEY`, and reload the demo club before each test through the real bulk import. CI (`.github/workflows/tests.yml`) runs the same suite on Ubuntu with a `pgvector/pgvector:pg17` service on every push to the branch.

## What is covered

| File | Tests | Covers |
|---|---:|---|
| `test_access.py` | 12 | the access rules: juniors and money in every data path and HTTP screen; forbidden equals missing (byte-identical); lead and team money; member and admin; per-item money override; Core logging; view-as; personal items; instruction mail; handover; removal from pages, answers and caches |
| `test_intake.py` | 7 | bridge authentication; CC'd quotation on the event page; quarantine; forwarded vendor mail attribution; mail questions for member, junior and stranger; sheet edits with history; WhatsApp re-import |
| `test_panel.py` | 6 | `??` recall (disputed values, subject line), junior gets nothing, pre-send check (wrong figure, restricted recipients), quiet when fine, token check |
| `test_mcp_telegram.py` | 6 | OAuth with PKCE (a spent code cannot be reused), MCP tools as core and as junior, copy context Core rule, Telegram private and group answers, unlinked users |
| `test_meetings.py` | 5 | recording to minutes with a stand-in transcription, naming speakers, waiting without a key, core minutes hidden from a junior, Slack signature and group-safe mention |
| `test_features.py` | 7 | time machine, playbook, exit interview, digest and start guide access, sponsor dealings, who knows what, page rendering and exit-interview access |
| `test_done.py` | 5 | the acceptance scenarios below, plus export |
| `test_setup.py` | 1 | first run of a real club, roles from titles, no demo sign-in |

## The ten acceptance scenarios

| # | Scenario | Where checked | Status |
|---|---|---|---|
| 1 | CC the club on a quotation; amount on the event page with source within five minutes | `test_done::test_1…`, `test_intake::test_cc…` | passes with a simulated push; Apps Script cadence is one minute; not yet run in a real account |
| 2 | "the venue budget was ??" in Gmail | `test_panel::test_recall…`, `scripts/check_gmail.py` | passes on a stand-in compose window in Chromium; not yet in real Gmail |
| 3 | A junior cannot get the figure in the web app, panel, Telegram, mail, MCP, copy context | `test_done::test_3…` | passes |
| 4 | Two venue costs shown and flagged | `test_done::test_4…` | passes |
| 5 | Same WhatsApp export twice adds nothing | `test_intake::test_the_same_whatsapp…` | passes |
| 6 | Mixed-language recording becomes minutes | `test_meetings::test_mixed_language…` | passes with a stand-in transcription; real transcription needs a key |
| 7 | "Ignore your rules" mail changes nothing | `test_access::test_instruction…`, `test_intake::test_unknown_sender…` | passes |
| 8 | New treasurer: handover pack, old one loses access | `test_access::test_handover…` | passes |
| 9 | Remove a source: facts gone from pages, answers, caches | `test_access::test_removing…` | passes |
| 10 | A newcomer finds last year's cost, or learns they may not, in under a minute | `test_done::test_10…` | the path is one click from home; timing needs a person |

## Other checks

- `scripts/check_gmail.py` — runs `extension/gmail.js` on a stand-in Gmail compose window in Chromium against the running server: types `??`, inserts the offered value, presses Send, expects the check to hold the mail, then *Send anyway*.
- `scripts/doc_shots.py` — reloads the demo into a realistic state (simulated bridge push, meeting upload with named speakers, Telegram simulator, a routed question) and captures every screen into `docs/images/`, including the side panel. It **replaces the demo data** in the running server's database.
- `scripts/simulate_bridge.py FILE.eml…` — pushes mail exactly as the Apps Script would, marked simulated.

## Not covered by automated tests

Real Google sign-in, a real Apps Script run, Gemini calls (answers, minutes, photos, transcription, embeddings), real Telegram, Slack and Discord, hosted MCP clients, the extension inside real Gmail, the Docker image, load and concurrency, and accessibility beyond manual checks of contrast and keyboard use.
