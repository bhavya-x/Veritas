# 5. Access control

Access control is the one part of Veritas where small bugs are not acceptable, so it is deliberately simple: **one SQL predicate per viewer, applied inside every query that returns content.** Nothing is filtered after the fact, and nothing relies on a model keeping a secret.

## From a person to a `Viewer`

`access.viewer_for(person_id, on=today)` reads the terms in force on that date and returns a frozen `Viewer`:

| Field | Set when |
|---|---|
| `core` | any current post has role `core` |
| `teams` | team ids of all current posts |
| `lead_teams` | team ids of current `lead` posts |
| `member` | any current post is `core`, `lead` or `member` |
| `junior` | has a `junior` post and no member-level post |
| `active` | has any current post and is invited |
| `is_admin` | the technical admin flag on the person; **grants no content** |
| `also` | other viewers this one has been narrowed by (view-as, group chats) |

Roles come from post titles (`club.role_for`): president, vice-president, secretary, treasurer, convenor → core; "… lead / head / captain / coordinator" → lead; volunteer, junior, trainee, first-year → junior; alumni, former → alumni; faculty, advisor, mentor, professor → advisor; anything else → member. "Events Lead" also puts the post on the Events team.

A person with no current post (someone whose term ended and who was not made alumni) is not `active` and sees nothing.

## The predicate

`access.clause(viewer, alias)` returns a boolean SQL expression over the row's `level`, `team_id`, `owner_id`, `is_money` and `money_open`. It has two halves: a **level** half and a **money** half, and both must hold.

```
level half
  core:     level in (club, team, core)  or  own personal
  others:   level = club  or  own personal  or  (level = team and team_id in my teams)

money half
  core:                       true
  junior, alumni, advisor:    not is_money
  lead and/or member:         not is_money
                              or team_id in my lead teams     (leads only)
                              or money_open                   (members only: admin opened this item)
  (own personal items always pass)
```

These are real predicates printed from the demo club (team 1 is Events, team 2 is Tech):

```sql
-- Aditi Kulkarni, Treasurer (core)
((f.level in ('club','team','core') or (f.level='personal' and f.owner_id=2))
  and (true or (f.level='personal' and f.owner_id=2)))

-- Tanvi Joshi, Events Lead
((f.level='club' or (f.level='personal' and f.owner_id=4) or (f.level='team' and f.team_id in (1)))
  and ((not f.is_money or f.team_id in (1) or f.money_open) or (f.level='personal' and f.owner_id=4)))

-- Omkar Jadhav, Tech Member and technical admin
((f.level='club' or (f.level='personal' and f.owner_id=8) or (f.level='team' and f.team_id in (2)))
  and ((not f.is_money or f.money_open) or (f.level='personal' and f.owner_id=8)))

-- Sneha Pawar, Events Volunteer (junior)
((f.level='club' or (f.level='personal' and f.owner_id=9) or (f.level='team' and f.team_id in (1)))
  and ((not f.is_money) or (f.level='personal' and f.owner_id=9)))
```

Ids in the predicate are cast to `int` before they are written into SQL; no user text is ever interpolated.

On top of the predicate:

- `passage_clause` also requires the passage to be current, its source `active` (not quarantined) and not a copy.
- `fact_clause` also requires the fact's source to be `active`.
- `entity_visible` says an entity exists for a viewer only if a visible fact mentions it (people and teams exist for any active member). A sponsor whose every fact is Core does not exist for a junior: its page, map and name all return "nothing here".

## Narrowing: view-as and group chats

`viewer.narrowed(other)` returns a viewer whose predicate is the **AND** of both. It can only see less than either person.

- **View as** (People page, committee and admin only) narrows the real viewer by the chosen member. A core member viewing as a junior sees the junior's view. An admin viewing as the treasurer still sees only what the admin may see.
- **Group chats** narrow the asker by every member of the group. If anyone in the group is unknown, nothing restricted is said there: the bot replies in the group that it has answered privately. Anything the asker may see beyond the group's shared view is sent to them privately as "More that only you may see".

```mermaid
flowchart LR
  Q["/ask venue cost? (in a group)"] --> F[answer as the asker]
  Q --> G{every group member known?}
  G -- no --> P1[group: 'sent privately'] --> P2[private: full answer]
  G -- yes --> N[answer as asker AND every member]
  N --> GR[group: shared answer]
  F --> D{differs from shared?}
  N --> D
  D -- yes --> PR[private: 'More that only you may see']
```

## Derived content takes the strictest level

Nothing derived is stored in a way that could be shown to the wrong viewer:

| Derived thing | How the rule holds |
|---|---|
| Wiki pages, money index, timeline, map, minutes, handover pack, playbook, digest, start guide | composed at request time from the viewer's filtered facts and passages |
| Caches | keyed by the viewer's access signature and the memory version |
| Answers | built from filtered facts and passages; the model, if used, sees only those |
| Context brief ("copy context") | built from the viewer's page; Core lines dropped unless a core member deliberately includes them (with a warning); reports how many lines were left out |
| Notifications and digests | built per recipient |
| MCP tool results | run as the signed-in person |
| Source level | raised to the strictest passage level |
| A mail message | its strictest passage sets the level of all its passages |
| Export | built from the exporting person's view; core committee only |

## Forbidden looks exactly like missing

Every route that returns a single thing returns the same `nothing.html` page with status 404 whether the thing does not exist or the viewer may not see it. The page text does not include the requested path. Answers behave the same way: a hidden figure and an unknown figure both produce "I couldn't find this in the club's memory" with a button to ask the committee. `tests/test_access.py::test_forbidden_looks_exactly_like_missing` compares the bytes.

## Core access is logged

`access.log_core()` writes one `access_log` row for every Core row returned by the read helpers, with the person and the channel (`web`, `panel`, `telegram`, `mail`, `mcp`, `review`, `export`…). The last entries are listed on the People page for the core committee.

## Who may change what

| Action | Allowed for |
|---|---|
| Review queue | core and team leads (quarantine and instruction items: core only) |
| Change a fact's level, open a money figure to members | core (the real person, not a narrowed view) |
| Import | core, team leads, technical admin |
| Connections, member list, handover, settings, model key | core or technical admin |
| Export | core |
| Exit interview page | core, or the person themselves |
| Forget a source | core or technical admin |

The technical admin can manage settings and connections but does not see restricted content because of the flag; content access comes only from their own posts.

## Model boundary

On Gemini's free tier, Google may use submitted data and people may review it. `llm.may_send(levels)` therefore refuses any call whose inputs include Core or Personal material when the tier is `free`. Such material stays stored and searchable, and is never embedded. This check is in code, in front of every model call (answers, minutes, photos, transcription, embeddings), not in a prompt.

## Tests

`tests/test_access.py` (12 tests) plus access assertions in every other test file: a junior gets no figure through any HTTP screen, source, API, panel, recall, Telegram, mail reply, MCP tool or copy context; a lead sees only their own team's money; a member and the admin see none; an override opens one figure to members and never to juniors; Core views are logged; view-as only narrows; personal items are owner-only; a handover moves access; removing a source removes its facts from pages, answers and caches.
