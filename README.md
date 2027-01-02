# Veritas — the club's shared memory

Everything the club says, sends, writes and decides flows into one memory without anyone uploading. It arranges itself into a readable wiki. Anyone can get an answer where they already are — the web app on their phone, a side panel in Gmail, the Telegram bot, a mail to the club address, or their own AI assistant — and sees only what their post allows. Every answer shows where it came from.

## Try it in two minutes

```sh
brew install postgresql@18 pgvector      # or PostgreSQL 16+ with pgvector
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh                                 # http://127.0.0.1:8000
```

Choose **Open the demo club**: Resonance, a college electronics club with a year of dummy mail, WhatsApp chats, a budget sheet, meeting transcripts and a calendar. Sign in as Aditi (treasurer), Tanvi (events lead) and Sneha (junior volunteer) and ask *“What did last year's Circuit Sprint cost?”* — each gets a different answer, and Sneha's is the same as if the figure did not exist.

- `docs/` — the technical handbook: architecture, data model, ingestion, access control, integrations, operations, with screenshots of every screen ([start here](docs/README.md), or the [PDF](docs/Veritas-Technical-Handbook.pdf)).
- `docs/INSTALL.md` — free hosting for a club (and its real limits), Docker for a company, backups.
- `STATUS.md` — what works, what is simulated, what is next, what is needed.
- `integrations/apps-script/` — the script that runs inside the club's Google account.
- `extension/` — the Chrome side panel.

## How it works

Three layers in one PostgreSQL database: **sources** kept as received; **facts** read from them (amounts, dates, decisions, tasks, promises, contacts), each with its exact quote, date, status and access level; and **wiki pages** composed for each viewer from the facts they may see. Figures are always quoted from the source, never computed. A newer statement does not silently win: clear updates replace with history, contradictions are flagged for a person. Access is filtered in SQL before anything reaches a screen, a cache or a model.
