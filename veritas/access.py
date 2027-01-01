"""Who may see what.

Every read of sources, passages, facts, entities and reviews is filtered here in SQL,
before anything reaches a template, an API response, a cache or a model prompt.

Levels: club (everyone active), team (that team + core), core, personal (owner only).
Money is a separate gate: never juniors; core always; a team lead for their own team;
members only when an admin has opened that single item.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import date

from . import db

LEVEL_RANK = {"club": 0, "team": 1, "core": 2, "personal": 3}
LEVEL_LABEL = {"club": "Club", "team": "Team", "core": "Core", "personal": "Personal"}


def strictest(*levels: str) -> str:
    levels = [l for l in levels if l]
    return max(levels, key=LEVEL_RANK.__getitem__) if levels else "club"


def _ints(values) -> str:
    return ",".join(str(int(v)) for v in sorted(values)) or "0"


@dataclass(frozen=True)
class Viewer:
    person_id: int
    name: str
    core: bool = False
    teams: frozenset = frozenset()        # any post on that team
    lead_teams: frozenset = frozenset()
    member: bool = False                  # holds a core, lead or member post
    junior: bool = False                  # only junior/volunteer posts
    active: bool = False                  # holds any current post
    is_admin: bool = False
    posts: tuple = ()
    email: str | None = None
    # For "view as" and group chats: every extra viewer narrows what is visible.
    also: tuple = field(default=())

    @property
    def role_label(self) -> str:
        if self.core:
            return "Core committee"
        if self.lead_teams:
            return "Team lead"
        if self.member:
            return "Member"
        if self.junior:
            return "Junior"
        if self.active:
            return "Alumni / advisor"
        return "No current post"

    def can_review(self) -> bool:
        return all(v.core or v.lead_teams for v in self.chain())

    def chain(self):
        return (self,) + tuple(self.also)

    def narrowed(self, other: "Viewer") -> "Viewer":
        """Self, restricted to what `other` may also see."""
        return Viewer(**{**self.__dict__, "also": tuple(self.also) + (other,) + tuple(other.also)})

    def signature(self) -> str:
        parts = [f"{v.person_id}:{v.core}:{sorted(v.teams)}:{sorted(v.lead_teams)}:{v.member}:{v.junior}:{v.active}"
                 for v in self.chain()]
        return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]


def viewer_for(person_id: int, on: date | None = None) -> Viewer | None:
    person = db.one("select * from people where id = %s", (person_id,))
    if not person:
        return None
    on = on or date.today()
    rows = db.all(
        """select p.title, p.role::text as role, p.team_id, t.name as team
             from terms tm join posts p on p.id = tm.post_id left join teams t on t.id = p.team_id
            where tm.person_id = %s and tm.starts_on <= %s and (tm.ends_on is null or tm.ends_on >= %s)
            order by p.role, p.title""",
        (person_id, on, on),
    )
    roles = {r["role"] for r in rows}
    teams = frozenset(r["team_id"] for r in rows if r["team_id"])
    lead = frozenset(r["team_id"] for r in rows if r["role"] == "lead" and r["team_id"])
    member = bool(roles & {"core", "lead", "member"})
    return Viewer(
        person_id=person_id,
        name=person["name"],
        email=person["email"],
        core="core" in roles,
        teams=teams,
        lead_teams=lead,
        member=member,
        junior=("junior" in roles) and not member,
        active=bool(rows) and bool(person["invited"]),
        is_admin=person["is_admin"],
        posts=tuple((r["title"], r["team"]) for r in rows),
    )


def _one_clause(v: Viewer, a: str) -> str:
    if not v.active:
        return "false"
    pid = int(v.person_id)
    own = f"({a}.level = 'personal' and {a}.owner_id = {pid})"
    if v.core:
        level = f"({a}.level in ('club', 'team', 'core') or {own})"
    else:
        level_parts = [f"{a}.level = 'club'", own]
        if v.teams:
            level_parts.append(f"({a}.level = 'team' and {a}.team_id in ({_ints(v.teams)}))")
        level = "(" + " or ".join(level_parts) + ")"
    if v.core:
        money = "true"
    elif v.junior or not (v.member or v.lead_teams):
        money = f"(not {a}.is_money)"      # juniors, alumni, advisors: never money
    else:
        m = [f"not {a}.is_money"]
        if v.lead_teams:
            m.append(f"{a}.team_id in ({_ints(v.lead_teams)})")
        if v.member:
            m.append(f"{a}.money_open")
        money = "(" + " or ".join(m) + ")"
    return f"({level} and ({money} or {own}))"


def clause(v: Viewer, a: str) -> str:
    """SQL boolean for rows in alias `a` having level, team_id, owner_id, is_money, money_open."""
    return "(" + " and ".join(_one_clause(x, a) for x in v.chain()) + ")"


def passage_clause(v: Viewer, a: str = "pa", s: str = "s") -> str:
    return f"({clause(v, a)} and {a}.is_current and {s}.status = 'active' and {s}.duplicate_of is null)"


def fact_clause(v: Viewer, a: str = "f") -> str:
    return f"({clause(v, a)} and exists (select 1 from sources sx where sx.id = {a}.source_id and sx.status = 'active'))"


def visible_fact_ids(v: Viewer) -> str:
    return f"select f.id from facts f where {fact_clause(v, 'f')}"


def entity_visible(v: Viewer, entity_id: int) -> bool:
    """An entity exists for a viewer only through something they may see."""
    row = db.one(
        f"""select 1 from entities e where e.id = %s and e.merged_into is null and (
               exists (select 1 from facts f left join fact_entities fe on fe.fact_id = f.id
                        where (f.subject_id = e.id or fe.entity_id = e.id) and {fact_clause(v)})
            or (e.kind in ('person', 'team') and (e.person_id is not null or e.team_id is not null) and {str(all(x.active for x in v.chain())).lower()}))""",
        (entity_id,),
    )
    return row is not None


def log_core(v: Viewer, via: str, kind: str, rows: list[dict], conn=None) -> None:
    """Record every view of Core material."""
    ids = [r["id"] for r in rows if r.get("level") == "core"]
    if not ids:
        return
    sql = "insert into access_log (person_id, via, object_kind, object_id) values (%s, %s, %s, %s)"
    if conn is not None:
        for i in ids:
            conn.execute(sql, (v.person_id, via, kind, i))
    else:
        with db.tx() as c:
            for i in ids:
                c.execute(sql, (v.person_id, via, kind, i))
