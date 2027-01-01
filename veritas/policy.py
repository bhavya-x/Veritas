"""Default access levels for incoming material. When unsure, the stricter level wins."""
from __future__ import annotations

import re

from .access import strictest
from .textutil import AMOUNT, EMAIL, PHONE

SPONSOR_TERMS = re.compile(r"(?i)\b(sponsor\w*|terms|conditions|contract|mou|agreement|deliverables?|exclusive|in return|invoice|paid|pending|payment|owed|due|confirm\w*)\b")
OVERALL = re.compile(r"(?i)\b(total|overall|grand total|ekun|whole event|sab milake)\b")
DISPUTE = re.compile(r"(?i)\b(complaint|complain\w*|misbehav\w*|disciplin\w*|harass\w*|fight|argument|warning letter|resign\w*|removed from|suspend\w*|jhagda|bhandan|bhandla|bhandan zala)\b")
MONEY_WORDS = re.compile(r"(?i)\b(budget|reimburs\w*|advance|payment|paid|invoice|quotation|bill|expense|kharcha|paise|paisa|refund|deposit)\b")


def classify(text: str, *, default_level: str, default_team: int | None, owner_id: int | None,
             outsider_org_kind: str | None = None, mentions_sponsor: bool = False, member_emails: set[str] = frozenset(),
             member_phones: set[str] = frozenset(), has_money_facts: bool = False) -> dict:
    """Level, team and money flag for one passage."""
    reasons = []
    level = default_level
    if owner_id:
        return {"level": "personal", "team_id": None, "owner_id": owner_id, "is_money": bool(AMOUNT.search(text)), "reasons": ["personal mailbox"]}
    figures = [n for n in re.findall(r"\d[\d,]{2,}", text) if not re.fullmatch(r"(19|20)\d{2}", n)]
    is_money = has_money_facts or bool(AMOUNT.search(text)) or (bool(MONEY_WORDS.search(text)) and bool(figures))
    sponsorish = outsider_org_kind == "sponsor" or mentions_sponsor or re.search(r"(?i)\bsponsor", text)
    if sponsorish and (is_money or re.search(r"(?i)\b(logo|talk|stall|branding|in return|we ask|require|deliverables?|contract|mou|agreement|exclusive|payment|pay|paid|pending)\b", text)):
        level = strictest(level, "core")
        reasons.append("sponsor terms")
    contacts = [p for p in PHONE.findall(text) if re.sub(r"\D", "", p)[-10:] not in member_phones]
    emails = [e for e in EMAIL.findall(text) if e.lower() not in member_emails]
    if contacts or emails:
        level = strictest(level, "core")
        reasons.append("personal contact details")
    if DISPUTE.search(text):
        level = strictest(level, "core")
        reasons.append("internal dispute")
    if is_money and OVERALL.search(text):
        level = strictest(level, "core")
        reasons.append("overall budget")
    if is_money:
        reasons.append("money")
    return {"level": level, "team_id": default_team, "owner_id": None, "is_money": is_money, "reasons": reasons}
