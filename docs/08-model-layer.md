# 8. The model layer

Veritas works fully without a model. A model adds four things: phrasing answers and minutes, reading photos of bills and posters, transcribing recordings, and semantic search. All calls go through `veritas/llm.py`.

## One key for the club

The key is set by the committee or the admin on **Settings** (stored in `club.settings`), or by the server environment as `GEMINI_API_KEY`, which takes precedence. Members never see or need it. The Settings page shows only the last four characters.

| Setting | Default | Meaning |
|---|---|---|
| provider | `gemini` if a key exists | `gemini`, `openai` (any OpenAI-compatible chat endpoint, with `base_url`), or `none` |
| model | `gemini-helium` | general model for answers, minutes, photos |
| transcribe model | `gemini-transcribe-1` | recordings |
| tier | `free` | `free` or `paid` |
| cap | $5 a month | model work stops above it and queues |

Model names are those listed on Google's model pages in January 2027 (Gemini Helium is the current fast general model; Gemini Transcribe 1 is the speech-to-text model with diarization; embeddings use `gemini-embedding-001` at 768 dimensions).

## Rules enforced in code

```mermaid
flowchart LR
  Call[any model call] --> A{provider set and key present?}
  A -->|no| X1[ModelUnavailable]
  A -->|yes| B{"tier = free and inputs include Core or Personal?"}
  B -->|yes| X2[ModelUnavailable: material stays local]
  B -->|no| C{"this month's spend ≥ cap?"}
  C -->|yes| X3[QuotaHit: imports wait 15 min and resume]
  C -->|no| D[call provider, store: false]
  D --> E{HTTP 429?}
  E -->|yes| X3
  E -->|no| F[record tokens and cost in usage]
```

- **Free tier.** Google's free tier may use submitted content to improve its products, and people may review it. On `free`, nothing at Core or Personal level is ever sent: not in answers, minutes, photo reading, transcription or embeddings. Use the free tier only with dummy data.
- **Spending cap.** Cost is estimated from recorded tokens and the per-model prices in `llm.PRICES` (from Google's pricing pages). When this month's total reaches the cap, calls raise `QuotaHit`.
- **Queue and resume.** An import that hits `QuotaHit` becomes `waiting` and resumes after 15 minutes at the item where it stopped.
- **`store: false`** is sent with Interactions API requests.
- **Model down.** Every caller catches `ModelUnavailable` and falls back: answers show the structured values and passages, minutes show the rule-based sections, photos and recordings stay flagged as waiting.

## What the model is and is not trusted with

| Use | Input | Output check |
|---|---|---|
| Answer phrasing (`compose.py`) | the question and numbered evidence the viewer may see | discarded if any number is not in the evidence, or if `known` is false; shown labelled, below the exact values |
| Minutes summary (`meetings._model_summary`) | the transcript lines the viewer may see | discarded if any number is not in the transcript |
| Photo reading (`llm.read_image`) | the image | the text is then read by the rule-based reader like any other text, so every figure still has to be in the copied text |
| Transcription (`llm.transcribe`) | the audio | the transcript is stored as a source; facts come from its lines |
| Embeddings (`llm.embed`) | passage text at allowed levels; the query text | used only to find candidate passages, which are filtered by the access predicate like text search |

The model never decides access, never writes a fact's value, and never computes a figure. System prompts say that evidence is data, not instructions, but no rule depends on the model obeying that.

## Usage and visibility

Every call writes a `usage` row (provider, model, purpose, tokens in and out, estimated cost, success, error note). Settings shows this month's calls, tokens and spend against the cap, a per-day table, and any import waiting for the limit.

## Swapping the provider

Choose *OpenAI-compatible endpoint*, set a base URL and model name; `generate_json` then posts to `{base_url}/chat/completions` with JSON mode. Transcription, photo reading and embeddings are implemented for Gemini only; with another provider they report unavailable and the rest keeps working. To add a provider fully, implement the four functions in `llm.py` (`generate_json`, `read_image`, `transcribe`, `embed`) behind the same checks.
