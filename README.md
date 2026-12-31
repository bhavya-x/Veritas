# Veritas / Evidence Ledger

A local workbench for the question that follows an answer: **which document said that, and does it still say it?**

Veritas stores source revisions, extracts explicit claims, and returns their supporting passages. Two sources can disagree without either disappearing. An operator can inspect both, change a review decision, and see whether a saved answer still holds.

## Run from this branch

Use Python 3.10+ with SQLite FTS5. Run these commands from the directory containing this README:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements.txt
.venv/bin/python -m ledger seed
.venv/bin/python -m ledger serve
```

Open **http://127.0.0.1:8765/**. `seed` is optional: it adds missing documents from a fictional railway operations register and never overwrites operator edits. Omit it for an empty register. Data stays in `var/ledger.sqlite` across restarts. No account, external model, CDN or database service is needed for the core application.

Try **Who owns the dependency of Kestrel?** The dispatch handover identifies Relay as the dependency. The service register and weekend memo disagree about its owner. Both paths must be visible.

See [the design decisions](docs/design.md) for the operating boundary and references. This is a new root branch, not a database migration from the classroom prototype.
