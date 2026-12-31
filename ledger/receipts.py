"""Pin offline search answers and compare their evidence with a fresh search."""

import json
import re
import sqlite3

from . import search, store


_MAX_RESULT_BYTES = 256 * 1024  # Compact UTF-8 JSON, including full cited text.
_FIELDS = ('id', 'query', 'mode', 'created_at')
_COLUMNS = ', '.join(_FIELDS)


def init_db(conn: sqlite3.Connection) -> None:
    """Create the append-only receipts table without committing caller-owned work."""
    with store._transaction(conn, write=True):
        conn.execute(f"""CREATE TABLE IF NOT EXISTS receipts (
            id INTEGER PRIMARY KEY CHECK (id > 0),
            query TEXT NOT NULL CHECK (length(query) BETWEEN 1 AND 2048),
            mode TEXT NOT NULL CHECK (mode IN ('graph', 'lexical')),
            created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            result_json TEXT NOT NULL CHECK (
                length(CAST(result_json AS BLOB)) BETWEEN 1 AND {_MAX_RESULT_BYTES})
        )""")
        for event in ('UPDATE', 'DELETE'):
            conn.execute(f"""CREATE TRIGGER IF NOT EXISTS protect_receipts_{event}
                BEFORE {event} ON receipts BEGIN
                    SELECT RAISE(ABORT, 'immutable receipt');
                END""")
        # SQLite's REPLACE need not fire DELETE triggers. Protect existing IDs
        # even on a connection with recursive_triggers turned off (the default).
        conn.execute("""CREATE TRIGGER IF NOT EXISTS protect_receipts_replace
            BEFORE INSERT ON receipts WHEN EXISTS (SELECT 1 FROM receipts WHERE id = NEW.id)
            BEGIN SELECT RAISE(ABORT, 'immutable receipt'); END""")


def pin(conn: sqlite3.Connection, query: str, mode: str = 'graph') -> dict:
    """Append a fresh offline answer; never accept a client-provided result."""
    if not isinstance(query, str) or not 1 <= len(query) <= 2048 or not query.strip() or '\0' in query:
        raise ValueError('query must contain nonempty text without NUL, at most 2048 characters')
    if mode not in ('graph', 'lexical'):
        raise ValueError('mode must be graph or lexical')
    with store._transaction(conn, write=True):
        result = search.search(conn, query, mode=mode)
        if result['abstained'] or not result['citations'] or not result['answer'].strip():
            raise ValueError('cannot pin an answer without evidence')
        payload = json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
        if len(payload.encode('utf-8')) > _MAX_RESULT_BYTES:
            raise ValueError(f'receipt result exceeds {_MAX_RESULT_BYTES} bytes')
        receipt_id = conn.execute(
            'INSERT INTO receipts (query, mode, result_json) VALUES (?, ?, ?)',
            (query, mode, payload)).lastrowid
        created_at = conn.execute('SELECT created_at FROM receipts WHERE id = ?',
                                  (receipt_id,)).fetchone()[0]
        return dict(id=receipt_id, query=query, mode=mode, created_at=created_at, result=result)


def list_receipts(conn: sqlite3.Connection) -> list[dict]:
    """List metadata only, breaking timestamp ties with the newest ID first."""
    rows = conn.execute(f'SELECT {_COLUMNS} FROM receipts ORDER BY created_at DESC, id DESC')
    return [dict(zip(_FIELDS, row)) for row in rows]


def _paths(result):
    # Path rank and E labels can move. Direction and hop order within each
    # path matter, including when several paths reuse the same cited passage.
    return {tuple((s['claim_id'], s['direction']) for s in path['steps'])
            for path in result['paths']}


def _caveats(result):
    # Graph search can warn about competing owners beyond its citation limit.
    # The warning can change even when every displayed path stays the same.
    notes = result['answer'].partition('\n\n')[2] if result['paths'] else ''
    return {re.sub(r' \[E\d+\]', '', line) for line in notes.splitlines()}


def _drift_reasons(conn, original, current):
    reasons = []
    revisions = {(c['source_id'], c['revision_id']) for c in original['citations']}
    for source_id, revision_id in sorted(revisions):
        head, = conn.execute('SELECT current_revision FROM sources WHERE id = ?',
                             (source_id,)).fetchone()
        if head != revision_id:
            reasons.append(f'Source {source_id} advanced from revision {revision_id} to {head}.')

    # Read pinned claims by ID, even if rejection, reranking or a new head
    # means that a claim no longer appears anywhere in the current answer.
    statuses = {s['claim_id']: s['status'] for p in original['paths'] for s in p['steps']}
    for claim_id, pinned_status in sorted(statuses.items()):
        status, = conn.execute('SELECT status FROM claims WHERE id = ?', (claim_id,)).fetchone()
        if status != pinned_status:
            reasons.append(f'Claim {claim_id} status changed from {pinned_status} to {status}.')

    old_ids = {c['passage_id'] for c in original['citations']}
    new_ids = {c['passage_id'] for c in current['citations']}
    old_paths, new_paths = _paths(original), _paths(current)
    for action, passages, paths in (('gained', new_ids - old_ids, new_paths - old_paths),
                                    ('lost', old_ids - new_ids, old_paths - new_paths)):
        if passages:
            reasons.append(f'Cited passages {action}: {", ".join(map(str, sorted(passages)))}.')
        for path in sorted(paths):
            steps = ' then '.join(f'{direction} claim {cid}' for cid, direction in path)
            reasons.append(f'Evidence path {action}: {steps}.')
    if _caveats(original) != _caveats(current):
        reasons.append('The ownership qualification changed.')
    return reasons


def inspect(conn: sqlite3.Connection, receipt_id: int) -> dict:
    """Return the pinned result and drift against one consistent database snapshot."""
    store._id(receipt_id, 'receipt_id')
    with store._transaction(conn):
        row = conn.execute(f'SELECT {_COLUMNS}, result_json FROM receipts WHERE id = ?',
                           (receipt_id,)).fetchone()
        if row is None:
            raise KeyError(f'unknown receipt: {receipt_id}')
        receipt = dict(zip(_FIELDS, row[:4]))
        original = json.loads(row[4])
        current = search.search(conn, receipt['query'], mode=receipt['mode'])
        reasons = _drift_reasons(conn, original, current)
        return dict(receipt, result=original, drift=dict(
            status='changed' if reasons else 'unchanged', reasons=reasons, current=current))
