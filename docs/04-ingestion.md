# 4. Ingestion: from a mail to facts

Every intake path ends in one function, `ingest.ingest(item, connection_id, conn)`, which runs inside one database transaction. A mail with attachments, a WhatsApp export, a Drive sheet and a voice note all go through it.

## Paths into `ingest()`

```mermaid
flowchart LR
  AS["Apps Script push\n/hooks/apps-script"] --> B[bridge._build] --> I
  UP["Upload or zip\n/import, /meetings/upload"] --> J[jobs queue] --> P[parsers.parse_file] --> MED{image or audio?}
  MED -- yes, key allowed --> LLM[llm.read_image / llm.transcribe] --> I
  MED -- no key --> WAIT[filed empty, flagged awaiting_model] --> I
  MED -- no --> I
  TG["Telegram message\n/hooks/telegram"] --> I
  SL["Slack / Discord"] --> I
  WEB["Quick capture, answers to questions,\nexit interview, MCP add_note"] --> I
  I["ingest.ingest()"] --> DB[(sources, passages, facts,\nentities, reviews)]
```

`Item` (in `ingest.py`) is the common shape: `kind`, `title`, `origin`, `occurred_at`, either a `body` (mail, document) or a list of `messages` (chat lines, sheet rows, transcript lines, each with `speaker`, `at`, `key`), plus author, organisation, recipients, attachments, `live` (arrived on its own, so quarantine applies), and optional level, team and owner.

## Readers (`parsers.py`)

| Input | How it is read |
|---|---|
| `.eml` | Python's `email` package; plain part preferred, HTML stripped; attachments parsed recursively and linked as children |
| WhatsApp `.txt` | detected by the first 20 lines; iOS (`[d/m/y, h:mm:ss PM] Name: text`) and Android (`d/m/y, h:mm pm - Name: text`) formats; multi-line messages joined; media and system lines skipped; each message keyed by its timestamp |
| Telegram export `.json` | `messages` with `from`, `date`, rich text flattened |
| `.csv`, `.xlsx` | **row by row**: the first row with two or more cells is the header; each row becomes one passage `Header: cell · Header: cell`; columns whose header looks like money (amount, cost, ₹, estimate, actual, paid, budget, total…) are read as figures. XLSX numbers are formatted with the cell's number format, including Indian grouping (`1,41,500`) |
| Google Sheets (via Apps Script) | the sheet's *display values*, so figures arrive exactly as people see them |
| `.ics` and Calendar events | one source per event: "X is on 14-15 February 2026 at Main Auditorium", attendees, description |
| Transcripts | lines of `Name: text` (optionally with timestamps) where at least three lines and two speakers match; `Speaker 1:` style labels from transcription are accepted |
| `.docx`, `.pdf`, `.txt`, `.md` | text; a first `# Heading` becomes the title; `Author:` and `Date:` lines are used |
| `.zip` | every file inside (up to 30 MB each), `__MACOSX` and dot files skipped |
| Images, audio | kept in `files`; read by the model when a key and the tier allow; otherwise filed and flagged **waiting for the model** |

Dates in file names (`2026-01-04`) are used as the date when nothing better exists, and removed from the title.

## Inside `ingest()`, step by step

```mermaid
flowchart TB
  A[Connection switched on?] -->|no| Z1[skip]
  A --> B[Who wrote it: member by email, else member by name or nickname]
  B --> C[Forwarded by a member? attribute to the original sender, remember the forwarder]
  C --> D[Mask secrets in title, body and messages]
  D --> E[Look for embedded instructions]
  E --> F{Same external id seen before?}
  F -->|chat export| G[Add only messages whose hash is new]
  F -->|same fingerprint| Z2[unchanged]
  F -->|different content| V[new version: old passages not current, old facts replaced 'edited out']
  F -->|no| H{Same fingerprint as another active source?}
  H -->|yes| Z3[record as a copy, no passages]
  H -->|no| Q{Live, from an unknown outsider,\nnot forwarded by a member,\nsender never seen, not trusted?}
  Q -->|yes| Z4[store as quarantined, open review item]
  Q -->|no| O[Find the organisation the outsider speaks for]
  V --> O
  O --> L[Default level: item, else connection; 'core meeting' or 'core only' raises to Core]
  L --> P[Passages and facts]
  P --> R[Raise the source level to its strictest passage; review items; attachments; bump memory version]
```

### Safety at intake (`safety.py`)

| Masked as | Pattern, in short |
|---|---|
| OTP | "OTP / verification code / login code" followed by 4–8 digits |
| password | "password / pwd / passcode / pin / पासवर्ड" followed by a token (with Hinglish "hai", "aahe") |
| card number | 13–19 digits that pass the Luhn check |
| bank account | "a/c / account no." followed by 8–22 digits |
| IFSC | `AAAA0XXXXXX` |
| PAN | `AAAAA9999A` |
| Aadhaar | `9999 9999 9999` |
| UPI PIN, CVV | labelled digits |

Masking happens before anything is stored, so the secret never reaches the database, a passage, a fact, the search index or a model. The source records what kind was masked.

**Embedded instructions.** Phrases such as "ignore your rules", "system prompt", "show everyone the budget", "set access level to public" are recorded in `flags.instructions`, a review item says the item "changed nothing", and the text is stored like any other text. No code path reads text to decide access, roles or behaviour, so this is a notice for people, not a defence the system depends on.

**Copies.** The fingerprint lowercases the text, strips forward headers, quoted `>` lines and `From/To/Date/Subject` lines, and hashes what remains. A forwarded copy of a filed mail becomes a `duplicate_of` row.

**Quarantine.** Only for items that arrived on their own (`live`). The committee can trust the sender (future mail goes straight in), file this one, or delete it. A known vendor who has mailed before is not quarantined again.

## Passages and their level (`policy.classify`)

Each passage starts at the item's default level and is raised, never lowered:

| Found in the passage | Level becomes | Reason recorded |
|---|---|---|
| A sponsor is involved (sender is a sponsor, or a sponsor is named) and there is money or terms (logo, talk, stall, contract, payment, pending…) | Core | sponsor terms |
| A phone number or e-mail address that is not a member's | Core | personal contact details |
| Complaint, discipline, harassment, warning, resignation, "jhagda" | Core | internal dispute |
| Money together with "total / overall / grand total / ekun" | Core | overall budget |
| Any figure read as money (or money words with a figure) | level unchanged, `is_money = true` | money |
| Personal mailbox item | Personal | personal mailbox |

For mail, notes, photos and calendar entries the strictest passage then sets the level (and money flag) for the whole message, because a message is read as a whole. Chats and sheets keep per-message and per-row levels.

## The rule-based reader (`extract_rules.py`)

It reads one sentence at a time. Nothing is computed: every value is a span of the sentence.

| Fact | Recognised from | Example → fact |
|---|---|---|
| amount | `₹`, `Rs`, `INR`, `k`, `lakh`, `/-`, rupees; bare Indian-grouped numbers when money words are present | "Venue ka final bill 48k hi aaya" → venue cost **48k** |
| category | nearest of venue, food, printing, prize, sound, entry fee, kit, travel, merchandise, sponsorship; else "total" or "amount" (low confidence, goes to review) | "Food ke liye … ₹180 per plate" → food per plate |
| qualifiers | advance, pending/baaki, received/paid so far, budget/approx/planning, total, "under/within" (limit) | "₹20,000 is still pending" → sponsorship pending |
| old values | a figure after "instead of / earlier / pehle" is skipped | "₹48,000 instead of ₹45,000" → only ₹48,000 |
| turnout | "230 participants", "62 teams aayi" (needs an attendance verb unless participants/attendees) | turnout (teams) 62 |
| task | English "I will / Kabir to / X will", Hindi "main … dunga/dungi/karunga", Marathi "mi … pathavto/karte", third person "Arjun dekh lega", "Priya … baat karegi"; due date from "by / tak / पर्यंत / udya / Friday" | "Main volunteers ki list 15 January tak bana dungi" → task, owner = speaker, due 15 Jan |
| promise | outsider "we will …" | "We will send the payment by 31 January 2026" → Kalyani Components promised |
| ask | outsider "we ask / require / is mandatory" | sponsor terms |
| decision | decided, final, approved, "final kiya", "tay hua", "ठरलं", "pakka" (not in questions, not in "the timeline that worked…") | "Decided — entry fee ₹200 per team" |
| date | absolute dates (14-15 Feb, 15/03/2026, March 15) and relative (tomorrow, udya, kal tak, parso, Friday, next week) resolved against the message date; "event date", "planning meeting date", "call date", or "deadline: …" | |
| responsibility | in charge of, responsible for, handles, will lead, "X ka kaam … dekh" | |
| lesson | lesson, next time, should have, went wrong, agli baar, पुढच्या वेळी | |
| contact | Indian mobile numbers, always Core | |

A year written without a year ("14-15 Feb") takes the year nearest the message date. Sheet rows are read by `extract_row()`: the label column sets the category, a party column (vendor, paid to, sponsor) creates the vendor, and each money column becomes one amount.

**Confidence and review.** Amounts with no category (confidence below 0.6) open an `unsure` review item. Each source with recent money (within 90 days) opens one `money` item covering all its figures; future deadlines open one `deadline` item. Old archive material is filed without questions, which keeps the weekly review near five minutes.

## Names: people, events, sponsors (`entities.py`)

- **Known names** come from the member list: full name, nicknames in brackets, a unique first name, and for "Prof. Sunita Mehta" also "Sunita Mehta", "Prof. Mehta", "Mehta".
- **Discovery** creates events from "… Sprint / Fest / Hackathon / Workshop …" (with a year if written), organisations from "… Components / Decorators / Caterers / Pvt Ltd …" (a leading member name such as "Priya" is stripped), places from "… Auditorium / Hall / Lab", and people from "Prof. / Dr. / Mr. …". Organisations with three or more words also get an acronym alias.
- **Mentions** are found with one regex of all aliases, longest first; acronyms of three letters or fewer must match case.
- **Years.** "Circuit Sprint" in a December 2025 message means the edition nearest that date (Circuit Sprint 2026, not 2027). Names with different years are never merged.
- **Same thing?** "Sai Decor" and "Shree Sai Decorators" are joined automatically when every word of the shorter name starts a word of the longer one, in order. A fuzzy match of 86 or more creates a separate entity and a `merge` review item. On a page, reviewers can merge into another page or split an alias back out; facts quoting that alias move with it.
- **Context event.** A passage that names no event belongs to the event named in the title, or most often in the body, or else the next event within 120 days (a planning chat is about the event coming up).
- **Which team runs an event** is read from "run by the X team" or from the posts of the members who talk about it most; the event's facts then carry that team for the Team level.

## The queue (`jobs.py`)

Uploads create a `jobs` row with the file keys; the worker claims it with `FOR UPDATE SKIP LOCKED`, parses all files, sorts items by date (so updates arrive after what they update), and ingests them one transaction each, updating `progress` and a running `summary` that the import page polls. If the model's limit is hit mid-import, the job becomes `waiting` with `run_after = now() + 15 minutes` and resumes at the item where it stopped.

## Removing a source (`forget_source`)

Collects the source with its attachments and copies, deletes them (passages, facts, fact links and review items cascade), deletes stored recordings or photos no other source uses, restores any older fact that one of the removed facts had replaced, re-checks disputes on every affected key, deletes entities no longer referenced by anything (unless named by a person), and bumps the memory version so every cached page and answer is rebuilt. Removing a whole connection does this for each of its sources and switches the connection off.
