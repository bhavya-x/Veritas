# 6. Answers, wiki and club features

Everything in this chapter is in `memory.py` and `features.py` and runs as a specific viewer.

## Answering a question (`memory.answer`)

```mermaid
flowchart TB
  Q[Question] --> E[Find entities named in it, visible to the viewer]
  E --> Y{"'last year' / 'this year' / '2026'?"}
  Y -->|yes| YE[choose the edition of the event for that year]
  Y --> K[What is wanted: amount, date, turnout, who]
  YE --> K
  K --> C[Categories in the question: venue, food, sponsorship, total…]
  C --> F[Candidate facts: right kind, about the subject, filtered by access]
  F --> S[Score each: category match, subject match, year match, qualifiers]
  S --> T{best score ≥ 1.5?}
  T -->|yes| G[Group the best fact key: all live values, agreeing sources, history]
  G --> R[Related figures: up to three nearby keys]
  T -->|no| P[Full-text and vector search over passages]
  P --> U{strong passages and the question is not asking for a value?}
  U -->|yes| PA[Answer with passages]
  U -->|no| N["'I couldn't find this' + who probably knows"]
  G --> M{model available and allowed?}
  PA --> M
  M -->|yes| CO[compose: one or two sentences, checked]
  M -->|no| OUT[Answer]
  CO --> OUT
  N --> OUT
```

Scoring in short: +3 for each question category the attribute matches (−2 if none match), +2 if the fact is about the named event, +3 or −3 if the question names a year and the event's year matches or not, small bonuses for budget versus cost words, penalties for advance, pending and per-unit figures unless those words were asked for. Ties go to the most recent statement.

Every answer carries: the value exactly as written, the quote, the source title and date, who said it (or "X said" for an outsider), the status, the level, whether a person confirmed it and when, agreeing sources, earlier values, and "people who probably know" (members who wrote or said the most about the topic among sources the asker may see). If the answer is not known, the asker can route the question to one of them or to the committee; the reply is filed as a new source.

### Search

`search_passages` builds a prefix `tsquery` from the question's keywords (stop words in English, Hindi and Marathi removed) over `passages.tsv`, ranked with `ts_rank`. When a model key is set, the question is also embedded and the nearest passages by cosine distance (above 0.55 similarity) are merged in. Both queries carry the same access predicate.

### The model's part (`compose.py`)

If a key is set and `llm.may_send` allows the evidence's levels, the model gets the question and numbered evidence (only what the viewer may see) and returns `{answer, known, cited}` as JSON. The sentence is **discarded** if any number in it does not appear in the evidence, or if the model says it does not know. The structured values are always shown; the model's sentence is labelled as written by the model from the sources above.

## Composing a wiki page (`memory.entity_page`)

For an entity and a viewer:

1. Fetch every visible fact whose subject is the entity, that mentions it, or (for a person) that they own or said.
2. Optional: apply the time machine (below).
3. Group single-valued facts by key (`group_values`): one row per attribute, with every distinct live value, the sources that agree with each, and replaced values as history.
4. Sections: at a glance (when, turnout, totals), what they said (sponsors and vendors), money, dates and deadlines, decisions, tasks and promises, lessons, contacts, posts (people), members and events (teams), who and where, sources.
5. Source markers: each fact's passage gets one number; the sources list groups markers by source.
6. Sponsor and vendor pages add **dealings**: members on the To/Cc/From of their mail, what they asked for, and what is still owed either way. Person pages add **knows about**: the subjects they wrote or spoke about most.

The result is cached per viewer signature and memory version.

## Other read models

| Screen | Function | Notes |
|---|---|---|
| Home | `memory.home` | facts created since the previous visit (`people.prev_seen_at`), your open tasks (recent or due soon), review items, questions routed to you, dates in the next 45 days |
| Timeline | `memory.timeline` | a club year runs July to June; facts placed by date value, due date or statement date; filters by kind and team |
| Connections map | `memory.neighbours` | the entity in the centre; columns: people (incl. owners and speakers), events, organisations and places, money (current values), documents |
| Review queue | `memory.review_queue` | open items the viewer may see, ordered conflict, quarantine, unsure, money, deadline, merge, instruction; an item whose facts the viewer cannot see is skipped |
| Money | `/wiki/money` | every amount grouped by subject, with history |
| Tasks | `/tasks` | open, mine, owed to us (outsiders' promises and asks), done |

## Club features (`features.py`)

| Feature | What it computes |
|---|---|
| **Handover pack** `/handover/<post>` | the post's current and previous holders; their open tasks; promises and asks in the term; money still open (pending, budgets, limits); deadlines in the next 90 days; contacts of organisations they dealt with; how each event of the previous term went (summary and lessons) |
| **Exit interview** `/exit/<person>` | questions for gaps: each open task in their name; events they handled with no total cost, turnout or lessons; disputed figures they were involved in; vendors and sponsors they dealt with. Answers are filed with them as the source. Can be sent over Telegram. |
| **Did we try this before?** `/ideas` (also triggered by "did we ever…" in the ask box) | events whose names or passages match the idea, with summary, costs and lessons |
| **Event playbook** `/playbook/<event>` | past editions of the same series; every dated task, decision, ask and figure placed at "N weeks before" the edition's date; a checklist with target dates counted back from the next edition; lessons |
| **Promise tracker** `/tasks` | tasks and promises; owners confirm with one tap; confirmed tasks due today or tomorrow get one reminder a day on Telegram |
| **Who knows what** `/knows` | members who wrote or said the most about a topic, with their other subjects, and a button to ask them |
| **What changed** (home) and **weekly digest** `/digest` | per viewer; sent to linked Telegram accounts on Mondays |
| **Time machine** `/time-machine` | a page as it stood on a date, next to today |
| **New member start** `/start` | your team, who to ask, what is coming up, how last year went, how-to documents, names you will hear (aliases) |
| **Copy context** (page button, panel, MCP `open_page`) | a dated Markdown brief for any chatbot, filtered to the viewer, Core left out unless deliberately included |

### The time machine (`memory.as_of`)

Given facts and a date D: keep facts stated on or before D; a fact replaced by something that did not exist yet on D is live again; confirmations after D are removed; disputes are recomputed among the facts live on D. In the demo, the venue cost on 15 Dec 2025 is ₹45,000 (the first quotation), on 19 Dec it is ₹48,000 (the vendor's revision), and today it is disputed between the budget sheet's 52,000 and the bill's 48k.
