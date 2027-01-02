# 2. Architecture

## Shape of the system

Veritas is one Python web application and one PostgreSQL database. Everything else is a thin adapter that runs somewhere it has to: a Google Apps Script inside the club's Google account, a Chrome extension in each member's browser, and the chat platforms' own webhooks.

**Who talks to the app, and how each is authenticated:**

```mermaid
flowchart LR
  GS["Apps Script in the club's Google account<br/>(Gmail, Drive, Sheets, Calendar, Meet)"]
  WEB["Web app / installed PWA"]
  EXT["Chrome extension<br/>(side panel, Gmail script)"]
  TG["Telegram"]
  SL["Slack"]
  DC["Discord"]
  AI["Claude / ChatGPT / Antigravity<br/>(remote MCP)"]
  V["Veritas app<br/>one uvicorn process"]
  GS -- "POST /hooks/apps-script<br/>bearer connection secret" --> V
  WEB -- "session cookie" --> V
  EXT -- "bearer panel token" --> V
  TG -- "POST /hooks/telegram<br/>secret header" --> V
  SL -- "POST /hooks/slack<br/>HMAC signature" --> V
  DC -- "POST /hooks/discord (Ed25519)<br/>and polling by the app" --> V
  AI -- "POST /mcp<br/>OAuth bearer" --> V
```

**Inside the app:**

```mermaid
flowchart TB
  R["Routes<br/>app, api, bridge, telegram, chats,<br/>mcp, meetings, club_features, export"]
  W["Background threads<br/>job worker, reminders and digests,<br/>Discord poller"]
  C["Write side<br/>ingest, parsers, extract_rules,<br/>entities, policy, safety"]
  Q["Read side<br/>memory, features, compose"]
  A["access.py<br/>Viewer and SQL predicates"]
  L["llm.py<br/>tier, cap, usage"]
  PG[("PostgreSQL<br/>pgvector, pg_trgm")]
  GEM["Gemini API"]
  R --> C
  R --> Q
  W --> C
  Q --> A
  A --> PG
  C --> PG
  C --> L
  Q --> L
  L -- "only permitted material" --> GEM
```

### Why this shape

| Decision | Alternative considered | Reason |
|---|---|---|
| One PostgreSQL database for text, facts, access, queue, files and vectors | A graph database plus a vector store plus object storage | One transaction covers a source, its passages, its facts and its review items. One backup. Access is one SQL predicate everywhere. Free hosts offer one database. |
| Apps Script pushes from inside the club account | A Google OAuth app reading Gmail and Drive | No Google verification, no refresh token that expires after 7 days in "testing" mode. The script runs as the account owner. |
| Rule-based reading first, model optional | Model-only extraction | Works with no key and on the free tier without sending Core material. Figures are exact by construction. The model adds phrasing, photo reading, transcription and semantic search. |
| Server-rendered pages (Jinja2) with a small script | A single-page app | Fast on cheap phones, works without JavaScript except the drawer and live progress, and every page is composed on the server for the viewer, which is where access must be decided. |
| Files stored in PostgreSQL (`files` table) | Local disk or object storage | Free hosts wipe the disk on every restart. Recordings and photos are kept only until they are read, and removed with their source. |
| Background work as threads in the web process | A separate worker service | Free hosting gives one process. The job queue uses `FOR UPDATE SKIP LOCKED`, so more processes can be added later without changes. |

## Processes and threads

One uvicorn process runs:

| Thread | Started in | What it does | Wakes |
|---|---|---|---|
| Request handlers | FastAPI | all HTTP routes | on request |
| `veritas-worker` | `jobs.start_worker()` | runs queued imports (`jobs` table), then embeds passages without vectors when a key exists | on `jobs.wake()` after a new job, otherwise every `VERITAS_POLL_SECONDS` (default 1800) |
| `veritas-reminders` | `telegram.start_reminders()` | one reminder per day for confirmed tasks due today or tomorrow; weekly digests on Mondays | hourly |
| `veritas-discord` | `chats.start_discord_poller()` | reads new messages in Discord channels the bot can see | every 120 s, only if `DISCORD_BOT_TOKEN` is set |

Set `VERITAS_WORKER=0` to run a process without background threads (the tests do this and drive the queue by calling `jobs.work_once()`).

At start-up the app applies `veritas/schema.sql` (idempotent `create … if not exists`) and, if a Telegram token and an `https://` public URL are configured, registers the Telegram webhook.

## Module map

| Module | Lines | Responsibility |
|---|---:|---|
| `app.py` | ~920 | FastAPI app, sessions, sign-in (Google and demo), the viewer, CSRF check, all web screens, setup, settings |
| `schema.sql` | ~360 | every table and index |
| `db.py` | ~90 | connection pool, `tx()`, `one/all/run`, `migrate()`, the memory version counter, `wipe()` |
| `access.py` | ~175 | `Viewer`, `viewer_for()`, the SQL access predicates, `narrowed()`, Core access logging |
| `ingest.py` | ~530 | `Item`, `ingest()`: masking, dedupe, quarantine, versions, passages, facts, updates and disputes, forget, release |
| `parsers.py` | ~350 | files to `Item`s: `.eml`, WhatsApp, Telegram JSON, CSV/XLSX row by row, `.ics`, transcripts, DOCX, PDF, text, zip, images, audio |
| `extract_rules.py` | ~370 | the rule-based reader for one passage or one sheet row; entity discovery |
| `entities.py` | ~200 | alias index, mentions, find-or-create, fuzzy "same thing?", event-year resolution, merge and split |
| `policy.py` | ~45 | default level and money flag for a passage |
| `safety.py` | ~80 | secret masking, embedded-instruction detection, content fingerprint |
| `textutil.py` | ~155 | amount and date patterns (Indian number grouping, lakh, k; Hindi and Marathi relative dates), sentences, keywords |
| `memory.py` | ~720 | read side: filtered fact and passage queries, page composition, answers, search (text and vector), home, timeline, map, review queue, time machine, caches |
| `compose.py` | ~50 | optional model phrasing of an answer, with the figure check |
| `features.py` | ~290 | handover pack, context brief, past attempts, playbook, exit interview, digest, start guide |
| `club.py` | ~170 | club, teams, people, posts, terms, member-list parsing, handover, the connection catalogue |
| `jobs.py` | ~210 | import queue, files in the database, media reading through the model, embeddings, the worker |
| `llm.py` | ~210 | provider calls (Gemini Interactions API, OpenAI-compatible), tier and cap checks, usage records, embeddings |
| `bridge.py` | ~210 | `/hooks/apps-script` and `/hooks/ping`; mail questions answered by reply |
| `api.py` | ~290 | panel API (`/api/ext/*`): ask, `??` recall, pre-send check, context; personal tokens |
| `mcp.py` | ~230 | OAuth 2.1 authorisation server and the MCP endpoint |
| `telegram.py` | ~290 | Telegram webhook, linking, group-safe answers, capture, media, reminders, simulator |
| `chats.py` | ~230 | Slack events and Discord interactions and polling, sharing Telegram's group logic |
| `meetings.py` | ~150 | minutes, uploads, naming speakers |
| `club_features.py` | ~120 | routes for playbook, exit interview, digest, start, time machine, who knows what |
| `export.py` | ~120 | full export and the weekly backup endpoint |
| `demo.py` | ~80 | the demo club and its archive |
| `templates/` | 41 files | Jinja2 pages; `_m.html` holds shared macros (level and status labels, source markers, value tables) |
| `static/` | | CSS, one small script, service worker, icons, bundled fonts |

Outside the Python package:

| Path | What |
|---|---|
| `integrations/apps-script/` | the bridge script and its manifest |
| `extension/` | Chrome MV3 extension: `panel.*`, `background.js`, `gmail.js`, `gmail.css` |
| `demo/` | demo club material, member list, live test items, a mixed-language recording |
| `scripts/` | local database, screenshots, bridge simulator, Gmail check |
| `tests/` | pytest suite |

## The life of a request

```mermaid
sequenceDiagram
  autonumber
  participant B as Browser
  participant MW as Middleware
  participant R as Route
  participant Acc as access.viewer_for
  participant Mem as memory.*
  participant C as cache
  participant DB as PostgreSQL
  B->>MW: GET /wiki/circuit-sprint-2026 (cookie "veritas")
  MW->>MW: POSTs only: same-origin check
  MW->>R: request
  R->>Acc: person id from session
  Acc->>DB: current terms and posts
  Acc-->>R: Viewer (core, teams, lead_teams, junior…), narrowed if "view as"
  R->>Mem: entity_page(viewer, slug)
  Mem->>C: key ("page", slug, viewer.signature(), as_of) + memory version
  alt cached
    C-->>Mem: page
  else not cached
    Mem->>DB: facts WHERE access predicate AND about this entity
    Mem->>DB: log each Core row in access_log
    Mem-->>C: composed page
  end
  Mem-->>R: page or None
  R-->>B: rendered page, or the same 404 "nothing here" page for missing and forbidden
```

- **Session.** Starlette's signed cookie (`veritas`, 30 days, `SameSite=Lax`, `Secure` when `VERITAS_HTTPS=1`). The secret is `VERITAS_SECRET` or a generated key in `var/session.key` on a laptop; a public `https://` deployment refuses to start without `VERITAS_SECRET`.
- **Cross-site requests.** Every `POST` must come from the same origin, except machine endpoints (`/hooks/*`, `/mcp`, `/api/ext/*`, `/oauth/*`), which carry their own authentication.
- **Viewer.** Rebuilt from the database on every request, so a handover takes effect on the next click.

## Caching and invalidation

`memory.cached(key, fn)` is an in-process LRU of 400 entries. Every key includes the viewer's access signature (a hash of posts, teams and narrowing), so two viewers never share a page. Every key also includes the **memory version**, a single counter in `memory_version` that is incremented by any write that can change what is visible (`db.bump()`): ingesting, forgetting, reviewing, merging, changing a level, a handover. Reading the counter is one indexed query, so several processes stay consistent without a shared cache.

## Security boundaries

| Boundary | Control |
|---|---|
| Web users | Google sign-in limited to invited addresses; demo sign-in only for a demo club |
| Apps Script | per-connection bearer secret, compared in constant time |
| Telegram | `X-Telegram-Bot-Api-Secret-Token` header |
| Slack | HMAC-SHA256 signature over timestamp and body, 5-minute window |
| Discord | Ed25519 signature |
| Panel | personal token (`vt_panel_…`), stored only as a SHA-256 hash, revocable |
| MCP | OAuth 2.1 authorisation code with PKCE (S256), dynamic client registration, personal access tokens |
| Model | tier rules and spending cap enforced in `llm.py`, not in prompts |
| Text inside sources | treated as data everywhere; instructions are detected, flagged and ignored |

## Technology

Python 3.12+ (3.13 in CI), FastAPI, Uvicorn, Jinja2, psycopg 3 with `psycopg_pool`, PostgreSQL 16+ (18 locally, 17 in Docker and CI) with `pgvector` and `pg_trgm`, RapidFuzz, openpyxl, pypdf, python-docx, httpx, cryptography. Front end: hand-written CSS and JavaScript, no framework, no CDN. Extension: Chrome Manifest V3. Bridge: Google Apps Script (V8).
