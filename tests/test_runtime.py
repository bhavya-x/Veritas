"""Exercise the actual CLI and production WSGI server, not Flask's test client."""
import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parents[1]


def test_waitress_serves_seeded_workbench(tmp_path):
    env = {**os.environ, 'VERITAS_DB': str(tmp_path / 'ledger.sqlite'), 'VERITAS_MODEL': ''}
    run = subprocess.run([sys.executable, '-m', 'ledger', 'seed'], cwd=ROOT, env=env,
                         check=True, capture_output=True, timeout=15)
    assert json.loads(run.stdout) == {'inserted': 12, 'skipped': 0}
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    cmd = [sys.executable, '-m', 'ledger', 'serve', '--port', str(port)]
    with subprocess.Popen(cmd, cwd=ROOT, env=env) as server:
        try:
            origin = f'http://127.0.0.1:{port}'
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline and server.poll() is None:
                try:
                    with socket.create_connection(('127.0.0.1', port), timeout=.3):
                        break
                except OSError:
                    time.sleep(.04)
            assert server.poll() is None
            client = http.client.HTTPConnection('127.0.0.1', port, timeout=4)
            try:
                client.request('GET', '/')
                page = client.getresponse()
                assert page.status == 200 and b'Evidence Ledger' in page.read()
                client.request('GET', '/api/session')
                session = client.getresponse()
                cookie = session.getheader('Set-Cookie').partition(';')[0]
                token = json.loads(session.read())['csrf']
                client.request('POST', '/api/search', json.dumps({'query':'What blocks Relay?'}),
                               {'Origin':origin, 'Cookie':cookie, 'X-Veritas-CSRF':token,
                                'Content-Type':'application/json'})
                response = client.getresponse()
                answer = json.loads(response.read())
                assert response.status == 200 and answer['paths'][0]['target'] == 'INC-042'
                cite = answer['citations'][0]
                client.request('GET', f"/api/sources/{cite['source_id']}?revision={cite['revision_id']}")
                source = json.loads(client.getresponse().read())
                assert source['body'][cite['start']:cite['end']] == cite['text']
            finally:
                client.close()
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
