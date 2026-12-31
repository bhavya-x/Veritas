"""Persistence, graph and CLI contracts. Every writer uses a pytest temp directory."""
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, nullcontext
from pathlib import Path
from threading import Barrier

import pytest

from ledger import receipts, search, store
from ledger.__main__ import main


@pytest.fixture
def db(tmp_path):
    with closing(store.connect(tmp_path / 'store.sqlite')) as conn:
        store.init_db(conn)
        yield conn


def publish(conn, body, key='desk', title='Desk register'):
    return store.ingest(conn, key, title, body, 'clerk')


def state(conn):
    """Include the actual FTS rows and audit, not just the visible source head."""
    tables = ('sources', 'revisions', 'passages', 'passage_fts', 'claims', 'audit')
    return {t: [tuple(r) for r in conn.execute(f'SELECT rowid, * FROM {t} ORDER BY rowid')]
            for t in tables}


def test_revision_round_trip_head_dedup_and_delta(db):
    body = '  Ada owns Relay. Relay is owned by Ada.\n\nRelay uses Atlas.  '
    first = publish(db, body)
    sid, rid = first['source_id'], first['revision_id']
    initial = store.detail(db, sid)
    assert initial['body'] == body
    assert len(initial['claims']) == 2  # repeated affirmative fact in one passage
    before = state(db)
    same = store.ingest(db, 'desk', 'Unused title', body, 'another clerk')
    assert same == {**first, 'changed': False}
    assert state(db) == before

    second = publish(db, 'Bea owns Relay.\n\nRelay uses Atlas.', title='Amendment')
    head = store.detail(db, sid)
    assert second['changed'] and second['number'] == 2
    assert second['revision_id'] != rid
    assert head['source']['current_revision'] == second['revision_id']
    assert head['delta'] == {
        'added': [{'subject': 'Bea', 'predicate': 'OWNS', 'object': 'Relay'}],
        'removed': [{'subject': 'Ada', 'predicate': 'OWNS', 'object': 'Relay'}],
    }
    historical = store.detail(db, sid, rid)
    for field in ('revision', 'passages', 'claims', 'delta', 'body'):
        assert historical[field] == initial[field]
    # Deduplication is relative to the head, not the entire history.
    third = publish(db, body)
    assert third['changed'] and third['number'] == 3
    assert len({r['revision_id'] for r in (first, second, third)}) == 3


@pytest.mark.parametrize('statement', [
    'UPDATE revisions SET title = ? WHERE id = 1',
    'DELETE FROM revisions WHERE title = ?',
])
def test_revision_records_are_immutable(db, statement):
    first = publish(db, 'Ada owns Relay.')
    initial = store.detail(db, first['source_id'])
    with pytest.raises(sqlite3.IntegrityError, match='immutable'), db:
        db.execute(statement, ('Desk register',) if statement.startswith('DELETE') else ('Edited',))
    assert store.detail(db, first['source_id']) == initial


def test_offsets_are_exclusive_unicode_character_positions_across_paragraph_splits(db):
    first = 'Café 🚆\r\n  Cafe\u0301 on the next line.'
    repeated = 'München 🚉'
    parts = ['\t\r\n  ', first, '  \r\n \t\r\n\u2003', repeated, '\n\n', repeated, ' \n']
    body = ''.join(parts)
    item = publish(db, body)
    doc = store.detail(db, item['source_id'])
    assert doc['body'] == body
    expected = []
    for ordinal, i in enumerate((1, 3, 5), 1):
        start = len(''.join(parts[:i]))
        expected.append((ordinal, start, start + len(parts[i]), parts[i]))
    assert [(p['ordinal'], p['start'], p['end'], p['text']) for p in doc['passages']] == expected
    for p in doc['passages']:
        assert p['text'] == doc['body'][p['start']:p['end']]


@pytest.mark.parametrize('caller_transaction', [False, True], ids=['standalone', 'savepoint'])
def test_failed_ingestion_rolls_back_head_claims_index_and_audit(db, monkeypatch, caller_transaction):
    publish(db, 'Ada owns Relay.')
    original = store.extract

    def interrupted(text):
        if text == 'Second paragraph.':
            raise RuntimeError('interrupted extraction')
        yield from original(text)

    with db if caller_transaction else nullcontext():
        if caller_transaction:
            publish(db, 'Sol owns Atlas.', key='separate')
        before = state(db)
        monkeypatch.setattr(store, 'extract', interrupted)
        with pytest.raises(RuntimeError, match='interrupted extraction'):
            publish(db, 'Bea owns Relay.\n\nSecond paragraph.')
        assert db.in_transaction is caller_transaction
        assert state(db) == before
        assert not db.execute("SELECT rowid FROM passage_fts WHERE passage_fts MATCH 'Bea'").fetchall()
    assert state(db) == before


def test_ingest_and_review_respect_caller_rollback(db):
    first = publish(db, 'Ada owns Relay.')
    cid = store.detail(db, first['source_id'])['claims'][0]['id']
    before = state(db)
    with pytest.raises(RuntimeError, match='cancel batch'), db:
        store.review(db, cid, 'approved', 'clerk', 'pending')
        publish(db, 'Bea owns Relay.')
        raise RuntimeError('cancel batch')
    assert state(db) == before


@pytest.mark.parametrize('same_body', [True, False], ids=['same-head', 'distinct-heads'])
def test_concurrent_ingests_of_one_key_are_serialized(tmp_path, same_body):
    path = tmp_path / 'concurrent.sqlite'
    with closing(store.connect(path)) as conn:
        store.init_db(conn)
    bodies = ['Ada owns Relay.'] * 4 if same_body else [f'{name} owns Relay.' for name in ('Ada', 'Bea', 'Cy', 'Dee')]
    ready = Barrier(len(bodies), timeout=10)

    def worker(body):
        with closing(store.connect(path)) as conn:
            ready.wait()
            return publish(conn, body)

    with ThreadPoolExecutor(max_workers=len(bodies)) as pool:
        results = list(pool.map(worker, bodies))
    count = len(set(bodies))
    assert sum(result['changed'] for result in results) == count
    assert len({r['source_id'] for r in results}) == 1
    assert len({r['revision_id'] for r in results}) == count
    with closing(store.connect(path)) as conn:
        sid = results[0]['source_id']
        doc = store.detail(conn, sid)
        assert [r['number'] for r in doc['revisions']] == list(range(count, 0, -1))
        assert doc['source']['current_revision'] == doc['revisions'][0]['id']
        for body, result in zip(bodies, results):
            revision = store.detail(conn, sid, result['revision_id'])
            assert revision['body'] == body
            assert len(revision['claims']) == len(revision['passages']) == 1
        assert len(store.overview(conn)['audit']) == count
        assert conn.execute("SELECT count(*) FROM passage_fts WHERE passage_fts MATCH 'Relay'").fetchone()[0] == count


def test_conflict_uses_current_non_rejected_claims_and_keeps_history(db):
    retired = publish(db, 'Cy owns Relay.')
    old_id = store.detail(db, retired['source_id'])['claims'][0]['id']
    current = publish(db, 'Ada owns Relay.')
    other = publish(db, 'Bea owns Relay.', key='memo')
    ada = store.detail(db, current['source_id'])['claims'][0]['id']
    bea = store.detail(db, other['source_id'])['claims'][0]['id']
    store.review(db, ada, 'approved', 'reviewer', 'pending')
    conflict, = store.overview(db)['conflicts']
    assert conflict['object'] == 'Relay' and set(conflict['owners']) == {'Ada', 'Bea'}
    assert {(c['claim_id'], c['status']) for c in conflict['claims']} == {(ada, 'approved'), (bea, 'pending')}
    store.review(db, bea, 'rejected', 'reviewer', 'pending')
    resolved = store.overview(db)
    assert resolved['conflicts'] == [] and resolved['counts']['conflicts'] == 0
    event = resolved['audit'][0]
    assert (event['claim_id'], event['old_status'], event['new_status']) == (bea, 'pending', 'rejected')
    assert not store.review(db, bea, 'rejected', 'reviewer', 'rejected')['changed']
    assert store.overview(db)['audit'] == resolved['audit']
    publish(db, 'Bea owns Atlas.', key='memo')
    before = state(db)
    for cid, expected in ((old_id, 'pending'), (bea, 'rejected')):
        with pytest.raises(store.StaleReview):
            store.review(db, cid, 'approved', 'reviewer', expected)
    assert state(db) == before
    assert store.detail(db, other['source_id'], other['revision_id'])['claims'][0]['status'] == 'rejected'


def test_impact_direction_cycles_depth_and_revision_witnesses(db):
    sentences = [
        'Queue depends on Hub.', 'Hub depends on Queue.', 'Hub depends on Provider.',
        'Issue blocks Hub.', 'Note affects Hub.', 'Hub blocks Outlet.', 'Hub affects Board.',
        'Queue affects Desk.', 'Hub uses Tool.', 'Ada owns Hub.', 'Hub replaces Old.',
    ]
    item = publish(db, '\n\n'.join(sentences))
    publish(db, 'Retired depends on Hub.', key='extra')
    new = publish(db, 'Ignored depends on Hub.', key='extra')
    cid = store.detail(db, new['source_id'])['claims'][0]['id']
    store.review(db, cid, 'rejected', 'clerk')
    assert store.impact(db, 'Hub', 0)['paths'] == []
    assert set(store.impact(db, 'Hub', 1)['impacted']) == {'Queue', 'Outlet', 'Board'}
    impact = store.impact(db, 'Hub', 8)
    assert sorted(impact['impacted']) == ['Board', 'Desk', 'Outlet', 'Queue']
    expected = {
        'Queue': [('Hub', 'Queue', 'DEPENDS_ON')],
        'Outlet': [('Hub', 'Outlet', 'BLOCKS')],
        'Board': [('Hub', 'Board', 'AFFECTS')],
        'Desk': [('Hub', 'Queue', 'DEPENDS_ON'), ('Queue', 'Desk', 'AFFECTS')],
    }
    paths = {p['entity']: p for p in impact['paths']}
    assert paths.keys() == expected.keys()
    doc = store.detail(db, item['source_id'], item['revision_id'])
    for entity, steps in expected.items():
        path = paths[entity]
        assert path['depth'] == len(steps)
        assert [(s['from'], s['to'], s['predicate']) for s in path['steps']] == steps
        for step in path['steps']:
            evidence, = step['evidence']
            assert (evidence['source_id'], evidence['revision_id']) == (item['source_id'], item['revision_id'])
            claim, = (c for c in doc['claims'] if c['id'] == evidence['claim_id'])
            assert (claim['subject'], claim['predicate'], claim['object']) == (step['subject'], step['predicate'], step['object'])
            assert claim['passage_id'] == evidence['passage_id']
            assert doc['body'][evidence['start']:evidence['end']] == evidence['text']


def test_seed_is_idempotent_and_preserves_operator_edits(tmp_path, monkeypatch, capsys):
    path = tmp_path / 'seed.sqlite'
    monkeypatch.setenv('VERITAS_DB', str(path))
    corpus = json.loads((Path(__file__).resolve().parents[1] / 'fixtures' / 'corpus.json').read_text(encoding='utf-8'))
    assert main(['seed']) == 0
    assert json.loads(capsys.readouterr().out) == {'inserted': len(corpus), 'skipped': 0}
    with closing(store.connect(path)) as conn:
        docs = {s['source_key']: store.detail(conn, s['id']) for s in store.sources(conn)}
        assert {k: d['body'] for k, d in docs.items()} == {r['key']: r['body'] for r in corpus}
        publish(conn, 'Updated by the operator.', key=corpus[0]['key'])
        before = state(conn)
    assert main(['seed']) == 0
    assert json.loads(capsys.readouterr().out) == {'inserted': 0, 'skipped': len(corpus)}
    with closing(store.connect(path)) as conn:
        assert state(conn) == before


def test_backup_is_consistent_searchable_and_never_overwritten(tmp_path, monkeypatch):
    source, backup = tmp_path / 'live.sqlite', tmp_path / 'backup.sqlite'
    monkeypatch.setenv('VERITAS_DB', str(source))
    with closing(store.connect(source)) as conn:
        store.init_db(conn)
        receipts.init_db(conn)
        publish(conn, 'Ada owns Relay.')
        item = publish(conn, 'Bea owns Relay.')
        saved = receipts.pin(conn, 'Who owns Relay?')
        before = state(conn)
        assert main(['backup', str(backup)]) == 0
        original = backup.read_bytes()
        publish(conn, 'Cy owns Relay.')
        with pytest.raises(SystemExit) as refused:
            main(['backup', str(backup)])
        assert refused.value.code == 1
        assert backup.read_bytes() == original
    with closing(store.connect(backup)) as copy:
        assert copy.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        assert copy.execute('PRAGMA foreign_key_check').fetchall() == []
        assert state(copy) == before
        assert store.detail(copy, item['source_id'])['body'] == 'Bea owns Relay.'
        assert search.search(copy, 'Bea', mode='lexical')['citations'][0]['revision_id'] == item['revision_id']
        restored = receipts.inspect(copy, saved['id'])
        assert restored['result'] == saved['result'] and restored['drift']['status'] == 'unchanged'
