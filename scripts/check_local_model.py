"""Smoke-check *synthetic* evidence against an installed Ollama model; no model pulls.

Run from the worktree with .venv/bin/python scripts/check_local_model.py.
--temporary-daemon starts an ephemeral loopback daemon only if the port is unused.
The check always releases the process it started. An existing daemon is left alone.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ledger import search, store


def listening() -> bool:
    with socket.socket() as sock:
        sock.settimeout(.25)
        return sock.connect_ex(('127.0.0.1', 11434)) == 0


def main() -> int:
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument('--model', default='llama3.2:3b')
    args.add_argument('--temporary-daemon', action='store_true')
    options = args.parse_args()
    daemon = None
    try:
        if options.temporary_daemon and not listening():
            daemon = subprocess.Popen(['ollama', 'serve'], stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, env={**os.environ, 'OLLAMA_HOST': '127.0.0.1:11434', 'OLLAMA_NO_CLOUD': '1'})
            for _ in range(50):
                if daemon.poll() is not None:
                    raise RuntimeError('Temporary Ollama daemon did not start.')
                if listening():
                    break
                time.sleep(.1)
        with closing(store.connect(':memory:')) as conn:
            store.init_db(conn)
            store.ingest(conn, 'fixture', 'Synthetic local check', 'Tern depends on Beacon.\n\nMira Chen owns Beacon.', 'smoke')
            result = search.search(conn, 'Who owns the dependency of Tern?')
        start = time.perf_counter()
        augmented = search.generate(result, options.model)
        selection = augmented['generation']
        print(json.dumps({'model': selection['model'], 'status': selection['status'],
            'detail': selection['detail'], 'summary': selection['summary'],
            'elapsed_seconds': round(time.perf_counter()-start, 3)}, indent=2))
        return 0 if (selection['status'] == 'summarized' and result['paths'] and
                     result['paths'][0]['explanation'] in selection['summary']) else 1
    finally:
        if daemon is not None:
            daemon.terminate()
            try:
                daemon.wait(timeout=5)
            except subprocess.TimeoutExpired:
                daemon.kill()
                daemon.wait()


if __name__ == '__main__':
    raise SystemExit(main())
