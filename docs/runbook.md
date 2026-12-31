# Operator runbook

**Supported deployment:** one trusted user on a private workstation. The browser and server are on the same machine. The operator controls the database and any model daemon. This is not a shared web service.

## Open the right copy

In the original development checkout, the independent branch has a linked worktree at `.cache/ledger`. Open **that directory** in the editor or terminal. Do not remove it as a cache: the virtual environment and first demonstration database live there. The old `develop` tree is not needed to run the new code.

For another machine, clone the branch directly:

```sh
git clone --single-branch --branch workbench/evidence-ledger https://github.com/bhavya-x/Veritas.git Veritas-Ledger
```

Run the rest of the commands from the new worktree or clone root. Use Python 3.10 or newer with SQLite FTS5. The local acceptance run used macOS arm64 and Python 3.13; CI also exercises Ubuntu on Python 3.10 and 3.13. Installation requires network access; ordinary use after installation does not.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements.txt
.venv/bin/python -m pip check
```

`requirements.in` declares the dependencies; `requirements.txt` pins their distributions and hashes. There is no Node build step. The typefaces, layout and graph diagrams do not use third-party servers.

## Choose a register and start it

For a demonstration, the default database is `./var/ledger.sqlite`. For actual work, choose a **new file** in a private directory on local disk. Keep the same absolute `VERITAS_DB` setting for `seed`, `serve` and `backup`. Do not point it at another application's database, a synchronised folder, or a shared network filesystem.

```sh
# Optional isolated demo database, independent of the default register:
export VERITAS_DB="$PWD/var/presentation.sqlite"
.venv/bin/python -m ledger seed
.venv/bin/python -m ledger serve --port 8765
```

Open <http://127.0.0.1:8765/> in a browser. Stop with **Ctrl+C**. Restarting preserves all documents, reviews and receipts. The session key changes at restart; reload the page before submitting another edit. For a private empty register omit `seed`. There is no automatic fixture import at startup. Running `seed` again fills only missing keys; it is **not a reset**.

For a new seed the desk shows **12 source files, 38 passages, 19 claims awaiting review and one ownership conflict**. The count of recorded claims also includes rejected ones; the active graph does not. Audit entries are created by actual filings or reviews. An empty desk usually means a different database was selected, not an indexing delay.

## File and review evidence

1. Open **Sources → Add source**. Choose a stable file key such as `OPS-201`, enter the title and paste the original text. Blank lines separate passages. Or use **Import file**. Keep one key per logical document across releases.
2. Supported uploads: UTF-8 `.txt` / `.md` (optional BOM), and single-part `.eml` with a plain-text UTF-8 body and 7bit/8bit transfer encoding. The email header is not part of the stored text. Rich email, attachments, DOCX and OCR are not supported. On Linux the locked installation also enables text-based, unencrypted PDF extraction in a resource-limited child process. On macOS use the text or Markdown export instead. A PDF citation points into the extracted text, **not** a page rectangle in the original PDF.
3. Limits: one file, 4 MiB input, 120,000 decoded characters; PDF up to 32 pages and a six-second worker deadline. A rejected import publishes no partial revision. PDF extraction does not retain the binary. Retain the original outside Veritas when required.
4. The parser recognizes explicit statements such as `Beacon depends on Relay.` and `Noor Vale owns Beacon.` It also supports `blocks`, `uses`, `affects`, `replaces` and certain passive forms. Other prose stays searchable. A missing edge means that the extractor did not record one, not that no relationship exists. Do not rewrite a historical document to make the parser find a relationship; file a separately attributed clarification if there is one.
5. **Open passage** displays the exact paragraph, character offsets and revision. On the current revision, **Approve** or **Reject** records a decision in the audit log. Approval means the reviewer accepted the extraction. It does not resolve every question about the document's accuracy. Rejecting a claim removes it from active paths; it does not erase the original passage. Text mode can still quote it.
6. **Edit source → Save revision** keeps older revisions available. The browser sends the revision ID it edited. A stale edit returns 409 without replacing newer text. Copy the pending draft, open the current version and reconcile the differences. Imports using an existing key intentionally file another revision; prefer the edit form for concurrent tabs. Identical bodies are no-ops, even if the submitted title differs. Retired/added lists compare extracted triples, not every character. Unchanged facts in a new revision start pending again.

## Walk through a handover

Use a disposable seeded register for this sequence; the review changes its data.

| Action | What to check |
|---|---|
| On **Overview**, read both passages under **Who owns Relay?** | The service register names Inez Soto. The weekend memo names Arun Rao. The question is whether this is a permanent transfer, temporary cover or co-ownership. |
| On **Search**, select **Who owns the dependency of Kestrel?** | Each of the two paths starts at Kestrel, follows the dependency to Relay and cites the differing ownership evidence. None of the pending claims is labelled approved. |
| Select **Pin receipt** | The server reruns the query and files a snapshot. Its report initially says **Unchanged**. Original evidence is downloadable as JSON; **Print report** includes the current comparison. |
| Open the memo's citation. For the demonstration, reject its ownership claim, then reopen the receipt. | The original still contains both paths. The current result omits the rejected path. Drift reasons identify the review. This demonstrates a review decision, not a judgment about the fictional memo. |
| Open **Impact**, start at `INC-042`, select three hops | The incident blocks Relay; Tideboard depends on Relay; Harbor Desk depends on Tideboard. Expand **Hop evidence** at each level. A path expresses possible downstream impact, not proof of an outage. |
| Open a source, file a new version, then follow a citation into its previous revision | The current graph uses the new version. The old permalink still opens the exact cited passage and is read-only in the interface. |

Graph search accepts entity and relationship questions, including supported two-hop compositions. **Text baseline** searches passage wording and is often better for procedures or paraphrases. Results explicitly distinguish asserted paths from matching excerpts. No mode should be treated as independent confirmation that an operational decision is correct.

## Optional local model

The answer and citations work without a model. To offer **Use local model selection**, run a trusted local Ollama daemon and install the model you intend to use. Pulling a model is a one-time download; it is not part of starting Veritas. In a separate terminal, if needed:

```sh
OLLAMA_HOST=127.0.0.1:11434 OLLAMA_NO_CLOUD=1 ollama serve
```

With the daemon running:

```sh
ollama pull llama3.2:3b
.venv/bin/python scripts/check_local_model.py --model llama3.2:3b
VERITAS_MODEL=llama3.2:3b .venv/bin/python -m ledger serve
```

The daemon receives only the question and bounded evidence candidates. The model selects candidate numbers. The application validates them and shows the selected, already-cited text. A missing model, timeout or invalid selection does not replace the offline answer. No hosted API keys are needed. A receipt always pins the offline result, not the optional selection. The model status in `/api/session` indicates configuration, not availability.

## Back up and recover without replacing a live database

```sh
.venv/bin/python -m ledger backup "$PWD/var/ledger-before-review.sqlite"
```

The destination directory must exist. The command uses SQLite's online backup API, checks the snapshot, then publishes it at a **fresh** path. It refuses to overwrite a file. Backups and downloaded receipts contain source text: keep them off public drives and out of Git.

For a recovery drill, keep the original service and backup untouched. First make a working copy *from* the backup, then open that new file on a different port:

```sh
VERITAS_DB="$PWD/var/ledger-before-review.sqlite" .venv/bin/python -m ledger backup "$PWD/var/recovery-drill.sqlite"
VERITAS_DB="$PWD/var/recovery-drill.sqlite" .venv/bin/python -m ledger serve --port 8766
```

Check source counts and open a saved receipt and its old passage. Stop the drill service after inspection. To use the recovered copy, stop the original process, set `VERITAS_DB` to the verified working copy, and restart. Never combine a snapshot with sidecar files from another database. IDs and permalinks belong to one database lineage; independently reseeding a new database is not a restore.

## Failure handling and trust boundary

| Symptom | Operator action |
|---|---|
| Port busy | Use `--port 8766` and the corresponding origin. Do not stop an unidentified process. |
| No FTS5 module | Use a Python distribution with SQLite FTS5 support. Do not run a partial schema migration manually. |
| 403 during a write | Reload from the exact loopback URL; do not mix `localhost` and `127.0.0.1` or disable origin/CSRF checks. |
| 413 / 415 on import | Check the permitted size, format and platform above. Convert a retained source outside the app if needed. |
| 503 busy | Finish the outstanding review/model request; retry after a short wait. Keep a single server process per register. |
| An unchanged conclusion shows drift | Inspect the reasons. A new source revision gets new passage IDs even when a cited paragraph is identical. A warning asks for review; it is not a semantic contradiction verdict. |

The server binds IPv4 loopback. Host, origin and per-session CSRF checks limit browser access; the app sets a restrictive content-security policy and loads assets locally. These are not identity or authorization controls for multiple users. Other processes under the operator's OS account are trusted. There is no deletion/retention workflow, encrypted database format, centralized identity or tamper-proof audit. Use an encrypted local volume and restrict OS access. Do not put this app behind a public reverse proxy or add private data with incompatible retention requirements. Before organizational rollout, agree on ACLs, retention and recovery objectives, then test with a representative corpus and a documented threat model.

## Reproduce verification

```sh
.venv/bin/python -m pip install --require-hashes -r requirements-dev.txt
.venv/bin/python -m playwright install chromium --only-shell
LEDGER_BROWSER=1 .venv/bin/python -m pytest -q -rs
```

On a Linux CI image use `python -m playwright install --with-deps chromium --only-shell`. The tests use temporary databases and temporary loopback servers, not `VERITAS_DB`. Browser mode is opt-in; with it enabled a missing browser fails the suite. Desktop and narrow viewport tests also check focus, passage provenance, receipt download and print layout. A passing run does not establish general WCAG conformance or a security certification.

The [paired retrieval and replay study](research.md) lists separate reproduction commands and raw results. Rerunning those experiments rewrites only the corresponding readings under `evaluation/`; run them in a separate checkout if you need to retain both sets of timings.

To rebuild the [printable paper](research.pdf), install Pandoc on your `PATH` and the development dependencies and Chromium above. Run `.venv/bin/python scripts/render_paper.py`. It typesets `docs/research.md` locally without fetching fonts or rerunning the experiments; the output is `docs/research.pdf`.
