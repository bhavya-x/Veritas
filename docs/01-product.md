# 1. Product and concepts

## What it is for

Clubs lose their memory every year. The treasurer graduates, the WhatsApp group scrolls away, and next year's team cannot find what the venue cost, which sponsor still owes money, or what went wrong last time. Veritas collects that material without anyone uploading, arranges it into a readable wiki, and answers questions wherever members already are. Each person sees only what their post allows, every answer shows its source, and when a committee changes, access moves to the new post-holders.

## Vocabulary

| Term | Meaning |
|---|---|
| **Source** | One item as received: a mail, a chat export, a sheet, a document, a transcript, a calendar event, a note. Keeps who, when and where from. |
| **Passage** | A paragraph of a source (or one chat message, one sheet row, one line of a transcript). Has character offsets into the source, a level, and a money flag. |
| **Fact** | A small statement read from one passage: an amount, a date, a decision, a task, a promise, an ask, a contact, a responsibility, a turnout, a lesson. Keeps the exact quote. |
| **Entity** | A thing facts are about: an event, a person, a team, a sponsor, a vendor, a place. Has aliases (nicknames, acronyms, short names). |
| **Fact key** | `entity-slug|attribute`, for example `circuit-sprint-2026|venue cost`. Facts with the same key compete: one replaces another, or they are disputed. |
| **Status** | New, Confirmed (a person checked it), Disputed (sources disagree), Replaced (a clear later statement superseded it; kept as history). |
| **Level** | Who may see it: **Club** (everyone active), **Team** (that team and the core committee), **Core** (core committee), **Personal** (owner only). |
| **Post and term** | A role in the club ("Treasurer", "Events Lead") held by a person from one date to another. Access comes from posts in force today. |
| **Role** | Derived from the post title: core committee, team lead, member, junior or volunteer, alumni, faculty advisor. |
| **Outsider** | A sender who is not a member (a sponsor, a vendor). Their statements are recorded as "X said", not as club truth. |
| **Review item** | Something a person must look at: a disagreement, recent money, a deadline, a doubtful reading, a possible duplicate name, an unknown sender, an embedded instruction. |
| **Connection** | One intake channel (club mail, Drive, Telegram…). Can be paused, or removed with everything it brought in. |

## Who sees what, in one table

| | Club | Team | Core | Personal | Money |
|---|---|---|---|---|---|
| Core committee | ✓ | all teams | ✓ | own | all |
| Team lead | ✓ | own team | — | own | own team's only |
| Member | ✓ | own team | — | own | only items an admin opened |
| Junior or volunteer | ✓ | own team | — | own | never |
| Alumni, faculty advisor | ✓ | — | — | own | never |
| Technical admin (flag) | adds nothing | | | | |

Details and the exact SQL are in [chapter 5](05-access-control.md).

## A tour of the screens

All screenshots are of the demo club *Resonance* with dummy data. The banner and the dashed **Simulated** labels mark anything not connected to a real account.

### Sign in and first run

Members sign in with Google; only invited addresses get in. The demo club adds a labelled member picker so each post can be tried. A new club is set up in five steps: name, member list, sources, import, review the first findings.

| Sign in (demo club) | First run |
|---|---|
| ![Sign in](images/signin.png) | ![Setup](images/setup.png) |

### Home

One ask box, what needs you (review items, questions routed to you, your tasks), what is coming up, what changed since your last visit, and quick capture.

![Home](images/home.png)

### Answers

Every answer shows the value exactly as written, the quote, the source and date, the status and the level. When sources disagree, all values are shown and flagged. A figure the viewer may not see produces exactly the same reply as a figure that does not exist, with a button to ask the committee.

| Treasurer: disputed venue cost | Treasurer: last year's total | Junior: the same question |
|---|---|---|
| ![Answer core](images/answer-core.png) | ![Answer total](images/answer-total.png) | ![Answer junior](images/answer-junior.png) |

### Wiki

A sidebar of events, teams, sponsors and vendors, people and money. Pages have a contents list, an at-a-glance box, and small source markers. The same page is composed differently for each viewer: the junior's version has no money section at all.

| Treasurer's view | Junior's view |
|---|---|
| ![Wiki core](images/wiki-event-core.png) | ![Wiki junior](images/wiki-event-junior.png) |

Clicking a marker opens the original in a drawer with the passage highlighted. Passwords, OTPs and bank numbers were masked at intake.

| Source drawer | Source page with masked details |
|---|---|
| ![Drawer](images/source-drawer.png) | ![Source](images/source-page.png) |

Sponsor and vendor pages add who dealt with them, what they asked for, and what is still owed. Person pages add what that person knows about.

| Sponsor memory | Person page |
|---|---|
| ![Sponsor](images/wiki-sponsor.png) | ![Person](images/wiki-person.png) |

All amounts, exactly as written, with history:

![Money](images/money.png)

### Timeline and connections map

The club year at a glance, filterable by kind and team. The connections map keeps one thing in the centre and its neighbours in columns; clicking moves the centre.

| Timeline | Connections |
|---|---|
| ![Timeline](images/timeline.png) | ![Map](images/map.png) |

### Review, tasks and meetings

Review holds only what needs a person, with one keystroke each. Tasks and promises are spotted in chats, mail and meetings; owners confirm with one tap and get gentle reminders. Meetings become minutes with decisions and tasks; speakers can be named after transcription.

| Review | Tasks |
|---|---|
| ![Review](images/review.png) | ![Tasks](images/tasks.png) |

| Meetings | Minutes of a mixed-language call |
|---|---|
| ![Meetings](images/meetings.png) | ![Minutes](images/minutes.png) |

### Sources, import, people

Each connection has a card with status, last sync, item count, pause, and remove-and-forget. A bulk import shows progress and a summary of what it found. People shows posts and terms, and "view as" lets the committee check exactly what any member sees (it only ever narrows).

| Sources | Import summary |
|---|---|
| ![Sources](images/sources.png) | ![Import](images/import-summary.png) |

| People and access | Viewing as a junior |
|---|---|
| ![People](images/people.png) | ![View as](images/view-as.png) |

### Club features

| Handover pack | Exit interview |
|---|---|
| ![Handover](images/handover.png) | ![Exit interview](images/exit-interview.png) |

| Event playbook | Did we try this before? |
|---|---|
| ![Playbook](images/playbook.png) | ![Ideas](images/ideas.png) |

| Time machine: 15 Dec 2025 against today | Weekly digest |
|---|---|
| ![Time machine](images/time-machine.png) | ![Digest](images/digest.png) |

| Who knows what | New member start |
|---|---|
| ![Knows](images/knows.png) | ![Start](images/start.png) |

### Elsewhere: browser, Gmail, Telegram, your own AI

| Chrome side panel | `??` recall in Gmail | Check before sending |
|---|---|---|
| ![Panel](images/extension-panel.png) | ![Recall](images/gmail-recall.png) | ![Check](images/gmail-check.png) |

The Gmail screenshots are of the extension's own script running in Chromium on a stand-in compose window.

| Telegram simulator: group answer and private follow-up | Connecting your own AI |
|---|---|
| ![Telegram](images/connect-telegram.png) | ![AI](images/connect-ai.png) |

### Settings, connecting Google, and "nothing here"

| Model key, tier, cap and usage | Apps Script setup | Forbidden looks like missing |
|---|---|---|
| ![Settings](images/settings.png) | ![Google](images/connect-google.png) | ![Nothing](images/not-found.png) |

### Dark theme and phone

| Home, dark | Vendor page, dark |
|---|---|
| ![Home dark](images/home-dark.png) | ![Wiki dark](images/wiki-dark.png) |

| Phone: home | Phone: answer | Phone: wiki |
|---|---|---|
| ![Phone home](images/phone-home.png) | ![Phone answer](images/phone-answer.png) | ![Phone wiki](images/phone-wiki.png) |

## Design language

- Reads like an edited handbook: Source Serif 4 for reading and headings, IBM Plex Sans for controls, both bundled (no font or CDN requests).
- One accent colour (deep green `#1d5646`, `#86c7ac` in dark). Colour carries meaning only for level (Club slate, Team ochre, Core red, Personal blue) and status (New, Confirmed green, Disputed orange, Replaced grey), and always has a word beside it.
- Every state has strong contrast; selected items darken or gain an accent bar rather than lightening.
- No gradients, glass, sparkle or robot icons, emoji as icons, chat-bubble walls, decorative dashboards or tangled graphs.
- Styles: `veritas/static/veritas.css` (one file, CSS variables for light and dark).
