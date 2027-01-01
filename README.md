# Veritas — the club's shared memory

Everything the club says, sends, writes and decides flows into one memory. It arranges itself into a readable wiki, answers questions with their sources, and shows each person only what their post allows.

## Try it locally (demo club, no accounts needed)

Needs Python 3.12+ and PostgreSQL 16+ with the `pgvector` extension (macOS: `brew install postgresql@18 pgvector`).

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh                      # starts a private PostgreSQL in ./var/pg and the app on http://127.0.0.1:8000
```

Open http://127.0.0.1:8000, choose **Open the demo club**, then sign in as different members to see how each post sees the club differently. Demo connections are labelled **Simulated** everywhere.

See `STATUS.md` for what works, what is simulated and what comes next.
