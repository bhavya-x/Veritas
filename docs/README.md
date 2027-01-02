# Veritas technical handbook

Veritas is a shared memory for a college club (and later a company). It reads what the club says, sends, writes and decides; keeps every source as received; pulls out small, checkable facts; and composes a wiki and answers for each person from only what their post allows.

This handbook is for engineers who need to understand, run, change or audit the system. Every statement here is checked against the code on the `club/shared-memory` branch.

| Chapter | Read it when you want to know… |
|---|---|
| [1. Product and concepts](01-product.md) | what the product does, the vocabulary, and what every screen looks like |
| [2. Architecture](02-architecture.md) | the components, processes, modules, and why they are shaped this way |
| [3. Data model](03-data-model.md) | every table, the fact key, statuses and versions |
| [4. Ingestion](04-ingestion.md) | how a mail, chat, sheet or recording becomes sources, passages and facts |
| [5. Access control](05-access-control.md) | roles, levels, the money gate, and the rules that must never break |
| [6. Answers, wiki and club features](06-answers-and-wiki.md) | how questions are answered and pages are composed |
| [7. Integrations](07-integrations.md) | Apps Script, Telegram, Slack, Discord, MCP, the Chrome panel, mail questions |
| [8. The model layer](08-model-layer.md) | how Gemini is used, tier rules, spending cap, and the guards on model output |
| [9. HTTP reference](09-http-reference.md) | every route, who may call it, and how it is authenticated |
| [10. Operations](10-operations.md) | configuration, deployment, backups, export, limits and troubleshooting |
| [11. Testing](11-testing.md) | the test suite, the ten acceptance scenarios, and the screenshot script |
| [12. Extending and known limits](12-extending.md) | adding a connector, a fact kind or a provider; what is not done yet |

Also: [INSTALL.md](INSTALL.md) (step-by-step setup) and [`../STATUS.md`](../STATUS.md) (what works, what is simulated, what is next).

A printable version of this handbook is in [`Veritas-Technical-Handbook.pdf`](Veritas-Technical-Handbook.pdf).

## Thirty-second summary

```mermaid
flowchart LR
  subgraph In["Intake"]
    M[Club mail] --> AS[Apps Script in the club's Google account]
    D[Drive, Sheets, Calendar, Meet] --> AS
    T[Telegram bot]
    SD[Slack and Discord]
    U[Uploads: zip, WhatsApp export, recording]
  end
  AS -->|HTTPS push| V
  T --> V
  SD --> V
  U --> V
  V[Veritas app] --> PG[(PostgreSQL\nsources, passages, facts,\naccess, jobs, files, vectors)]
  V -. optional, filtered .-> G[Gemini]
  subgraph Out["Answers where people are"]
    W[Web app and phone]
    X[Chrome side panel and Gmail]
    B[Telegram, Slack, Discord]
    E[Reply by mail]
    A[Claude or ChatGPT via MCP]
  end
  V --> W & X & B & E & A
```

Three ideas hold the design together:

1. **Sources are kept as received; facts quote them exactly.** A fact is a short statement with the exact words and character offsets it came from. Figures are never computed or estimated.
2. **Access is decided in SQL, before anything is rendered, cached, or sent to a model.** Pages and answers are composed separately for each viewer.
3. **Nothing silently wins.** A clear update replaces an older value and keeps it as history. A real contradiction is shown side by side and sent to a person.
