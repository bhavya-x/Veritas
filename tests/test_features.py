"""Stage 6: club features, and that each one respects access."""
from datetime import date

from conftest import pid, sign_in

from veritas import features, memory
from veritas.access import viewer_for

MONEY = ("52,000", "48k", "45,000", "₹48,000", "1,41,500", "₹60,000", "15k")


def venue_values(page):
    money = next((s for s in page["sections"] if s["id"] == "money"), None)
    g = next((g for g in money["groups"] if g["label"] == "Venue cost"), None) if money else None
    return [v["fact"]["value"] for v in g["values"]] if g else []


def test_time_machine_shows_what_was_known_then(club):
    aditi = viewer_for(pid("Aditi Kulkarni"))
    then = memory.entity_page(aditi, "circuit-sprint-2026", when=date(2025, 12, 15))
    assert venue_values(then) == ["₹45,000"]                       # before the revised quote of 18 Dec
    later = memory.entity_page(aditi, "circuit-sprint-2026", when=date(2025, 12, 19))
    assert venue_values(later) == ["₹48,000"]                      # the vendor's own revision replaced it
    now = memory.entity_page(aditi, "circuit-sprint-2026")
    assert len(venue_values(now)) >= 2                            # today: the sheet and the bill disagree


def test_playbook_counts_back_from_the_next_edition_and_hides_money_from_juniors(club):
    p = features.playbook(viewer_for(pid("Aditi Kulkarni")), "circuit-sprint-2027")
    assert p["past"] and p["upcoming"] and p["checklist"] and p["lessons"]
    assert all(c["by"] for c in p["checklist"])
    junior = features.playbook(viewer_for(pid("Sneha Pawar")), "circuit-sprint-2027")
    assert not any(x in repr(junior) for x in MONEY)


def test_exit_interview_finds_gaps(club):
    x = features.exit_interview(viewer_for(pid("Aditi Kulkarni")), pid("Kabir Shah"))
    assert any("Kabir" not in q["q"] and "portal" in q["q"] for q in x["questions"]) or any("task" in q["why"].lower() for q in x["questions"])
    assert any("lessons" in q["why"].lower() or "turnout" in q["why"].lower() or "task" in q["why"].lower() for q in x["questions"])


def test_digest_and_start_guide_respect_the_post(club):
    d = features.digest(viewer_for(pid("Sneha Pawar")), days=400)
    assert not any(x in features.digest_text(viewer_for(pid("Sneha Pawar")), d) for x in MONEY)
    g = features.start_guide(viewer_for(pid("Sneha Pawar")))
    assert g["teams"] and g["leads"] and not any(x in repr(g) for x in MONEY)


def test_sponsor_memory_shows_what_is_still_owed_to_core_only(club):
    core = memory.entity_page(viewer_for(pid("Aditi Kulkarni")), "kalyani-components")
    owed = [x["f"]["value"] for x in core["dealings"]["owed"]]
    assert "₹20,000" in owed
    assert core["dealings"]["people"]
    junior = memory.entity_page(viewer_for(pid("Sneha Pawar")), "kalyani-components")
    assert junior is None or "₹20,000" not in repr(junior)


def test_who_knows_what(club):
    people = memory.who_knows(viewer_for(pid("Rohan Deshmukh")), "registration portal")
    assert any(p["name"] == "Kabir Shah" for p in people)


def test_feature_pages_render(client):
    sign_in(client, "Aditi Kulkarni")
    for u in ["/playbook/circuit-sprint-2027", f"/exit/{pid('Kabir Shah')}", "/digest", "/start", "/knows?q=portal",
              "/time-machine?on=2025-12-15&slug=circuit-sprint-2026", "/ideas?q=robotics workshop", "/meetings"]:
        assert client.get(u).status_code == 200, u
    sign_in(client, "Sneha Pawar")
    assert client.get(f"/exit/{pid('Kabir Shah')}").status_code == 404    # only the person or the committee
