"""Real, offline Chromium workflows. Run from the ledger root with:

    LEDGER_BROWSER=1 .venv/bin/python -m pytest tests/test_browser.py

Add VERITAS_SCREENSHOTS=1 to create missing documentation PNGs from seeded
fixtures. Existing images are never overwritten, even in screenshot mode.
"""
from __future__ import annotations

import json
import os
import re
from contextlib import contextmanager
from pathlib import Path
from threading import Thread
from urllib.parse import urlsplit

import pytest

pytestmark = pytest.mark.skipif(
    os.environ.get("LEDGER_BROWSER") != "1", reason="set LEDGER_BROWSER=1 to run real Chromium"
)
if os.environ.get("LEDGER_BROWSER") == "1":
    from playwright import sync_api as pw
    expect = pw.expect

ROOT = Path(__file__).resolve().parents[1]
QUESTION = "Who owns the dependency of Kestrel?"
DESKTOP = {"width": 1440, "height": 1000}
PHONE = {"width": 390, "height": 844}
CITATION = re.compile(r"#source/(\d+)/(\d+)/(\d+)")


@pytest.fixture(scope="module")
def corpus():
    return {row["key"]: row for row in json.loads((ROOT / "fixtures/corpus.json").read_text("utf-8"))}


@pytest.fixture(scope="module")
def chromium():
    with pw.sync_playwright() as driver:
        # Opt-in is an acceptance gate: a missing browser must fail CI, not pass by skipping.
        browser = driver.chromium.launch(headless=True, timeout=15_000)
        try:
            yield browser
        finally:
            browser.close()


@contextmanager
def serve(database):
    from ledger import create_app
    from werkzeug.serving import make_server

    app = create_app({"VERITAS_DB": database, "VERITAS_MODEL": ""})
    with make_server("127.0.0.1", 0, app, threaded=True) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join(timeout=5)
            assert not thread.is_alive(), "WSGI server did not stop"


@pytest.fixture(params=[DESKTOP, PHONE], ids=["desktop", "mobile-390"])
def visit(chromium, request):
    problems = []
    viewport = request.param
    mobile = viewport == PHONE

    @contextmanager
    def open_page(origin):
        context = chromium.new_context(viewport=viewport, is_mobile=mobile, has_touch=mobile,
                                       locale="en-GB", timezone_id="UTC", service_workers="block")
        context.set_default_timeout(5_000)
        context.set_default_navigation_timeout(10_000)
        # Only intercept off-origin traffic. Every local asset and API response
        # comes from the live app, including session establishment and writes.
        def external(url):
            dest = urlsplit(url)
            scheme = {"ws": "http", "wss": "https"}.get(dest.scheme, dest.scheme)
            return scheme in ("http", "https") and f"{scheme}://{dest.netloc}" != origin

        def block(route):
            problems.append(f"external request: {route.request.url}")
            route.abort()

        def block_socket(socket):
            problems.append(f"external WebSocket: {socket.url}")
            socket.close()

        context.route(external, block)
        context.route_web_socket(external, block_socket)
        context.on("request", lambda r: problems.append(f"off-origin request: {r.url}") if external(r.url) else None)
        context.on("console", lambda m: problems.append(f"console error: {m.text}") if m.type == "error" else None)
        context.on("weberror", lambda e: problems.append(f"page error: {e.error}"))
        try:
            page = context.new_page()
            page.goto(origin)
            expect(page.get_by_role("heading", name="Register overview")).to_be_visible()
            fits(page)
            yield page
        finally:
            context.close()

    yield open_page
    assert not problems, "\n".join(problems)


@pytest.fixture
def desk(visit, tmp_path):
    from ledger.__main__ import _seed

    database = tmp_path / "seeded.sqlite"
    _seed(database)
    with serve(database) as origin, visit(origin) as page:
        yield page


def fits(page):
    """Compare to the configured width too: mobile layout inflation can hide overflow."""
    widths = page.evaluate("""() => [document.documentElement.clientWidth,
        document.documentElement.scrollWidth, document.body.scrollWidth]""")
    client, document, body = widths
    assert max(document, body) <= client <= page.viewport_size["width"], (
        f"{page.url}: viewport {page.viewport_size['width']}, client {client}, "
        f"document {document}, body {body}"
    )


def capture_seeded(page, name):
    if os.environ.get("VERITAS_SCREENSHOTS") != "1" or page.viewport_size != DESKTOP:
        return
    target = ROOT / "docs" / "images" / name
    if target.exists():
        return
    image = page.screenshot(full_page=True, animations="disabled")
    target.parent.mkdir(exist_ok=True)
    with target.open("xb") as out:
        out.write(image)


def nav(page, name):
    return page.get_by_role("navigation", name="Workspace").get_by_role("link", name=name, exact=True)


def paragraph(corpus, key, ordinal):
    return corpus[key]["body"].split("\n\n")[ordinal - 1]


def open_cited(page, link, corpus, key, ordinal, *, historical=False):
    href = link.get_attribute("href")
    match = CITATION.fullmatch(href)
    assert match, f"Not a revision-and-passage permalink: {href}"
    link.click()
    expect(page).to_have_url(re.compile(re.escape(href) + "$"))
    expect(page.get_by_role("heading", name=corpus[key]["title"], exact=True)).to_be_visible()
    expect(page.get_by_label("Revision", exact=True).locator("option:checked")).to_have_text(
        f"r.01 · {'Historical' if historical else 'Current'}"
    )
    article = page.get_by_role("article", name=f"Passage {ordinal}", exact=True)
    expect(article).to_have_id(f"passage-{match[3]}")
    expect(article.get_by_text("Cited passage", exact=True)).to_be_visible()
    expect(article.locator(".passage-text")).to_have_text(paragraph(corpus, key, ordinal))
    expect(article).to_be_focused()
    expect(article).to_be_in_viewport()
    fits(page)
    return article


def test_desk_opens_both_competing_passages(desk, corpus):
    case = desk.get_by_role("region", name="Ownership review")
    expect(case.get_by_role("heading", name="Who owns Relay?")).to_be_visible()
    expect(case.get_by_role("article")).to_have_count(2)
    for key in ("REG-204", "MEM-031"):
        card = case.get_by_role("article").filter(has_text=key)
        expect(card.locator("blockquote")).to_have_text(paragraph(corpus, key, 2))
        expect(card.get_by_text("pending", exact=True)).to_be_visible()
        link = card.get_by_role("link", name=f"Open passage 2 in {key}, revision 1")
        expect(card.get_by_role("link", name=f"{key} / r.01 / ¶02")).to_have_attribute("href", link.get_attribute("href"))
        open_cited(desk, link, corpus, key, 2)
        nav(desk, "Overview").click()
    expect(case.get_by_role("article")).to_have_count(2)
    capture_seeded(desk, "desk.png")


def test_keyboard_navigation(desk):
    desk.keyboard.press("Tab")
    skip = desk.get_by_role("link", name="Skip to content")
    expect(skip).to_be_focused()
    expect(skip).to_be_in_viewport(ratio=1)
    desk.keyboard.press("Tab")
    expect(desk.get_by_role("link", name="Veritas / Evidence Ledger overview")).to_be_focused()
    for name in ("Overview", "Sources", "Search", "Impact", "Receipts"):
        desk.keyboard.press("Tab")
        link = nav(desk, name)
        expect(link).to_be_focused()
        expect(link).to_be_in_viewport(ratio=1)
        assert link.evaluate("""e => { const s = getComputedStyle(e); return e.matches(':focus-visible')
            && s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) > 0
            && s.outlineColor !== 'rgba(0, 0, 0, 0)'; }"""), f"No visible keyboard ring on {name}"
    desk.keyboard.press("Enter")
    expect(desk.get_by_text("No receipts filed", exact=True)).to_be_visible()
    expect(nav(desk, "Receipts")).to_have_attribute("aria-current", "page")
    expect(desk.get_by_role("main")).to_be_focused()
    fits(desk)
    desk.keyboard.press("Tab")
    expect(desk.get_by_role("link", name="Open query desk")).to_be_focused()
    desk.keyboard.press("Enter")
    expect(desk.get_by_role("heading", name="Query desk")).to_be_visible()
    expect(nav(desk, "Search")).to_have_attribute("aria-current", "page")


def test_two_hop_receipt_survives_source_revision(desk, corpus):
    page = desk
    nav(page, "Search").click()
    page.get_by_role("searchbox", name="Question").fill(QUESTION)
    expect(page.get_by_role("radio", name="Graph", exact=True)).to_be_checked()
    page.get_by_role("button", name="Run search", exact=True).click()
    expect(page.get_by_role("status").filter(has_text="Search complete")).to_have_text("Search complete. 3 cited passages.")
    expect(page.locator(".inv-answer-text")).to_contain_text("The evidence does not establish a unique owner.")
    expect(page.locator(".inv-path")).to_have_count(2)
    for owner, key in (("Arun Rao", "MEM-031"), ("Inez Soto", "REG-204")):
        path = page.get_by_role("article").filter(has=page.get_by_text(f"Kestrel to {owner}", exact=True))
        hops = path.get_by_role("listitem")
        expect(hops).to_have_count(2)
        for index, (direction, stations, arrow, source, ordinal) in enumerate([
            ("outgoing", ["Kestrel", "Relay"], "depends on →", "OPS-101", 3),
            ("incoming", ["Relay", owner], "← owns", key, 2),
        ]):
            hop = hops.nth(index)
            expect(hop.get_by_text(f"Hop {index + 1} · {direction}", exact=True)).to_be_visible()
            expect(hop.locator(".inv-station")).to_have_text(stations)
            expect(hop.locator(".inv-track")).to_have_text(arrow)
            witness = page.locator(".inv-source-card").filter(has_text=corpus[source]["title"])
            expect(witness.locator("q")).to_have_text(paragraph(corpus, source, ordinal))
            expect(hop.get_by_role("link")).to_have_attribute("href", witness.get_attribute("href"))
    fits(page)
    page.get_by_role("button", name="Pin receipt").click()
    expect(page.get_by_role("heading", name=QUESTION, exact=True)).to_be_visible()
    expect(page.locator(".inv-drift .inv-tag")).to_have_text("Unchanged")
    original = page.locator(".inv-comparison-col").filter(has=page.get_by_role("heading", name="Original answer"))
    current = page.locator(".inv-comparison-col").filter(has=page.get_by_role("heading", name="Current answer"))
    pinned = original.locator(".inv-answer-text").inner_text()
    for phrase in ("Kestrel depends on Relay", "Inez Soto owns Relay", "Arun Rao owns Relay"):
        assert phrase in pinned
    expect(current.locator(".inv-answer-text")).to_have_text(pinned)
    fits(page)
    capture_seeded(page, "receipt.png")

    original_link = original.locator(".inv-source-card").filter(has_text=corpus["REG-204"]["title"])
    pinned_href = original_link.get_attribute("href")
    open_cited(page, original_link, corpus, "REG-204", 2)
    page.get_by_role("link", name="Edit source").click()
    expect(page.get_by_label("File key")).to_have_value("REG-204")
    body = page.get_by_label("Document text")
    expect(body).to_have_value(corpus["REG-204"]["body"])
    body.fill(corpus["REG-204"]["body"].replace("Inez Soto owns Relay", "Mara Bell owns Relay"))
    page.get_by_role("button", name="Save revision").click()
    expect(page.get_by_role("status")).to_have_text("Filed REG-204 / r.02.")
    new_revision = urlsplit(page.url).fragment
    assert new_revision.split("/")[:2] == pinned_href[1:].split("/")[:2], "edit created a different source"

    nav(page, "Receipts").click()
    page.get_by_role("link").filter(has_text=QUESTION).click()
    expect(page.locator(".inv-drift .inv-tag")).to_have_text("Changed")
    _, source_id, old_rev, _ = pinned_href.split("/")
    expect(page.locator(".inv-reasons")).to_contain_text(f"Source {source_id} advanced from revision {old_rev} to {new_revision.split('/')[-1]}.")
    expect(original.locator(".inv-answer-text")).to_have_text(pinned)
    expect(current.locator(".inv-answer-text")).to_contain_text("Mara Bell owns Relay")
    expect(current.locator(".inv-answer-text")).not_to_contain_text("Inez Soto")
    expect(current.locator(".inv-answer-text")).to_contain_text("Arun Rao owns Relay")
    new_link = current.locator(".inv-source-card").filter(has_text=corpus["REG-204"]["title"])
    expect(new_link).to_have_attribute("href", re.compile(rf"#{re.escape(new_revision)}/\d+$"))
    expect(new_link.locator("q")).to_have_text(paragraph(corpus, "REG-204", 2).replace("Inez Soto", "Mara Bell"))
    expect(original_link).to_have_attribute("href", pinned_href)
    fits(page)
    open_cited(page, original_link, corpus, "REG-204", 2, historical=True)
    expect(page.get_by_role("button", name="Approve")).to_have_count(0)
    page.get_by_text("Original document text", exact=True).click()
    expect(page.locator(".raw-record pre")).to_have_text(corpus["REG-204"]["body"])


def test_review_persists_and_resolves_contested_case(desk, corpus):
    link = desk.get_by_role("link", name="Open passage 2 in MEM-031, revision 1")
    article = open_cited(desk, link, corpus, "MEM-031", 2)
    expect(article.locator(".triple strong")).to_have_text(["Arun Rao", "Relay"])
    reject = article.get_by_role("button", name="Reject")
    reject.click()
    expect(article.get_by_role("status")).to_have_text("Review recorded: pending → rejected.")
    expect(reject).to_be_disabled()
    desk.reload()
    expect(article.locator(".claim-state")).to_have_text("rejected")
    expect(reject).to_be_disabled()
    nav(desk, "Overview").click()
    expect(desk.get_by_role("heading", name="No contested ownership")).to_be_visible()
    event = desk.locator(".audit-events li").filter(has_text="Claim rejected")
    expect(event).to_contain_text("pending → rejected")
    expect(event.get_by_role("link")).to_have_text("MEM-031 / r.01")


def test_impact_witnesses_across_three_levels(desk, corpus):
    nav(desk, "Impact").click()
    expect(desk.get_by_label("Starting entity")).to_have_value("INC-042")
    expect(desk.get_by_role("heading", name="Downstream trail")).to_be_visible()
    depth = desk.get_by_label("Depth", exact=True)
    for n in (2, 3):
        depth.select_option(str(n))
        desk.get_by_role("button", name="Trace impact").click()
        expect(desk.get_by_role("status")).to_contain_text(f"within {n} hops.")
        expect(desk.get_by_role("heading", name="Level 03")).to_have_count(int(n == 3))
    for level, (start, end, claim, key) in enumerate([
        ("INC-042", "Relay", "INC-042 blocks Relay.", "INC-042"),
        ("Relay", "Tideboard", "Tideboard depends on Relay.", "OPS-118"),
        ("Tideboard", "Harbor Desk", "Harbor Desk depends on Tideboard.", "OPS-127"),
    ], 1):
        section = desk.locator(".inv-level").filter(has=desk.get_by_role("heading", name=f"Level {level:02}"))
        branch = section.locator(".inv-branch").filter(has=desk.get_by_role("heading", name=f"{start} to {end}"))
        expect(branch.locator(".inv-station")).to_have_text([start, end])
        expect(branch.locator(".inv-track")).to_have_text("blocks →" if level == 1 else "← depends on")
        branch.locator("summary").click()
        witness = branch.get_by_role("link")
        expect(witness).to_contain_text(corpus[key]["title"])
        expect(witness.locator("q")).to_have_text(paragraph(corpus, key, 2))
        expect(witness.locator("q")).to_contain_text(claim)
    fits(desk)
    capture_seeded(desk, "impact.png")
    open_cited(desk, witness, corpus, "OPS-127", 2)


def test_fresh_txt_import_survives_server_restart(visit, tmp_path):
    database = tmp_path / "fresh.sqlite"
    key, title = "TXT-801", "Synthetic signal handover"
    note = "Lotus depends on Beacon. The test signal uses a saffron pennant."
    text = f"Fictional shift notes\n\n{note}"
    with serve(database) as origin, visit(origin) as page:
        nav(page, "Sources").click()
        expect(page.get_by_role("heading", name="No source files yet")).to_be_visible()
        page.get_by_role("link", name="Import file", exact=True).click()
        page.get_by_label("File key").fill(key)
        page.get_by_label("Document title").fill(title)
        page.get_by_label("Source file").set_input_files({"name": "handover.txt", "mimeType": "text/plain", "buffer": text.encode()})
        fits(page)
        page.get_by_role("button", name="Import file").click()
        expect(page.get_by_role("status")).to_have_text(f"Filed {key} / r.01.")
        expect(page.get_by_role("heading", name=title)).to_be_visible()
        revision = urlsplit(page.url).fragment
    # A new app/session key, server and browser context share only the SQLite file.
    with serve(database) as origin, visit(origin) as page:
        nav(page, "Sources").click()
        row = page.get_by_role("row").filter(has_text=key)
        expect(row).to_contain_text(title)
        row.get_by_role("link", name=key).click()
        expect(page).to_have_url(origin + "/#" + revision)
        article = page.get_by_role("article", name="Passage 2", exact=True)
        expect(article.locator(".passage-text")).to_have_text(note)
        expect(article.locator(".triple strong")).to_have_text(["Lotus", "Beacon"])
        expect(article.locator(".predicate")).to_have_text("DEPENDS_ON")
        expect(article.locator(".claim-state")).to_have_text("pending")
        fits(page)


def test_original_receipt_download_and_print_layout(desk, tmp_path):
    nav(desk, 'Search').click()
    desk.get_by_role('button', name='What blocks Relay?', exact=True).click()
    desk.get_by_role('button', name='Pin receipt').click()
    expect(desk.get_by_role('heading', name='Receipt 1', exact=True)).to_be_visible()
    with desk.expect_download() as event:
        desk.get_by_role('button', name='Download original JSON').click()
    file = tmp_path / event.value.suggested_filename
    event.value.save_as(file)
    receipt = json.loads(file.read_text(encoding='utf-8'))
    assert set(receipt) == {'id', 'query', 'mode', 'created_at', 'result'}
    assert receipt['result']['paths'][0]['target'] == 'INC-042'
    assert receipt['result']['citations'][0]['text'].startswith('INC-042 blocks Relay.')
    desk.emulate_media(media='print')
    expect(desk.get_by_role('heading', name='Original answer')).to_be_visible()
    expect(desk.get_by_role('heading', name='Current answer')).to_be_visible()
    expect(desk.get_by_text('Print report', exact=True)).to_be_hidden()
