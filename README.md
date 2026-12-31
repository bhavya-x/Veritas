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

![The operator desk compares the service register and the weekend memo, with a link to each source passage.](docs/images/desk.png)

## Demo: reopen yesterday’s answer

1. Run the Kestrel question in **Search** and select **Pin receipt**. Open both ownership citations before deciding which record to act on.
2. In a disposable demo register, reject the weekend memo’s ownership claim. Reopen the receipt. The original still shows both owners; the current graph shows one and explains the change. See the [receipt view](docs/images/receipt.png).
3. For the operational view, open **Impact** at `INC-042`. Follow the [downstream paths](docs/images/impact.png) to see which services depend on Relay and which passage justifies each step.

For a live LLM demonstration, the [local model instructions](docs/runbook.md#optional-local-model) use Ollama to select cited evidence. No API key is required. Model selection is optional and does not alter the filed receipt.

## Results and documentation

- **[Operator runbook](docs/runbook.md):** setup, imports, review, backup, recovery and verification. [Linux CI](https://github.com/bhavya-x/Veritas/actions/workflows/verify.yml?query=branch%3Aworkbench%2Fevidence-ledger) runs Python 3.10 and 3.13 contracts and Chromium workflows.
- **[Research paper (PDF)](docs/research.pdf) · [Markdown](docs/research.md):** across five controlled changes, revision-pinned links reopened the exact original passage **12/12** times; links to the same paragraph number in the latest revision did so **10/12** times. See the [case-by-case replay](evaluation/replay-readings.json).
- **[Retrieval readings](evaluation/readings.json) · [question labels](evaluation/questions.json):** at a three-passage limit, graph search found complete evidence for **14/24** answerable questions versus **15/24** for full text. On the cross-source subset, the scores were **2/8** and **0/8**, respectively. These are evidence counts on fictional documents, not general answer accuracy.
- **[Design decisions and related systems](docs/design.md):** why the source text, graph and search index share one database, and how this differs from the classroom prototype.

**Release boundary:** one trusted operator on a private workstation. There is no sign-in, per-document access control or retention policy. Do not expose the service as a shared enterprise endpoint. This branch has an independent Git history and requires no migration from the prototype.
