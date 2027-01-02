# 12. Extending Veritas, and known limits

## Adding an intake connector

1. Add the kind to `club.CONNECTIONS` (label, default level, the plain statement of what it reads). `create_club` creates the row.
2. Write an endpoint or poller that authenticates the platform, then builds an `Item` and calls `ingest(item, connection_id, conn)` inside `db.tx()`. Set `external_id` to something stable so re-deliveries are ignored, set `live=True` if quarantine should apply, and for chats pass `messages` with a stable `key` per message.
3. If it answers questions, reuse `chats.chat_event()` for group-safe answers.
4. Add a `/connect/<kind>` guide in `templates/connect.html` and a card action in `sources.html`.
5. Test: an unsigned request is refused, a message is filed, a junior gets nothing restricted.

## Adding a file format

Add a branch in `parsers.parse_file()` returning `Item`s. For tables, reuse `sheet_rows()` so rows are read one by one.

## Adding a fact kind

1. Recognise it in `extract_rules.extract()` and return a draft with `kind`, `attribute`, `quote_start`, `quote_end` (and `value` only if it is a span of the quote).
2. If it is single-valued (one current value per subject, like an amount), add it to `ingest.SINGLE_VALUED` so updates and disputes apply.
3. Give it a label in `memory.KIND_LABEL` and a section in `memory.entity_page`.

## Model extraction (recommended next step with a paid key)

Run the model on passages the tier allows, with a JSON schema of drafts. Accept a draft only if its quote is found verbatim in the passage and its value is found verbatim in the quote (`ingest.add_fact` already refuses a value that is not in the quote). Record `extractor` as the model name and keep the rule-based drafts when the model is unavailable.

## Adding a model provider

Implement `generate_json`, `read_image`, `transcribe` and `embed` for it in `llm.py`, behind the same `may_send` and `_check` calls, and record usage with `_record`.

## Changing access rules

All of it is in `access.py`. Change `_one_clause()` and add a test in `tests/test_access.py` for each role. Remember the three places that must agree: the predicate, `entity_visible`, and `Viewer.can_review`.

## Known limits

- **Reader tuned on the demo.** The rule-based reader was written against the demo club's material. Real material will need tuning, or model extraction.
- **Spoken numbers** ("bawan hazaar paanch sau") are not read as amounts; transcription usually writes digits.
- **Personal mailboxes** are designed (Personal level, owner-only, the `connections.owner_id` column) but have no connector yet.
- **No schema migrations** beyond idempotent statements; renaming or dropping columns needs a migration tool.
- **Single process assumed for reminders.** Running several processes could send a reminder twice in rare races; the job queue itself is safe.
- **No importer for exports.** `data/*.json` is written but not yet read back.
- **Search** uses PostgreSQL's `simple` text configuration (no stemming) so that mixed languages work; vector search covers paraphrases when a key exists.
- **Untested against real services**: see chapter 11.
