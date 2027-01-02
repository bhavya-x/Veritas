"""Reads facts out of one passage without a model.

Works on English mixed with Hindi and Marathi as clubs actually write it. Every figure and
date is the exact text from the passage; nothing is computed or guessed.
"""
from __future__ import annotations

import re
from datetime import date

from .entities import EVENT_RX, HONORIFIC_RX, ORG_RX, PLACE_RX, Index, clean_org
from .textutil import AMOUNT, PHONE, amount_value, find_dates, keywords, sentences

CATEGORIES = [
    ("sponsorship", r"sponsor\w*"),
    ("venue", r"venue|hall|auditorium|stage|decor\w*|chairs|truss|tent|pandal"),
    ("food", r"food|catering|caterer\w*|lunch|dinner|snacks?|tea|plates?|khana|refreshments?"),
    ("printing", r"print\w*|posters?|banners?|flex|standees?|certificates?"),
    ("prize", r"prizes?|winners?|rewards?|trophies|trophy"),
    ("sound", r"sound|dj|mics?|speakers?|lights?|lighting"),
    ("entry fee", r"entry fee|registration fee|fees?|per team"),
    ("kit", r"kits?|arduino|sensors?"),
    ("travel", r"travel|transport|bus|cab|auto"),
    ("merchandise", r"t-?shirts?|merch\w*|hoodies?"),
]
CAT_RX = [(c, re.compile(rf"(?i)\b(?:{p})\b")) for c, p in CATEGORIES]
UPDATE = re.compile(r"(?i)\b(revised|revision|updated?|instead of|changed? to|correction|corrected|now (?:it is|it's)|final|finally|new (?:amount|figure|quote)|badal\w*|sudharit|सुधारित|naya)\b")
ADVANCE = re.compile(r"(?i)\badvance\b")
PENDING = re.compile(r"(?i)\b(pending|still owed|owed|baaki|baki|remaining|due|outstanding|yet to (?:pay|receive))\b")
RECEIVED = re.compile(r"(?i)\b(has paid|have paid|paid so far|received|credited|aa gaye|mil gaye|transferred)\b")
BUDGETWORD = re.compile(r"(?i)\b(budget|approx|approximately|estimate\w*|planning|plan|rakhte|around)\b")
TOTAL = re.compile(r"(?i)\b(total|overall|grand total|sab milake|ekun)\b")
PER = re.compile(r"(?i)^\s*(?:/|per|prati)\s*([a-z]+)")

DECISION = re.compile(r"(?i)\b(decided|decision|we(?:'ll| will)? go with|going with|finali[sz]ed|approved|agreed|locked|(?:dates?|venue|it) (?:is )?final|final kiya|final kar|tay (?:hua|kiya)|fix kiya|ठरलं|ठरले|nakki|pakka)\b")
LESSON = re.compile(r"(?i)\b(lessons?|learn(?:ed|t)|next time|should have|mistake|went wrong|problem was|issue was|agli baar|pudhchya veli|पुढच्या वेळी|avoid)\b")
DEADLINE = re.compile(r"(?i)(?<!\w)(by|before|till|until|tak|paryant|पर्यंत|deadline|last date|due on|latest by)(?!\w)")
EVENT_DATE = re.compile(r"(?i)\b(dates?|on|scheduled|held|happening|hoga|hogi|aahe|is on|will be)\b")
TURNOUT = re.compile(r"(?i)\b(\d[\d,]*)\s+(participants|teams|attendees|students|registrations|people|members)\b(?!\s+(?:per|each|in each|max))")
TURNOUT_VERB = re.compile(r"(?i)\b(attended|came|registered|aayi|aaye|aale|joined|turnout|took part|participated|showed up)\b")
MEETING = re.compile(r"(?i)\b(meeting|call|planning|sync|review|baithak|interview|deadline|orientation)\b")
RESP = re.compile(r"(?i)\b(in charge of|incharge of|incharge|responsible for|will lead|is leading|leads|handling|handles|will handle|will coordinate|coordinator for)\b")

I_WILL = re.compile(r"(?i)\b(i will|i'll|i can|i shall|i am going to|we will|we'll|we shall)\b")
FIRST_PERSON = re.compile(r"(?i)(?<!\w)(main|mai|mi|मी|hum|हम)(?!\w)")
HINGLISH_FUT = re.compile(r"(?i)(?<!\w)(dunga|dungi|karunga|karungi|bana dunga|bhej dunga|dekh lunga|dekh lungi|le aaunga|pathavto|pathavte|karto|karte|करतो|करते|पाठवतो|पाठवते|kar lenge|karenge|denge|bhejenge)(?!\w)")
THIRD_FUT = re.compile(r"(?i)\b(dekh lega|dekh legi|karega|karegi|sambhalega|sambhalegi|kar lega|kar legi|bhejega|bhejegi|banayega|banayegi|बघेल|करेल|will|to)\b")
ASK = re.compile(r"(?i)\b(we|they)\s+(?:would )?(?:ask|request|require|expect|need)\s+(?:for\s+)?|is required|are required|is mandatory")


def _category(clause: str, sentence: str, context: str, at: int | None = None) -> str | None:
    """The spending category nearest to the figure."""
    clause = re.sub(r"\([^)]*\)", lambda m: " " * len(m.group(0)), clause)
    sentence = re.sub(r"\([^)]*\)", lambda m: " " * len(m.group(0)), sentence)
    for text in (clause, sentence):
        best = None
        pos = at if at is not None and text is sentence else (len(text) if at is not None else 0)
        for cat, rx in CAT_RX:
            for m in rx.finditer(text):
                d = abs(m.start() - pos) if at is not None else m.start()
                if best is None or d < best[1]:
                    best = (cat, d)
        if best:
            return best[0]
    for cat, rx in CAT_RX:
        if rx.search(context):
            return cat
    return None


def _clause(text: str, a: int, b: int) -> str:
    plain = re.sub(r"\([^)]*\)", lambda m: " " * len(m.group(0)), text)
    left = max(plain.rfind(ch, 0, a) for ch in ";,\n") + 1
    rights = [i for i in (plain.find(ch, b) for ch in ";,\n") if i != -1]
    return plain[left:min(rights) if rights else len(plain)]


OLD_VALUE = re.compile(r"(?i)(instead of|earlier|previously|pehle|was originally|from)\s*$")
INCOME_BEFORE = re.compile(r"(?i)\b(income|revenue|collected|collection)\b[^₹\d]{0,12}$")
TOTAL_BEFORE = re.compile(r"(?i)\b(total|overall|grand total)\b[^₹\d]{0,20}$")
MONEY_CTX = re.compile(r"(?i)\b(quot\w*|bill|cost|budget|advance|paid|price|fees?|amount|kharcha|paise|rupees|spent|spend|pending|sponsor\w*)\b")
BARE = re.compile(r"(?<![\d₹.,])\b\d{1,3}(?:,\d{2,3})+\b(?![\d%,])")


def _amounts(s: str):
    found = [(m.start(), m.end(), m.group(0)) for m in AMOUNT.finditer(s)]
    if MONEY_CTX.search(s):
        for m in BARE.finditer(s):
            if not any(a <= m.start() < b for a, b, _ in found):
                found.append((m.start(), m.end(), m.group(0)))
    return sorted(found)


def _people(ms):
    return [m for m in ms if m["kind"] == "person" and m["person_id"]]


LIMIT_BEFORE = re.compile(r"(?i)\b(under|below|less than|within|max(?:imum)?|up ?to|not more than)\s*$")
DEADLINE_AFTER = re.compile(r"(?i)^\s*(tak|paryant|पर्यंत|tak\b|se pehle|before)")
HISTORIC = re.compile(r"(?i)\b(timeline|usually|worked|typically|every year|in the past)\b")


def extract(text: str, *, index: Index, ref: date, speaker: dict | None, outsider: dict | None,
            context_event: int | None, title: str = "", prev: str = "") -> list[dict]:
    """speaker: {'person_id', 'name'} of whoever wrote/said this passage.
    outsider: {'entity_id', 'name', 'kind'} when the author speaks for a sponsor or vendor."""
    drafts: list[dict] = []
    discover(text, index, ref)
    mentions = index.mentions(text, ref)
    events_in_passage = [m for m in mentions if m["kind"] == "event"]
    passage_event = events_in_passage[0]["id"] if events_in_passage else context_event
    dates = find_dates(text, ref)

    for a, b in sentences(text):
        s = text[a:b]
        sm = [m for m in mentions if a <= m["start"] < b]
        ev = next((m["id"] for m in sm if m["kind"] == "event"), passage_event)
        parties = [m["id"] for m in sm if m["kind"] in ("vendor", "sponsor", "place")]
        sponsor_here = next((m for m in sm if m["kind"] == "sponsor"), None)
        party_ids = list(dict.fromkeys(parties + ([outsider["entity_id"]] if outsider else [])))
        base = {"subject_id": ev or (party_ids[0] if party_ids else None),
                "mentions": [(m["id"], "mentioned") for m in sm] + ([(outsider["entity_id"], "party")] if outsider else []),
                "attributed_to": outsider["name"] if outsider else None,
                "said_by": speaker["person_id"] if speaker else None}
        sdates = [d for d in dates if a <= d["start"] < b]
        is_update = bool(UPDATE.search(s))

        # Amounts
        for ms, me, mtext in _amounts(s):
            ma, mb = a + ms, a + me
            before = text[max(a, ma - 30):ma]
            if OLD_VALUE.search(before):
                continue            # "₹48,000 instead of ₹45,000": the old figure is history, not a new claim
            clause = _clause(s, ms, me)
            cat = _category(clause, s, title + " " + prev, at=ms)
            if INCOME_BEFORE.search(before):
                cat = "income"
            elif TOTAL_BEFORE.search(before):
                cat = "total"
            if cat is None and (sponsor_here or (outsider and outsider["kind"] == "sponsor")):
                cat = "sponsorship"
            per = PER.match(text[mb:mb + 20])
            if cat == "entry fee" or per and per.group(1).lower() == "team":
                cat = "entry fee"
            if cat is None:
                cat = "total" if TOTAL.search(clause) or BUDGETWORD.search(clause) else "amount"
            if LIMIT_BEFORE.search(before):
                attr = f"{cat} limit"
            elif ADVANCE.search(clause):
                attr = f"{cat} advance paid"
            elif PENDING.search(clause):
                attr = f"{cat} pending"
            elif RECEIVED.search(clause) and cat == "sponsorship":
                attr = "sponsorship received"
            elif per and cat != "entry fee":
                attr = f"{cat} per {per.group(1).lower()}"
            elif cat == "income":
                attr = "total income"
            elif cat == "total":
                attr = "total budget" if BUDGETWORD.search(clause) and not re.search(r"(?i)spen|kharcha|bill|actual", s) else "total cost"
            elif cat in ("sponsorship", "entry fee", "amount"):
                attr = "sponsorship amount" if cat == "sponsorship" else cat
            elif BUDGETWORD.search(clause) and not re.search(r"(?i)quot|bill|paid|cost", clause):
                attr = f"{cat} budget"
            else:
                attr = f"{cat} cost"
            value_num, cur = amount_value(mtext)
            subj = base["subject_id"]
            if cat == "sponsorship" and sponsor_here and not ev:
                subj = sponsor_here["id"]
            drafts.append({**base, "kind": "amount", "attribute": attr, "subject_id": subj,
                           "quote_start": a, "quote_end": b, "value": mtext.strip(), "value_num": value_num,
                           "currency": cur, "is_update": is_update, "is_money": True,
                           "mentions": base["mentions"] + [(p, "party") for p in party_ids],
                           "confidence": 0.85 if cat != "amount" else 0.55})

        # Turnout
        for m in TURNOUT.finditer(s):
            if AMOUNT.search(s[max(0, m.start() - 3):m.end()]) or re.search(r"(?i)[×x]\s*$|\(\s*$", s[:m.start()]):
                continue
            noun = m.group(2).lower()
            if noun not in ("participants", "attendees") and not TURNOUT_VERB.search(s):
                continue
            drafts.append({**base, "kind": "turnout", "attribute": f"turnout ({noun})", "quote_start": a, "quote_end": b,
                           "value": m.group(1), "value_num": amount_value(m.group(1))[0], "confidence": 0.8, "is_update": is_update})

        # Tasks and promises
        task = _task(s, sm, speaker, outsider)
        due = None
        if sdates and (DEADLINE.search(s) or any(d.get("relative") for d in sdates)):
            due = sdates[-1]["date"]
        if task:
            drafts.append({**base, **task, "quote_start": a, "quote_end": b, "due_date": due, "is_update": False,
                           "subject_id": base["subject_id"]})

        # Sponsor / vendor asks
        if outsider and ASK.search(s) and not task:
            drafts.append({**base, "kind": "ask", "attribute": f"asked by {outsider['name']}", "quote_start": a, "quote_end": b,
                           "confidence": 0.75, "is_update": False})

        # Decisions
        if DECISION.search(s) and not re.search(r"\?\s*$", s) and not HISTORIC.search(s):
            drafts.append({**base, "kind": "decision", "attribute": "decision", "quote_start": a, "quote_end": b,
                           "confidence": 0.75, "is_update": False})

        # Event dates and deadlines without a task
        for d in sdates:
            if HISTORIC.search(s):
                break
            deadline_near = DEADLINE.search(s[max(0, d["start"] - a - 12):d["start"] - a]) or DEADLINE_AFTER.search(s[d["end"] - a:])
            if ev and EVENT_DATE.search(s) and not deadline_near and not task:
                mt = MEETING.search(s)
                attr = f"{'planning meeting' if mt and mt.group(1).lower() == 'planning' else mt.group(1).lower()} date" if mt else "event date"
                drafts.append({**base, "kind": "date", "attribute": attr, "subject_id": ev, "quote_start": a, "quote_end": b,
                               "value": d["text"], "date_value": d["date"], "until": d.get("until"), "confidence": 0.8,
                               "is_update": is_update})
                break
            if not task and (deadline_near or DEADLINE.search(s)):
                what = " ".join(keywords(s)[:5])
                drafts.append({**base, "kind": "date", "attribute": f"deadline: {what}", "quote_start": a, "quote_end": b,
                               "value": d["text"], "date_value": d["date"], "confidence": 0.65, "is_update": is_update})
                break

        # Responsibility
        if RESP.search(s) or re.search(r"(?i)\bka kaam (\w+) (dekh|sambhal)", s):
            ppl = _people(sm)
            if ppl:
                drafts.append({**base, "kind": "responsibility", "attribute": "responsible for",
                               "owner_person_id": ppl[0]["person_id"], "quote_start": a, "quote_end": b,
                               "confidence": 0.7, "is_update": False})

        # Lessons
        if LESSON.search(s):
            drafts.append({**base, "kind": "lesson", "attribute": "lesson", "quote_start": a, "quote_end": b,
                           "confidence": 0.7, "is_update": False})

        # Contacts (always Core)
        for m in PHONE.finditer(s):
            who = outsider["entity_id"] if outsider else (party_ids[0] if party_ids else base["subject_id"])
            drafts.append({**base, "kind": "contact", "attribute": "phone", "subject_id": who, "quote_start": a,
                           "quote_end": b, "value": m.group(0), "force_level": "core", "confidence": 0.9, "is_update": False})
    return drafts


PARTY_HEADER = re.compile(r"(?i)vendor|supplier|party|paid to|sponsor|company|from")
LABEL_HEADER = re.compile(r"(?i)item|description|head|particular|expense|category|what")


def extract_row(text: str, cells: list[tuple[str, str]], money_columns: list[str], *, index: Index, ref: date,
                speaker: dict | None, context_event: int | None, title: str) -> list[dict]:
    """A budget sheet row, read as a table: each money cell is quoted exactly as it appears."""
    drafts = []
    parties = []
    for h, v in cells:
        if PARTY_HEADER.search(h) and v and v not in ("-", "—") and not re.search(r"\d{3,}", v):
            kind = "sponsor" if re.search(r"(?i)sponsor", h + " " + text) else "vendor"
            eid, _ = index.ensure(kind, v)
            parties.append(eid)
    discover(text, index, ref)
    mentions = index.mentions(text, ref)
    ev = next((m["id"] for m in mentions if m["kind"] == "event"), context_event)
    label = next((v for h, v in cells if LABEL_HEADER.search(h) and not re.fullmatch(r"[\d,.\s₹]+", v)), cells[0][1] if cells else "")
    cat = _category(label, label, "")
    if cat is None and re.search(r"(?i)sponsor", text):
        cat = "sponsorship"
    is_total = bool(TOTAL.search(label))
    for h, v in cells:
        if h not in money_columns or not re.search(r"\d", v):
            continue
        if is_total:
            attr = "total budget" if re.search(r"(?i)estimate|budget|plan", h) else "total cost"
        elif cat is None:
            attr = f"{label.lower()[:40]} amount"
        elif re.search(r"(?i)income|received", h + " " + title):
            attr = "sponsorship amount" if cat == "sponsorship" else f"{cat} income"
        elif cat == "sponsorship":
            attr = "sponsorship amount"
        elif re.search(r"(?i)estimate|budget|plan", h):
            attr = f"{cat} budget"
        else:
            attr = f"{cat} cost"
        value_num, cur = amount_value(v)
        drafts.append({"kind": "amount", "attribute": attr, "subject_id": ev, "quote_start": 0, "quote_end": len(text),
                       "value": v, "value_num": value_num, "currency": cur, "is_update": False, "is_money": True,
                       "mentions": [(m["id"], "mentioned") for m in mentions] + [(p, "party") for p in parties],
                       "said_by": speaker["person_id"] if speaker else None, "attributed_to": None,
                       "confidence": 0.85 if cat or is_total else 0.55})
    return drafts


def _task(s: str, sm: list[dict], speaker: dict | None, outsider: dict | None) -> dict | None:
    ppl = _people(sm)
    if outsider and re.search(r"(?i)\bwe (?:will|shall|'ll)\b", s):
        return {"kind": "promise", "attribute": f"promised by {outsider['name']}", "owner_person_id": None, "confidence": 0.75}
    if re.search(r"(?i)^\s*(action|todo|task)\s*[:\-]", s) and ppl:
        return {"kind": "task", "attribute": "task", "owner_person_id": ppl[0]["person_id"], "confidence": 0.85}
    first_person = I_WILL.search(s) or (FIRST_PERSON.search(s) and HINGLISH_FUT.search(s)) or \
        (HINGLISH_FUT.search(s) and re.search(r"(?i)(?<!\w)(karenge|kar lenge|denge)(?!\w)", s))
    if first_person and speaker and speaker.get("person_id"):
        if re.search(r"(?i)\bwe (?:will|'ll|shall)\b", s) and not re.search(r"(?i)\b(i|main|mi)\b", s):
            return {"kind": "promise", "attribute": "club promise", "owner_person_id": speaker["person_id"], "confidence": 0.6}
        return {"kind": "task", "attribute": "task", "owner_person_id": speaker["person_id"], "confidence": 0.75}
    for p in ppl:
        rel = s.lower().find(p["text"].lower())
        tail = s[rel + len(p["text"]):rel + len(p["text"]) + 60] if rel >= 0 else ""
        if re.match(r"(?i)\s+(?:will|to|shall|is going to|needs to|has to|should)\s+[a-z]", tail) or \
           not re.search(r"(?i)\bka kaam\b", s) and re.search(r"(?i)^\s*(?:\w+\s){0,5}(dekh lega|dekh legi|karega|karegi|sambhalega|sambhalegi|kar lega|kar legi|bhejega|bhejegi|banayega|banayegi|बघेल|करेल)\b", tail):
            return {"kind": "task", "attribute": "task", "owner_person_id": p["person_id"], "confidence": 0.75}
        if re.match(r"\s*,", tail) and re.search(r"(?i)\b(please|pls|plz|kar de|bhej de|पाठव|kar na|send|share|book|check)\b", s):
            return {"kind": "task", "attribute": "task", "owner_person_id": p["person_id"], "confidence": 0.65}
    return None


def discover(text: str, index: Index, ref: date) -> list[int]:
    """Create entities for new events, organisations and places named in the text."""
    created = []
    for m in EVENT_RX.finditer(text):
        base = m.group(1).strip()
        first = base.split()[0]
        if first.lower() in {"the", "our", "this", "last", "next", "a", "for", "at", "in", "and", "of", "dear", "hi"}:
            base = " ".join(base.split()[1:])
            if len(base.split()) < 2:
                continue
        name = f"{base} {m.group(2)}" if m.group(2) else base
        if m.group(2):
            extra = [f"{base.split()[-1]} {m.group(2)}"]
            if not index.get(base) or index.get(base)["kind"] == "event":
                extra.append(base)
            eid, new = index.ensure("event", name, extra_aliases=extra)
            if not new:
                for al in extra:
                    index.add_alias(eid, al, "auto")
        else:
            if index.get(base):
                continue
            eid, new = index.ensure("event", name)
        if new:
            created.append(eid)
    for m in ORG_RX.finditer(text):
        name = clean_org(m.group(1))
        words = name.split()
        while len(words) > 2 and (index.get(words[0]) or {}).get("kind") == "person":
            words = words[1:]           # "Priya Kalyani Components": Priya is a member, not part of the name
        name = " ".join(words)
        if len(name.split()) < 2 or name.split()[0].lower() in {"the", "our", "dear", "from", "with", "by", "hi"}:
            name = " ".join(name.split()[1:])
            if len(name.split()) < 2:
                continue
        kind = "sponsor" if re.search(r"(?i)sponsor", text) and re.search(r"(?i)components|technologies|electronics|solutions|industries|bank|systems|labs|pvt|ltd", name + m.group(0)) else "vendor"
        eid, new = index.ensure(kind, name)
        if new:
            created.append(eid)
    for m in PLACE_RX.finditer(text):
        name = m.group(1).strip()
        if name.split()[0].lower() in {"the", "at", "in", "our"}:
            name = " ".join(name.split()[1:])
        if len(name.split()) >= 2 and not index.get(name):
            eid, new = index.ensure("place", name)
            if new:
                created.append(eid)
    for m in HONORIFIC_RX.finditer(text):
        name = m.group(1).strip()
        if len(name.split()) >= 2 and not index.get(name):
            eid, new = index.ensure("person", name)
            if new:
                created.append(eid)
    return created
