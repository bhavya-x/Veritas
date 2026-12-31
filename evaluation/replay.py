"""Replay original evidence after one controlled change, without running the retrieval bench."""
import sys
sys.dont_write_bytecode = True  # The readings are the only output, including on a clean checkout.

import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
from ledger import receipts, store

QUESTIONS = {  # Verbatim documented questions from evaluation/questions.json; no gold or tuning.
    'T01': 'Who owns the dependency of Kestrel?',
    'H01': 'Who owns Tideboard?',
    'T04': 'Who owns the dependency of Customs Desk?',
}
# name, documented question, mutation target, expected all-cites head stability, expected warning
CASES = [
    ('unrelated_write', 'T01', 'INC-042', True, False),
    ('insert_before', 'T01', 'OPS-101', False, True),
    ('replace_sentence', 'H01', 'OPS-118', False, True),
    ('append_after', 'T04', 'INC-057', True, True),
    ('reject_support', 'T01', 'MEM-031', True, True),
]
NOTE = 'The stationery cupboard contains spare envelopes.'


def require(ok, message):
    if not ok:
        raise ValueError(f'invalid replay trial: {message}')


def sha(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def compare(conn, cite):
    """Read each locator from storage, never from the fresh search results."""
    join = '''SELECT r.id AS revision_id, r.body, p.id AS passage_id, p.start, p.end, p.text
              FROM sources s JOIN revisions r ON r.source_id=s.id
              JOIN passages p ON p.revision_id=r.id WHERE s.id=? AND '''
    sid, rid, pid = (cite[k] for k in ('source_id', 'revision_id', 'passage_id'))
    old = conn.execute(join + 'r.id=? AND p.id=?', (sid, rid, pid)).fetchone()
    head = conn.execute(join + 'r.id=s.current_revision AND p.ordinal=?',
                        (sid, cite['ordinal'])).fetchone()
    start, end, text = cite['start'], cite['end'], cite['text']
    pinned_exact = (old is not None and (old['start'], old['end']) == (start, end)
                    and 0 <= start < end <= len(old['body'])
                    and old['body'][start:end] == old['text'] == text)
    head_text = head['body'][head['start']:head['end']] if head else None
    head_exact = head is not None and head_text == head['text'] == text
    row = {k: cite[k] for k in ('ref', 'source_id', 'revision_id', 'passage_id', 'ordinal',
                                'start', 'end', 'text')}
    row.update(pinned_exact=pinned_exact, head_exact=head_exact,
               head={k: head[k] for k in ('revision_id', 'passage_id', 'start', 'end')} if head else None)
    if not head_exact:
        row['head_text'] = head_text
    return row


def mutate(conn, kind, key, result):
    source = next(s for s in store.sources(conn) if s['source_key'] == key)
    sid, rid = source['id'], source['current_revision']
    doc = store.detail(conn, sid, rid)
    body = doc['body']
    cited = [c for c in result['citations'] if c['source_id'] == sid]
    require(bool(cited) == (kind != 'unrelated_write'), 'wrong relationship to cited source')
    actor = 'receipt replay evaluation'
    if kind == 'reject_support':
        refs = {c['ref'] for c in cited}
        steps = {s['claim_id']: s for p in result['paths'] for s in p['steps'] if s['ref'] in refs}
        require(len(steps) == 1, 'expected one supporting claim in the selected source')
        cid, step = next(iter(steps.items()))
        require(step['status'] == 'pending', 'claim must initially be pending')
        write = store.review(conn, cid, 'rejected', actor, expected_status=step['status'])
        after = store.detail(conn, sid)
        claim = next(c for c in after['claims'] if c['id'] == cid)
        require(write['changed'] and claim['status'] == 'rejected' and
                claim['passage_id'] in {c['passage_id'] for c in cited}, 'review did not take effect')
        require(after['revision']['id'] == rid and after['body'] == body, 'review revised the source')
        return dict(source_key=key, revision_id=rid, claim_id=cid, before=step['status'],
                    after=claim['status'], body_sha256=sha(body))

    if kind == 'insert_before':
        pos = min(c['start'] for c in cited)
        edited = body[:pos] + NOTE + '\n\n' + body[pos:]
    elif kind == 'replace_sentence':
        target, replacement = 'Dev Patel owns Tideboard.', 'Uma Reed owns Tideboard.'
        require(len(cited) == 1 and cited[0]['text'].startswith(target), 'replacement not in cite')
        pos = cited[0]['start']
        edited = body[:pos] + replacement + body[pos + len(target):]
    elif kind in ('append_after', 'unrelated_write'):
        edited = body + '\n\n' + NOTE
    else:
        raise ValueError(f'unknown mutation: {kind}')
    write = store.ingest(conn, key, source['title'], edited, actor)
    after = store.detail(conn, sid)
    new_id = after['revision']['id']
    require(write['changed'] and rid != new_id == write['revision_id'] and
            after['revision']['number'] == doc['revision']['number'] + 1 and
            body != edited == after['body'], 'edit did not publish the intended new head')
    require(store.detail(conn, sid, rid)['body'] == body, 'edit overwrote original revision')
    return dict(source_key=key, before_revision=rid, after_revision=new_id,
                before_sha256=sha(body), after_sha256=sha(after['body']))


def fresh_delta(original, current):
    def ids(r):
        return {c['passage_id'] for c in r['citations']}

    def statements(r):
        return {tuple(tuple(s[k] for k in ('direction', 'subject', 'predicate', 'object', 'status'))
                      for s in p['steps']) for p in r['paths']}

    return dict(gained_passage_ids=sorted(ids(current) - ids(original)),
                lost_passage_ids=sorted(ids(original) - ids(current)),
                same_cited_texts=sorted(c['text'] for c in original['citations']) ==
                                 sorted(c['text'] for c in current['citations']),
                same_recorded_paths=statements(original) == statements(current),
                targets_before=sorted(p['target'] for p in original['paths']),
                targets_after=sorted(p['target'] for p in current['paths']))


def trial(conn, corpus, kind, qid, key, expect_head, expect_warn):
    store.init_db(conn)
    receipts.init_db(conn)
    for doc in corpus:
        require(store.ingest(conn, doc['key'], doc['title'], doc['body'], 'seed')['changed'],
                'seed contained duplicate body for source')
    pinned = receipts.pin(conn, QUESTIONS[qid], mode='graph')
    original = pinned['result']
    require(original['paths'] and original['citations'], 'expected a graph path and citations')
    for cite in original['citations']:
        check = compare(conn, cite)
        require(check['pinned_exact'] and check['head_exact'], 'locator already failed before write')

    def receipt_row():
        return dict(conn.execute('SELECT * FROM receipts WHERE id=?', (pinned['id'],)).fetchone())

    before = receipt_row()
    change = mutate(conn, kind, key, original)
    inspected = receipts.inspect(conn, pinned['id'])
    after = receipt_row()
    immutable = before == after and inspected['result'] == original
    require(immutable, 'stored receipt or inspected original changed')
    cites = [compare(conn, c) for c in original['citations']]
    drift = inspected['drift']
    warn = drift['status'] == 'changed'
    scores = dict(citations=len(cites), pinned_exact=sum(c['pinned_exact'] for c in cites),
                  head_exact=sum(c['head_exact'] for c in cites),
                  pinned_all=all(c['pinned_exact'] for c in cites), head_all=all(c['head_exact'] for c in cites),
                  warning=warn)
    return dict(case=kind, question=qid, expected=dict(pinned_all=True, head_all=expect_head, warning=expect_warn),
                mutation=change, receipt_id=pinned['id'], receipt_unchanged=immutable,
                result_json_sha256=sha(after['result_json']), scores=scores, citations=cites,
                drift_reasons=drift['reasons'], fresh=fresh_delta(original, drift['current']))


def main():
    fixture = (ROOT / 'fixtures/corpus.json').read_bytes()
    corpus = json.loads(fixture)
    cases = []
    for spec in CASES:
        with closing(store.connect(':memory:')) as conn:
            cases.append(trial(conn, corpus, *spec))
    totals = {k: sum(c['scores'][k] for c in cases) for k in cases[0]['scores']}
    totals['cases'] = len(cases)
    report = dict(protocol='ledger-receipt-replay-v1', command='.venv/bin/python evaluation/replay.py',
                  python=sys.version.split()[0], sqlite=sqlite3.sqlite_version,
                  fixture='fixtures/corpus.json', seed_sources=len(corpus),
                  fixture_sha256=hashlib.sha256(fixture).hexdigest(),
                  script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                  questions=QUESTIONS, question_source='evaluation/questions.json (T01 also in README.md)',
                  method={
                      'isolation': 'Fresh in-memory SQLite seed per case. Production graph pin, default limit; one committed ingest or review, then inspect. No retrieval bench, gold labels or model.',
                      'handoff': 'Another reader should be able to reopen every original citation exactly, even if a fresh answer changes. Compare the entire stored receipt row across the change and inspect the original result.',
                      'unit': 'One original citation per case, not one path step. Exact means character-for-character full passage, no normalization. All means every original citation in that case.',
                      'pinned': 'Join source, revision and passage IDs. Match stored bounds to pinned bounds; compare both stored passage and revision body[start:end] to pinned text (Python characters, end exclusive).',
                      'head': 'Resolve only the same source and one-based paragraph ordinal at its current head, using that passage’s own offsets. Missing is not exact. Both locators must start exact.',
                      'stability': 'Unrelated write should not warn. A cited revision advance or supporting review should warn. Append should preserve head text and recorded paths despite new IDs; review should preserve head text despite losing support.',
                      'fresh': 'Inspect reruns the question. Compare passage ID sets, cited text multisets, and directed paths of recorded statements/statuses ignoring rank and IDs. IDs are local to each trial.',
                      'limits': 'Selected synthetic handoffs in a retained ledger. No retrieval accuracy, general warning rate, semantic truth, tamper resistance, or cross-database ID portability is tested.',
                  }, totals=totals, cases=cases)
    (HERE / 'replay-readings.json').write_text(json.dumps(report, ensure_ascii=False, allow_nan=False,
                                                         separators=(',', ':')) + '\n', encoding='utf-8')
    for c in cases:
        print(c['case'], c['scores'])
    print('totals', totals)


if __name__ == '__main__':
    main()
