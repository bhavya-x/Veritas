"""HTTP contracts via Flask's in-process client; no server or model is started."""
import sys
from io import BytesIO

import pytest

from ledger import create_app


@pytest.fixture
def app(tmp_path):
    return create_app({'TESTING': True, 'VERITAS_DB': tmp_path / 'api.sqlite', 'VERITAS_MODEL': ''})


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def auth(client):
    session = client.get('/api/session')
    assert session.status_code == 200
    return {'Origin': 'http://localhost', 'X-Veritas-CSRF': session.json['csrf']}


def document(body='Ada owns Relay.', **changes):
    return {'key': 'register', 'title': 'Local register', 'body': body, **changes}


def assert_error(response, code):
    assert response.status_code == code, response.get_data(as_text=True)
    assert response.is_json and isinstance(response.json.get('error'), str) and response.json['error']


def upload(client, auth, filename, content):
    return client.post('/api/import', headers=auth, data={
        'key': 'upload', 'title': 'Imported register', 'file': (BytesIO(content), filename),
    })


def test_session_contract_and_security_headers(client):
    session = client.get('/api/session')
    assert session.is_json and session.status_code == 200
    assert session.json['csrf'] and client.get('/api/session').json['csrf'] == session.json['csrf']
    assert session.json['model_configured'] is False
    assert session.json['pdf_supported'] is (sys.platform == 'linux')
    cookie = session.headers['Set-Cookie'].lower()
    assert 'httponly' in cookie and 'samesite=strict' in cookie
    page = client.get('/')
    assert page.status_code == 200 and page.mimetype == 'text/html'
    for response in (page, session):
        directives = {name: set(values) for name, *values in (
            d.split() for d in response.headers['Content-Security-Policy'].split(';') if d.strip())}
        for directive in ('default-src', 'base-uri', 'frame-ancestors'):
            assert directives[directive] == {"'none'"}
        for directive in ('script-src', 'connect-src', 'form-action'):
            assert directives[directive] == {"'self'"}
        assert response.headers['X-Content-Type-Options'] == 'nosniff'
        assert response.headers['X-Frame-Options'] == 'DENY'
        assert 'no-store' in response.cache_control


@pytest.mark.parametrize(('field', 'value'), [
    ('X-Veritas-CSRF', None), ('X-Veritas-CSRF', ''), ('X-Veritas-CSRF', 'different'),
    ('Origin', None), ('Origin', ''), ('Origin', 'http://localhost:9001'),
    ('Sec-Fetch-Site', 'cross-site'),
])
def test_post_requires_session_token_and_matching_origin(client, auth, field, value):
    headers = auth.copy()
    if value is None:
        headers.pop(field)
    else:
        headers[field] = value
    assert_error(client.post('/api/sources', headers=headers, json=document()), 403)
    assert client.get('/api/sources').json == {'sources': []}


def test_token_belongs_to_the_requesting_session(app, client, auth):
    other = app.test_client()
    assert_error(other.post('/api/sources', headers=auth, json=document()), 403)
    other_token = other.get('/api/session').json['csrf']
    assert other_token != auth['X-Veritas-CSRF']
    assert_error(other.post('/api/sources', headers=auth, json=document()), 403)
    assert client.post('/api/sources', headers=auth, json=document()).status_code == 201


def test_host_must_be_loopback_even_for_reads(client):
    assert_error(client.get('/healthz', base_url='http://workbench.example'), 403)
    response = client.get('/healthz', base_url='http://127.0.0.1')
    assert response.status_code == 200 and response.json == {'ok': True}


def test_expected_head_compares_revision_id_and_leaves_winner_intact(client, auth):
    def save(body, expected):
        return client.post('/api/sources', headers=auth, json=document(body, expected_head=expected))

    # Give this source a first revision ID different from its revision number.
    assert client.post('/api/sources', headers=auth, json=document(key='other')).status_code == 201
    assert_error(save('First entry.', 1), 409)
    first = save('First entry.', 0)
    assert first.status_code == 201 and first.json['number'] == 1
    sid, head = first.json['source_id'], first.json['revision_id']
    assert head != first.json['number']
    assert_error(save('Second create.', 0), 409)
    same = save('First entry.', head)
    assert same.status_code == 200 and same.json == {**first.json, 'changed': False}
    winner = save('Accepted entry.', head)
    assert winner.status_code == 201 and winner.json['number'] == 2
    audit = client.get('/api/overview').json['audit']
    assert_error(save('Stale edit.', head), 409)
    current = client.get(f'/api/sources/{sid}').json
    assert (current['body'], current['source']['current_revision']) == ('Accepted entry.', winner.json['revision_id'])
    assert len(current['revisions']) == 2
    assert client.get(f'/api/sources/{sid}?revision={head}').json['body'] == 'First entry.'
    assert client.get('/api/overview').json['audit'] == audit


def test_expected_status_and_historical_rejected_review_return_409(client, auth):
    record = client.post('/api/sources', headers=auth, json=document()).json
    detail = f"/api/sources/{record['source_id']}"
    claim, = client.get(detail).json['claims']
    route = f"/api/claims/{claim['id']}/review"

    def review(status, expected):
        return client.post(route, headers=auth, json={'status': status, 'expected_status': expected})

    first = review('rejected', 'pending')
    assert first.status_code == 200 and first.json['status'] == 'rejected'
    assert_error(review('approved', 'pending'), 409)
    assert client.get(detail).json['claims'][0]['status'] == 'rejected'
    updated = client.post('/api/sources', headers=auth, json=document('Bea owns Relay.', expected_head=record['revision_id']))
    assert updated.status_code == 201
    audit = client.get('/api/overview').json['audit']
    assert_error(review('approved', 'rejected'), 409)
    assert client.get(f"{detail}?revision={record['revision_id']}").json['claims'][0]['status'] == 'rejected'
    assert client.get(detail).json['claims'][0]['status'] == 'pending'
    assert client.get('/api/overview').json['audit'] == audit


def test_search_pin_list_and_inspect_json_formats(client, auth):
    source = client.post('/api/sources', headers=auth, json=document()).json
    query = {'query': 'Who owns Relay?', 'mode': 'graph'}
    answer = client.post('/api/search', headers=auth, json=query)
    assert answer.status_code == 200 and answer.is_json
    assert answer.json['query'] == query['query'] and answer.json['abstained'] is False
    assert [c['revision_id'] for c in answer.json['citations']] == [source['revision_id']]
    response = client.post('/api/receipts', headers=auth, json=query)
    assert response.status_code == 201 and response.is_json
    pin = response.json
    assert pin['result'] == answer.json
    metadata = {k: pin[k] for k in ('id', 'query', 'mode', 'created_at')}
    assert client.get('/api/receipts').json == {'receipts': [metadata]}
    read = client.get(f"/api/receipts/{pin['id']}")
    assert read.status_code == 200 and read.json == {
        **pin, 'drift': {'status': 'unchanged', 'reasons': [], 'current': answer.json}}
    # Pinning takes a query, not a caller-composed result.
    assert_error(client.post('/api/receipts', headers=auth, json={**query, 'result': {}}), 400)
    assert client.get('/api/receipts').json == {'receipts': [metadata]}


@pytest.mark.parametrize(('url', 'payload', 'code'), [
    ('/api/sources', [], 400), ('/api/sources', {'title': 'Missing fields'}, 400),
    ('/api/sources', document(' '), 400), ('/api/sources', document(expected_head='first'), 400),
    ('/api/sources', document(title='t' * 257), 413),
    ('/api/search', {'query': ' ', 'mode': 'graph'}, 400),
    ('/api/search', {'query': 'Relay', 'mode': 'unknown'}, 400),
    ('/api/search', {'query': 'Relay', 'generate': 'yes'}, 400),
    ('/api/receipts', {'query': 'Who owns Unknown?'}, 400),
    ('/api/claims/1/review', {'status': 'approved', 'expected_status': 'new'}, 400),
    ('/api/claims/1/review', {'status': 'approved'}, 404),
])
def test_json_errors_do_not_create_records(client, auth, url, payload, code):
    assert_error(client.post(url, headers=auth, json=payload), code)
    assert client.get('/api/sources').json['sources'] == []
    assert client.get('/api/receipts').json['receipts'] == []


@pytest.mark.parametrize(('url', 'code'), [
    ('/api/sources/42', 404), ('/api/receipts/42', 404), ('/api/sources/1?revision=none', 400),
    ('/api/impact?entity=Relay&depth=9', 400), ('/api/impact', 400),
])
def test_get_errors_have_json_envelope(client, url, code):
    assert_error(client.get(url), code)


def test_media_types_and_incomplete_forms(client, auth):
    assert_error(client.post('/api/sources', headers=auth, data='ordinary text', content_type='text/plain'), 415)
    assert_error(client.post('/api/import', headers=auth, json=document()), 415)
    assert_error(client.post('/api/import', headers=auth, content_type='multipart/form-data',
                             data={'key': 'a', 'title': 'No file'}), 400)
    assert client.get('/api/sources').json == {'sources': []}


@pytest.mark.parametrize(('filename', 'content', 'expected'), [
    ('register.txt', 'Café 🚆\n\nAda owns Relay.'.encode(), 'Café 🚆\n\nAda owns Relay.'),
    ('register.md', '# Résumé\n\nAda owns Relay.'.encode('utf-8-sig'), '# Résumé\n\nAda owns Relay.'),
    ('register.eml', ('From: clerk@example.org\r\nSubject: Duty notice\r\n'
                      'Content-Type: text/plain; charset=utf-8\r\nContent-Transfer-Encoding: 8bit\r\n'
                      '\r\nAda owns Relay.\r\n\r\nRésumé.').encode(), 'Ada owns Relay.\r\n\r\nRésumé.'),
])
def test_upload_text_and_single_part_email(client, auth, filename, content, expected):
    response = upload(client, auth, filename, content)
    assert response.status_code == 201, response.json
    doc = client.get(f"/api/sources/{response.json['source_id']}").json
    assert doc['body'] == expected
    assert [(c['subject'], c['predicate'], c['object']) for c in doc['claims']] == [('Ada', 'OWNS', 'Relay')]
    same = upload(client, auth, filename, content)
    assert same.status_code == 200 and same.json['changed'] is False


@pytest.mark.parametrize(('filename', 'content', 'code'), [
    ('register.csv', b'name,value\nRelay,1\n', 415), ('empty.txt', b'   ', 400),
    ('legacy.txt', 'Résumé'.encode('latin1'), 400),
    ('empty.eml', b'Subject: Missing body', 400),
    ('rich.eml', b'Content-Type: text/html\r\n\r\n<p>Ordinary note.</p>', 415),
])
def test_upload_format_errors(client, auth, filename, content, code):
    assert_error(upload(client, auth, filename, content), code)
    assert client.get('/api/sources').json == {'sources': []}


def single_page_pdf():
    """A plain PDF with a standard Helvetica text object and a real cross-reference table."""
    stream = b'BT /F1 12 Tf 72 720 Td (Ada owns Relay.) Tj ET\n'
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
               b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] '
               b'/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
               b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
               b'<< /Length %d >>\nstream\n' % len(stream) + stream + b'endstream']
    data = bytearray(b'%PDF-1.4\n')
    offsets = []
    for n, obj in enumerate(objects, 1):
        offsets.append(len(data))
        data.extend(b'%d 0 obj\n' % n + obj + b'\nendobj\n')
    xref = len(data)
    size = len(objects) + 1
    data.extend(b'xref\n0 %d\n0000000000 65535 f \n' % size)
    for offset in offsets:
        data.extend(b'%010d 00000 n \n' % offset)
    data.extend(b'trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n' % (size, xref))
    return bytes(data)


@pytest.mark.skipif(sys.platform != 'linux', reason='PDF extraction requires the Linux worker')
def test_linux_imports_text_from_a_real_pdf(client, auth):
    response = upload(client, auth, 'register.pdf', single_page_pdf())
    assert response.status_code == 201, response.json
    doc = client.get(f"/api/sources/{response.json['source_id']}").json
    assert doc['body'].strip() == 'Ada owns Relay.'
    assert [(c['subject'], c['predicate'], c['object']) for c in doc['claims']] == [('Ada', 'OWNS', 'Relay')]


@pytest.mark.skipif(sys.platform == 'linux', reason='Linux supports local PDF extraction')
def test_non_linux_declines_pdf_import(client, auth):
    assert_error(upload(client, auth, 'register.pdf', single_page_pdf()), 415)
    assert client.get('/api/sources').json == {'sources': []}
