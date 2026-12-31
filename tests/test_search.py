"""Evidence paths, receipt drift, and offline model selection contracts."""
import re
import sqlite3
from contextlib import closing
from copy import deepcopy
from unittest.mock import Mock

import pytest

from ledger import receipts, search, store


QUESTION = 'Who owns the dependency of Kestrel?'


@pytest.fixture
def db(tmp_path):
    with closing(store.connect(tmp_path / 'search.sqlite')) as conn:
        store.init_db(conn)
        receipts.init_db(conn)
        yield conn


def add(conn, key, body):
    return store.ingest(conn, key, key, body, 'operator')


@pytest.fixture
def register(db):
    return {
        'handover': add(db, 'handover', 'Dispatch 🚉\n\nKestrel depends on Relay.'),
        'service': add(db, 'service', 'Service register\n\nAda owns Relay.'),
        'weekend': add(db, 'weekend', 'Weekend duty\n\nBea owns Relay.'),
        'planner': add(db, 'planner', 'Cy owns Kestrel.'),
    }


def assert_abstains(answer):
    assert answer['abstained'] is True
    assert answer['paths'] == [] and answer['citations'] == []
    assert answer['answer'].strip() and not refs(answer['answer'])


def refs(text):
    return set(re.findall(r'\[(E\d+)\]', text))


def verify_paths(conn, answer):
    """Resolve every published reference back to its revision, passage and claim."""
    citations = {c['ref']: c for c in answer['citations']}
    assert len(citations) == len(answer['citations'])
    assert len({c['passage_id'] for c in citations.values()}) == len(citations)
    assert citations.keys() == refs(answer['answer'])
    for path in answer['paths']:
        assert refs(path['explanation']) == {s['ref'] for s in path['steps']}
        node = path['anchor']
        for step in path['steps']:
            cite = citations[step['ref']]
            doc = store.detail(conn, cite['source_id'], cite['revision_id'])
            passage, = (p for p in doc['passages'] if p['id'] == cite['passage_id'])
            assert (cite['start'], cite['end'], cite['ordinal']) == (passage['start'], passage['end'], passage['ordinal'])
            assert doc['body'][cite['start']:cite['end']] == cite['text'] == passage['text']
            claim, = (c for c in doc['claims'] if c['id'] == step['claim_id'])
            assert claim['passage_id'] == cite['passage_id']
            for field in ('subject', 'predicate', 'object', 'status'):
                assert claim[field] == step[field]
            assert step['status'] in {'approved', 'pending'}
            if step['direction'] == 'outgoing':
                assert node == step['subject']
                node = step['object']
            else:
                assert step['direction'] == 'incoming' and node == step['object']
                node = step['subject']
        assert path['target'] == node


def test_two_hop_search_cites_both_legs_and_both_owners(db, register):
    answer = search.search(db, QUESTION)
    assert not answer['abstained'] and answer['query'] == QUESTION and answer['mode'] == 'graph'
    assert {p['target'] for p in answer['paths']} == {'Ada', 'Bea'}
    assert len(answer['paths']) == 2
    assert {c['revision_id'] for c in answer['citations']} == {
        register[k]['revision_id'] for k in ('handover', 'service', 'weekend')}
    assert 'unique owner' in answer['answer'].lower()
    for path in answer['paths']:
        assert path['anchor'] == 'Kestrel'
        assert [(s['predicate'], s['direction']) for s in path['steps']] == [
            ('DEPENDS_ON', 'outgoing'), ('OWNS', 'incoming')]
    verify_paths(db, answer)


def test_citation_budget_never_publishes_half_a_path_or_hides_competition(db, register):
    assert_abstains(search.search(db, QUESTION, limit=1))
    limited = search.search(db, QUESTION, limit=2)
    assert not limited['abstained']
    assert len(limited['paths']) == 1 and len(limited['paths'][0]['steps']) == 2
    assert len(limited['citations']) == 2
    assert 'competing' in limited['answer'].lower()
    verify_paths(db, limited)


@pytest.mark.parametrize('query', [
    'What does Kestrel use and replace?',  # unsupported combination of known relations
    'Who owns Kestrel Heights?',          # a shared word is not an entity match
    'Who owns Vesper?',                   # unknown entity
    'What does Kestrel block?',           # known entity without the requested edge
    'Who owns the dependency of Relay?',  # no complete chain in this register
])
def test_graph_abstains_instead_of_returning_lexical_or_partial_evidence(db, register, query):
    assert_abstains(search.search(db, query))


def test_search_excludes_old_heads_and_rejected_claims_from_graph(db):
    original = add(db, 'duty', 'Ada owns Relay.\n\nCopperleaf notes.')
    gone = add(db, 'memo', 'Bea owns Relay. Bluebell register.')
    add(db, 'duty', 'Cy owns Relay.')
    cid = store.detail(db, gone['source_id'])['claims'][0]['id']
    store.review(db, cid, 'rejected', 'clerk')
    answer = search.search(db, 'Who owns Relay?')
    assert [p['target'] for p in answer['paths']] == ['Cy']
    verify_paths(db, answer)
    assert_abstains(search.search(db, 'Copperleaf', mode='lexical'))
    assert_abstains(search.search(db, 'Bluebell'))  # graph fallback cannot repeat the rejected passage
    baseline = search.search(db, 'Bluebell', mode='lexical')
    assert baseline['paths'] == [] and not baseline['abstained']
    assert [c['revision_id'] for c in baseline['citations']] == [gone['revision_id']]
    assert 'rejected' in baseline['answer'].lower()  # lexical quotes remain explicitly qualified
    assert 'Copperleaf' in store.detail(db, original['source_id'], original['revision_id'])['body']


@pytest.mark.parametrize('mode', ['graph', 'lexical'])
def test_unstructured_search_returns_labeled_passage_and_exact_offsets(db, mode):
    record = add(db, 'shift', 'Résumé 🚉\n\n  A violet folder sits at the station desk.  ')
    result = search.search(db, 'violet folder', mode=mode)
    assert not result['abstained'] and result['paths'] == []
    cite, = result['citations']
    assert cite['reason'] and 'source text' in result['answer'].lower()
    assert refs(result['answer']) == {cite['ref']}
    doc = store.detail(db, record['source_id'], record['revision_id'])
    assert doc['body'][cite['start']:cite['end']] == cite['text'] == 'A violet folder sits at the station desk.'


@pytest.mark.parametrize(('query', 'options', 'error'), [
    (None, {}, TypeError), ('Relay', {'mode': 'unknown'}, ValueError),
    ('Relay', {'limit': True}, TypeError), ('Relay', {'limit': '2'}, TypeError),
])
def test_invalid_search_arguments(db, query, options, error):
    with pytest.raises(error):
        search.search(db, query, **options)


@pytest.mark.parametrize(('query', 'limit'), [(' ', 5), ('Relay', 0), ('word ' * 65, 5)])
def test_empty_or_out_of_budget_search_abstains(db, register, query, limit):
    assert_abstains(search.search(db, query, limit=limit))


def test_pin_ignores_unrelated_writes_and_preserves_serialized_result(db, register):
    pin = receipts.pin(db, QUESTION)
    original = deepcopy(pin['result'])
    assert original == search.search(db, QUESTION)
    before = receipts.inspect(db, pin['id'])
    assert before['drift'] == {'status': 'unchanged', 'reasons': [], 'current': original}
    add(db, 'lamp', 'Sol owns Lantern.')
    new = add(db, 'lamp', 'Mara owns Lantern.')
    cid = store.detail(db, new['source_id'])['claims'][0]['id']
    store.review(db, cid, 'approved', 'clerk')
    inspected = receipts.inspect(db, pin['id'])
    assert inspected['result'] == original
    assert inspected['drift']['status'] == 'unchanged' and inspected['drift']['reasons'] == []


def test_source_update_changes_pin_evidence_but_old_citation_still_opens(db, register):
    pin = receipts.pin(db, QUESTION)
    old = register['handover']
    new = add(db, 'handover', 'Kestrel depends on North Desk.')
    inspected = receipts.inspect(db, pin['id'])
    assert inspected['result'] == pin['result']
    drift = inspected['drift']
    assert drift['status'] == 'changed'
    assert any('revision' in why.lower() and str(new['revision_id']) in why for why in drift['reasons'])
    assert_abstains(drift['current'])
    cite, = (c for c in inspected['result']['citations'] if c['source_id'] == old['source_id'])
    assert cite['revision_id'] == old['revision_id']
    doc = store.detail(db, cite['source_id'], cite['revision_id'])
    assert doc['body'][cite['start']:cite['end']] == cite['text'] == 'Kestrel depends on Relay.'


def test_approval_alone_causes_drift_without_changing_passage_or_revision(db, register):
    pin = receipts.pin(db, QUESTION)
    old = pin['result']
    step = old['paths'][0]['steps'][0]
    assert step['status'] == 'pending'
    store.review(db, step['claim_id'], 'approved', 'reviewer', 'pending')
    inspected = receipts.inspect(db, pin['id'])
    assert inspected['result'] == old
    drift = inspected['drift']
    assert drift['status'] == 'changed'
    assert any('pending' in r and 'approved' in r and str(step['claim_id']) in r for r in drift['reasons'])
    current = drift['current']
    assert {c['passage_id'] for c in current['citations']} == {c['passage_id'] for c in old['citations']}
    assert {p['steps'][0]['status'] for p in current['paths']} == {'approved'}
    verify_paths(db, current)


@pytest.mark.parametrize('statement', [
    "UPDATE receipts SET query = 'Revised wording' WHERE id = ?", 'DELETE FROM receipts WHERE id = ?',
])
def test_persisted_receipt_is_immutable(db, register, statement):
    pin = receipts.pin(db, QUESTION)
    with pytest.raises(sqlite3.IntegrityError, match='immutable'), db:
        db.execute(statement, (pin['id'],))
    inspected = receipts.inspect(db, pin['id'])
    for key, value in pin.items():
        assert inspected[key] == value


@pytest.mark.parametrize(('query', 'mode'), [(' ', 'graph'), ('Who owns Vesper?', 'graph'), ('Relay', 'other')])
def test_invalid_or_unsupported_pin_does_not_append(db, register, query, mode):
    with pytest.raises(ValueError):
        receipts.pin(db, query, mode=mode)
    assert receipts.list_receipts(db) == []
    with pytest.raises(KeyError):
        receipts.inspect(db, 42)


@pytest.mark.parametrize(('reply', 'status'), [
    ({'response': '{"select":[2]}'}, 'summarized'),
    ({'response': 'not JSON'}, 'invalid_output'),
    ({'response': '{"select":[42]}'}, 'invalid_output'),
    (OSError('model unavailable'), 'unavailable'),
], ids=['valid-selection', 'malformed-json', 'missing-candidate', 'offline'])
def test_optional_model_only_selects_existing_cited_paths(db, register, monkeypatch, reply, status):
    offline = search.search(db, QUESTION)
    before = deepcopy(offline)
    # Patch the transport, not generate(): exercise selection and validation without sockets.
    transport = Mock(side_effect=[{'details': {'format': 'gguf'}}, reply])
    monkeypatch.setattr(search, '_post_local', transport)
    result = search.generate(offline, 'local-test')
    assert [call.args[0] for call in transport.call_args_list] == ['/api/show', '/api/generate']
    assert offline == before and {k: v for k, v in result.items() if k != 'generation'} == before
    generation = result['generation']
    assert generation['status'] == status and generation['model'] == 'local-test'
    if status != 'summarized':
        assert generation['summary'] is None
        return
    summary = generation['summary']
    assert before['paths'][1]['explanation'] in summary and before['paths'][0]['explanation'] not in summary
    caveat = before['answer'].split('\n\n', 1)[1]
    assert caveat in summary  # choosing one path must not imply a unique owner
    assert refs(summary) and refs(summary) <= {c['ref'] for c in before['citations']}
    verify_paths(db, result)


def test_model_skips_abstention_without_contacting_transport(db, monkeypatch):
    transport = Mock(side_effect=AssertionError('no model call expected'))
    monkeypatch.setattr(search, '_post_local', transport)
    result = search.generate(search.search(db, 'Who owns Vesper?'), 'local-test')
    assert_abstains(result)
    assert result['generation']['status'] == 'skipped' and result['generation']['summary'] is None
    transport.assert_not_called()
