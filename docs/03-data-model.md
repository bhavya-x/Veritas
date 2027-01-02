# 3. Data model

All state lives in one PostgreSQL database, defined in `veritas/schema.sql`. The schema is applied at every start-up and uses `create … if not exists`, so it is safe to re-run. There is no separate migration tool yet; new columns are added with idempotent statements at the end of the file.

## The three layers

```mermaid
erDiagram
  connections ||--o{ sources : "brought in"
  sources ||--o{ passages : "split into"
  sources ||--o{ sources : "attachment of / copy of"
  passages ||--o{ facts : "quoted by"
  entities ||--o{ facts : "subject of"
  facts }o--o{ entities : "fact_entities (mentioned, party, owner)"
  entities ||--o{ aliases : "also called"
  facts ||--o| facts : "replaced_by"
  facts ||--o{ reviews : "flagged in"
  people ||--o{ terms : holds
  posts ||--o{ terms : "held through"
  teams ||--o{ posts : "belongs to"
  people ||--o| entities : "is"
  teams ||--o| entities : "is"
```

### Layer 1: sources and passages

**`sources`** — one row per item as received.

| Column | Meaning |
|---|---|
| `connection_id` | which intake it came through (cascade: removing a connection's sources removes everything below) |
| `kind` | `email`, `chat`, `file`, `sheet`, `transcript`, `calendar`, `note`, `image`, `audio` |
| `external_id` | the platform's id (`gmail:…`, `whatsapp:<chat>`, `gsheet:<id>:<sheet>`); unique per connection, used for edits and re-imports |
| `title`, `origin` | human title, and where it came from ("Club mail", "WhatsApp export: Sprint 2026 core") |
| `author_name`, `author_email`, `author_person_id` | who wrote it |
| `author_is_outsider`, `organisation` | set when the sender is not a member; `organisation` is the company they speak for |
| `occurred_at`, `received_at` | when it was written; when Veritas got it |
| `body` | full text after secret masking (empty for chats and sheets, whose text is in passages) |
| `body_hash` | content fingerprint, ignoring forward headers, quoted replies and punctuation: finds forwarded copies |
| `level`, `team_id`, `owner_id` | default access for its passages; `level` is raised afterwards to the strictest passage level |
| `status` | `active` or `quarantined` |
| `duplicate_of` | set for a forwarded or re-sent copy; such rows have no passages |
| `parent_id` | a mail attachment points to its mail |
| `flags` | `masked` (what was hidden), `instructions` (ignored orders), `awaiting_model` |
| `meta` | recipients, forwarder, Drive URL, file key of a recording, etc. |
| `version` | incremented when an edited document arrives again |

**`passages`** — one paragraph, chat message, sheet row or transcript line.

| Column | Meaning |
|---|---|
| `source_id`, `version`, `is_current` | older versions stay for history and for the time machine; only current ones are searched |
| `ordinal`, `start_at`, `end_at` | position and character offsets in the source body |
| `text`, `speaker`, `speaker_person_id`, `said_at` | the words and who said them when |
| `msg_hash` | identity of a chat message (`time|speaker|text`), unique per source: re-imports skip known messages |
| `level`, `team_id`, `owner_id`, `is_money`, `money_open` | access for this passage (see chapter 5) |
| `tsv` | generated full-text vector (`simple` configuration, works across English, Hindi and Marathi) |
| `embedding` | `vector(768)` from Gemini, filled only when a key exists and the tier allows it; HNSW cosine index |

**`files`** — uploads, recordings and photos keyed by SHA-256, stored as `bytea`. Removed with their source.

### Layer 2: facts and entities

**`facts`** — one small statement with its proof.

| Column | Meaning |
|---|---|
| `kind` | `amount`, `date`, `decision`, `task`, `promise`, `ask`, `contact`, `responsibility`, `turnout`, `lesson` |
| `attribute` | what it is about: `venue cost`, `sponsorship pending`, `event date`, `turnout (participants)`, `deadline: …` |
| `subject_id` | the entity it is about (usually an event; a sponsor for sponsorship facts with no event) |
| `fact_key` | `subject-slug|attribute` for single-valued kinds (amount, date, turnout); unique per passage position for the rest |
| `quote`, `quote_start`, `quote_end`, `passage_id`, `source_id` | the exact words and where they are |
| `value`, `value_num`, `currency` | the figure exactly as written (`48k`, `₹1,41,500`, `1.2 lakh`), and its number parsed from those words |
| `date_value`, `until_date`, `due_date` | parsed dates |
| `owner_person_id` | who must do it (tasks, responsibilities) |
| `attributed_to` | "Shree Sai Decorators" for outsider statements, shown as "… said" |
| `said_by_person_id` | the member who wrote or said it |
| `status`, `replaced_by`, `replaced_note` | `new`, `confirmed`, `disputed`, `replaced`; why it was replaced: `superseded`, `edited out`, `resolved in review` |
| `is_update` | the passage used update language ("revised", "instead of", "final", "badal…") |
| `confidence`, `extractor` | the reader's confidence; `rules` or a model name |
| `level`, `team_id`, `owner_id`, `is_money`, `money_open`, `level_override` | access (chapter 5) |
| `task_done`, `task_confirmed` | promise tracker state |
| `observed_at` | when the statement was made (drives "newer" and the time machine) |
| `confirmed_by`, `confirmed_at` | a person's check |

**`fact_entities`** — every entity a fact touches, with a role (`subject`, `mentioned`, `party`, `owner`). Pages and the connections map use it.

**`entities`** and **`aliases`** — events, people, teams, sponsors, vendors, places. A person or team entity links to `people` or `teams`. `merged_into` keeps merges reversible. `owner_team_id` says which team runs an event; facts about that event inherit the team for the Team level. Aliases keep a normalised form with a trigram index for fuzzy matching; `origin` is `member-list`, `auto` or `manual`.

### The club: people, posts, terms

```mermaid
erDiagram
  people ||--o{ terms : ""
  posts ||--o{ terms : ""
  teams ||--o{ posts : ""
  people {
    int id
    text name
    text email
    bool is_admin "technical admin: settings only"
    bool invited
  }
  posts {
    text title "Treasurer, Events Lead"
    role_kind role "core, lead, member, junior, alumni, advisor"
    int team_id
  }
  terms {
    date starts_on
    date ends_on "null = open"
  }
```

A person's access on a date is computed from the terms in force that day. A handover ends the old term the day before and starts the new one, so access moves at once.

### Work, review and everything else

| Table | Purpose |
|---|---|
| `reviews` | the review queue: `conflict`, `money`, `deadline`, `unsure`, `merge`, `quarantine`, `instruction`, with links to facts, entities or a source |
| `questions` | a question routed to a person; their answer is filed as a new source |
| `jobs` | queued imports with progress, summary, attempts and `run_after` (used when the model limit is hit) |
| `connections` | the intake catalogue: kind, enabled, simulated, default level and team, owner (personal mailboxes), secret, status, last sync |
| `access_log` | every time a Core row was returned to someone, and through which channel |
| `usage` | every model call with tokens and estimated cost |
| `api_tokens` | panel and MCP tokens, MCP refresh tokens, one-time Telegram link codes (hashed) |
| `oauth_clients`, `oauth_codes` | MCP dynamic client registration and short-lived authorisation codes |
| `chat_groups`, `chat_members`, `chat_links` | for Telegram, Slack and Discord: groups and their level, who is in each group, which platform user is which member |
| `outbox` | every message the bots sent (also what the simulator shows) |
| `reminders_sent` | one reminder per task per day; one digest per Monday |
| `memory_version` | the single counter that invalidates caches |
| `club` | name, club address, settings (tier, cap, key if set on the Settings page, trusted senders, Discord bookmarks), setup step, demo flag |

## Statuses and how they change

```mermaid
stateDiagram-v2
  [*] --> New: read from a passage
  New --> Confirmed: a person confirms in review
  New --> Disputed: another live fact with the same key has a different value
  Confirmed --> Disputed: a different value arrives
  Disputed --> New: the other value is removed or set aside
  Disputed --> Confirmed: chosen in review
  New --> Replaced: a clear later update, or the document was edited
  Disputed --> Replaced: set aside in review
  Replaced --> New: the replacing source is removed
```

Rules, in `ingest.apply_updates()` and `ingest.recompute_disputes()`:

- Facts with the same `fact_key` are compared by `value_num` when both have one, then by date, then by normalised text.
- A newer fact **replaces** an older one only if the newer passage uses update language, or both come from the same outsider (a vendor revising its own quotation). The older fact keeps its row, with `status = replaced` and `replaced_by`.
- Otherwise, two different live values make every live fact with that key **disputed**, and one `conflict` review item is opened.
- When only one distinct value remains, disputed facts return to `new` (or `confirmed` if a person confirmed them) and the conflict closes.

Worked example from the demo:

| Date | Source | Statement | Result |
|---|---|---|---|
| 10 Dec 2025 | vendor mail | "quotation … is ₹45,000" | new |
| 18 Dec 2025 | same vendor | "revised quotation … is ₹48,000 instead of ₹45,000" | ₹45,000 → replaced; ₹48,000 new. "instead of ₹45,000" is not read as a new claim. |
| 17 Feb 2026 | WhatsApp | "Venue ka final bill 48k hi aaya" | 48k = ₹48,000, agrees |
| 20 Feb 2026 | budget sheet | "Venue & stage · 52,000" | differs → both disputed, review item opened |

## Versions and edits

When a document arrives again under the same `external_id` with different content, its passages are marked `is_current = false`, its facts are marked replaced with note `edited out`, the new passages and facts are added under `version + 1`, and each old fact is linked to its successor with the same key. The time machine and source links to old passages keep working.
