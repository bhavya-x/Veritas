"""SQLite storage for immutable document revisions and reviewable evidence."""

from __future__ import annotations

import hashlib
import os
import sqlite3
from collections import deque
from contextlib import contextmanager

from .extraction import extract, paragraphs


class _Connection(sqlite3.Connection):
    def __enter__(self):
        # sqlite3 normally delays BEGIN until DML. An explicit context must also
        # own transactions started by our ingestion, schema and review helpers.
        if not self.in_transaction:
            self.execute("BEGIN")
        return super().__enter__()


def connect(path) -> sqlite3.Connection:
    """Open a row-oriented connection with foreign keys and a 5s busy timeout."""
    if not isinstance(path, (str, os.PathLike)):
        raise ValueError("path must be a filename or :memory:")
    filename = os.fspath(path)
    if not isinstance(filename, str) or not filename.strip() or '\0' in filename:
        raise ValueError("path must be a nonempty filename without NUL")
    conn = sqlite3.connect(filename, timeout=5.0, factory=_Connection)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def _transaction(conn, *, write=False):
    """Commit standalone work, but never commit or roll back a caller's work."""
    nested = conn.in_transaction
    if nested:
        conn.execute("SAVEPOINT ledger_operation")
    else:
        conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
    try:
        yield
        if nested:
            conn.execute("RELEASE ledger_operation")
        else:
            conn.commit()
    except BaseException:
        if conn.in_transaction:
            if nested:
                conn.execute("ROLLBACK TO ledger_operation")
                conn.execute("RELEASE ledger_operation")
            else:
                conn.rollback()
        raise


_NOW = "(strftime('%Y-%m-%dT%H:%M:%fZ','now'))"
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS sources (
        id INTEGER PRIMARY KEY,
        source_key TEXT NOT NULL UNIQUE,
        title TEXT NOT NULL,
        current_revision INTEGER,
        FOREIGN KEY(id, current_revision) REFERENCES revisions(source_id, id)
    )""",
    f"""CREATE TABLE IF NOT EXISTS revisions (
        id INTEGER PRIMARY KEY,
        source_id INTEGER NOT NULL REFERENCES sources(id),
        number INTEGER NOT NULL CHECK(number > 0),
        title TEXT NOT NULL,
        body TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        actor TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT {_NOW},
        UNIQUE(source_id, number), UNIQUE(source_id, id)
    )""",
    """CREATE TABLE IF NOT EXISTS passages (
        id INTEGER PRIMARY KEY,
        revision_id INTEGER NOT NULL REFERENCES revisions(id),
        ordinal INTEGER NOT NULL CHECK(ordinal > 0),
        start INTEGER NOT NULL CHECK(start >= 0),
        end INTEGER NOT NULL CHECK(end > start),
        text TEXT NOT NULL CHECK(length(text) = end - start),
        UNIQUE(revision_id, ordinal)
    )""",
    "CREATE VIRTUAL TABLE IF NOT EXISTS passage_fts USING fts5(text)",
    """CREATE TRIGGER IF NOT EXISTS index_passage AFTER INSERT ON passages BEGIN
        INSERT INTO passage_fts(rowid, text) VALUES (new.id, new.text);
    END""",
    """CREATE TABLE IF NOT EXISTS claims (
        id INTEGER PRIMARY KEY,
        passage_id INTEGER NOT NULL REFERENCES passages(id),
        subject TEXT NOT NULL,
        predicate TEXT NOT NULL CHECK(predicate IN
            ('DEPENDS_ON','OWNS','BLOCKS','USES','AFFECTS','REPLACES')),
        object TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending'
            CHECK(status IN ('pending','approved','rejected')),
        UNIQUE(passage_id, subject, predicate, object)
    )""",
    """CREATE INDEX IF NOT EXISTS claim_by_object ON claims
        (object COLLATE NOCASE, predicate) WHERE status != 'rejected'""",
    """CREATE INDEX IF NOT EXISTS claim_by_subject ON claims
        (subject COLLATE NOCASE, predicate) WHERE status != 'rejected'""",
    f"""CREATE TABLE IF NOT EXISTS audit (
        id INTEGER PRIMARY KEY,
        action TEXT NOT NULL CHECK(action IN ('ingest','review')),
        actor TEXT NOT NULL,
        source_id INTEGER NOT NULL REFERENCES sources(id),
        revision_id INTEGER NOT NULL REFERENCES revisions(id),
        claim_id INTEGER REFERENCES claims(id),
        old_status TEXT, new_status TEXT,
        created_at TEXT NOT NULL DEFAULT {_NOW}
    )""",
)


def init_db(conn):
    """Idempotently create the ledger, FTS index, and immutability guards."""
    with _transaction(conn, write=True):
        for statement in _SCHEMA:
            conn.execute(statement)
        for table in ('revisions', 'passages', 'claims', 'audit'):
            for event in ('UPDATE', 'DELETE'):
                guard = event
                if table == 'claims' and event == 'UPDATE':
                    guard += ' OF id, passage_id, subject, predicate, object'
                conn.execute(f"""CREATE TRIGGER IF NOT EXISTS protect_{table}_{event}
                    BEFORE {guard} ON {table} BEGIN
                      SELECT RAISE(ABORT, 'immutable ledger record');
                    END""")


def _text(value, name):
    if not isinstance(value, str) or not value.strip() or '\0' in value:
        raise ValueError(f"{name} must be nonempty text without NUL")
    return value.strip()


def _id(value, name):
    if type(value) is not int or not 1 <= value <= 2**63 - 1:
        raise ValueError(f"{name} must be a positive SQLite integer")
    return value


def _rows(conn, sql, params=()):
    return [dict(row) for row in conn.execute(sql, params)]


def ingest(conn, source_key, title, body, actor) -> dict:
    """Publish a new revision atomically, unless its raw body matches the head."""
    source_key = _text(source_key, 'source_key')
    title = _text(title, 'title')
    actor = _text(actor, 'actor')
    _text(body, 'body')  # Preserve the untrimmed body for hashing and citations.
    fingerprint = hashlib.sha256(body.encode('utf-8')).hexdigest()
    with _transaction(conn, write=True):
        # Write before reading the head to serialize concurrent ingests of a key.
        conn.execute("""INSERT INTO sources(source_key, title) VALUES (?, ?)
                        ON CONFLICT(source_key) DO NOTHING""", (source_key, title))
        head = conn.execute("""SELECT s.id, s.current_revision, r.number, r.fingerprint
            FROM sources s LEFT JOIN revisions r ON r.id = s.current_revision
            WHERE s.source_key = ?""", (source_key,)).fetchone()
        source_id = head['id']
        if head['fingerprint'] == fingerprint:
            return dict(source_id=source_id, revision_id=head['current_revision'],
                        number=head['number'], changed=False)
        number = (head['number'] or 0) + 1
        revision_id = conn.execute("""INSERT INTO revisions
            (source_id, number, title, body, fingerprint, actor) VALUES (?, ?, ?, ?, ?, ?)""",
            (source_id, number, title, body, fingerprint, actor)).lastrowid
        for ordinal, (start, end, text) in enumerate(paragraphs(body), start=1):
            passage_id = conn.execute("""INSERT INTO passages
                (revision_id, ordinal, start, end, text) VALUES (?, ?, ?, ?, ?)""",
                (revision_id, ordinal, start, end, text)).lastrowid
            conn.executemany("""INSERT INTO claims (passage_id, subject, predicate, object)
                VALUES (?, ?, ?, ?)""", ((passage_id, *fact) for fact in extract(text)))
        conn.execute("UPDATE sources SET title = ?, current_revision = ? WHERE id = ?",
                     (title, revision_id, source_id))
        conn.execute("""INSERT INTO audit (action, actor, source_id, revision_id)
            VALUES ('ingest', ?, ?, ?)""", (actor, source_id, revision_id))
        return dict(source_id=source_id, revision_id=revision_id, number=number, changed=True)


_SOURCE = """SELECT s.id, s.source_key, s.title, s.current_revision, r.number,
    r.created_at AS updated_at FROM sources s JOIN revisions r ON r.id = s.current_revision"""
_RECENT = _SOURCE + ' ORDER BY s.current_revision DESC'
_REVISION_FIELDS = 'id, source_id, number, title, fingerprint, actor, created_at'
_CLAIM_FIELDS = 'c.id, c.passage_id, c.subject, c.predicate, c.object, c.status'


def sources(conn) -> list:
    """Return source heads, most recently revised first."""
    return _rows(conn, _RECENT)


def _facts(triples):
    return [dict(subject=s, predicate=p, object=o) for s, p, o in sorted(triples)]


def detail(conn, source_id, revision_id=None) -> dict:
    """Return a revision and its extraction delta against its own predecessor."""
    source_id = _id(source_id, 'source_id')
    if revision_id is not None:
        _id(revision_id, 'revision_id')
    with _transaction(conn):
        source = conn.execute(_SOURCE + ' WHERE s.id = ?', (source_id,)).fetchone()
        if source is None:
            raise KeyError(f'unknown source: {source_id}')
        if revision_id is None:
            revision_id = source['current_revision']
        revisions = _rows(conn, f"""SELECT {_REVISION_FIELDS} FROM revisions
            WHERE source_id = ? ORDER BY number DESC""", (source_id,))
        revision = next((r for r in revisions if r['id'] == revision_id), None)
        if revision is None:
            raise KeyError(f'revision {revision_id} does not belong to source {source_id}')
        body = conn.execute('SELECT body FROM revisions WHERE id = ?', (revision_id,)).fetchone()[0]
        passages = _rows(conn, """SELECT id, revision_id, ordinal, start, end, text FROM passages
            WHERE revision_id = ? ORDER BY ordinal""", (revision_id,))
        claims = _rows(conn, f"""SELECT {_CLAIM_FIELDS} FROM claims c
            JOIN passages p ON p.id = c.passage_id WHERE p.revision_id = ?
            ORDER BY p.ordinal, c.id""", (revision_id,))
        current = {(c['subject'], c['predicate'], c['object']) for c in claims}
        previous = {tuple(r) for r in conn.execute("""SELECT c.subject, c.predicate, c.object
            FROM revisions r JOIN passages p ON p.revision_id = r.id
            JOIN claims c ON c.passage_id = p.id WHERE r.source_id = ? AND r.number = ?""",
            (source_id, revision['number'] - 1))}
        return dict(source=dict(source), revisions=revisions, revision=revision, body=body,
                    passages=passages, claims=claims,
                    delta=dict(added=_facts(current - previous), removed=_facts(previous - current)))


class StaleReview(ValueError):
    """The source changed or another decision was recorded before this review."""


def review(conn, claim_id, status, actor, expected_status=None) -> dict:
    """Review a current claim; check any optimistic precondition under the write lock."""
    claim_id = _id(claim_id, 'claim_id')
    if status not in ('approved', 'rejected'):
        raise ValueError("status must be 'approved' or 'rejected'")
    actor = _text(actor, 'actor')
    with _transaction(conn, write=True):
        row = conn.execute('''SELECT c.status, p.revision_id, s.current_revision
            FROM claims c JOIN passages p ON p.id=c.passage_id
            JOIN revisions r ON r.id=p.revision_id JOIN sources s ON s.id=r.source_id
            WHERE c.id=?''', (claim_id,)).fetchone()
        if row is None:
            raise KeyError(f'unknown claim: {claim_id}')
        if (row['revision_id'] != row['current_revision']
                or expected_status is not None and expected_status != row['status']):
            raise StaleReview('The claim has changed. Reopen the current source before reviewing it.')
        # Link the review event to the same revision as the cited claim.
        event = conn.execute("""INSERT INTO audit
            (action, actor, source_id, revision_id, claim_id, old_status, new_status)
            SELECT 'review', ?, r.source_id, r.id, c.id, c.status, ?
            FROM claims c JOIN passages p ON p.id = c.passage_id
            JOIN revisions r ON r.id = p.revision_id WHERE c.id = ? AND c.status != ?""",
            (actor, status, claim_id, status))
        changed = event.rowcount > 0
        if changed:
            conn.execute('UPDATE claims SET status = ? WHERE id = ?', (status, claim_id))
        claim = conn.execute(f"""SELECT {_CLAIM_FIELDS}, r.source_id, r.id AS revision_id
            FROM claims c JOIN passages p ON p.id = c.passage_id
            JOIN revisions r ON r.id = p.revision_id WHERE c.id = ?""", (claim_id,)).fetchone()
        if claim is None:
            raise KeyError(f'unknown claim: {claim_id}')
        return dict(claim, changed=changed)


# These joins are the temporal boundary for graph queries: historical passages
# remain searchable by ID, but their facts cannot contribute to live answers.
_EVIDENCE = """SELECT c.subject, c.predicate, c.object, c.id AS claim_id, c.status,
    p.id AS passage_id, p.ordinal, p.start, p.end, p.text, r.id AS revision_id,
    r.number, s.id AS source_id, s.source_key, s.title
    FROM claims c JOIN passages p ON p.id = c.passage_id
    JOIN revisions r ON r.id = p.revision_id
    JOIN sources s ON s.id = r.source_id AND s.current_revision = r.id
    WHERE c.status != 'rejected'"""

# Match SQLite's built-in NOCASE exactly, including for non-ASCII identifiers.
_ASCII_LOWER = str.maketrans('ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz')


def _key(name):
    return name.translate(_ASCII_LOWER)


def _conflicts(conn):
    sql = f"""WITH owners AS ({_EVIDENCE} AND c.predicate = 'OWNS'),
        contested AS (SELECT object FROM owners GROUP BY object COLLATE NOCASE
            HAVING count(DISTINCT subject COLLATE NOCASE) > 1)
        SELECT o.* FROM owners o JOIN contested t ON t.object = o.object COLLATE NOCASE
        ORDER BY o.object COLLATE NOCASE, o.subject COLLATE NOCASE, o.claim_id"""
    groups = {}
    for row in conn.execute(sql):
        obj, subject = row['object'], row['subject']
        owners, claims = groups.setdefault(_key(obj), ({}, []))
        owners.setdefault(_key(subject), subject)
        claims.append(dict(row))
    return [dict(object=claims[0]['object'], predicate='OWNS', owners=list(owners.values()),
                 claims=claims) for owners, claims in groups.values()]


def overview(conn) -> dict:
    """Summarize current revisions, live ownership conflicts, and recent activity."""
    with _transaction(conn):
        conflicts = _conflicts(conn)
        counts = dict(conn.execute("""SELECT (SELECT count(*) FROM sources) AS sources,
            count(DISTINCT p.id) AS passages, count(c.id) AS claims,
            count(CASE WHEN c.status = 'pending' THEN 1 END) AS pending
            FROM sources s JOIN passages p ON p.revision_id = s.current_revision
            LEFT JOIN claims c ON c.passage_id = p.id""").fetchone())
        counts['conflicts'] = len(conflicts)
        audit = _rows(conn, """SELECT id, action, actor, source_id, revision_id, claim_id,
            old_status, new_status, created_at FROM audit ORDER BY id DESC LIMIT 50""")
        return dict(counts=counts, recent_sources=_rows(conn, _RECENT + ' LIMIT 10'),
                    conflicts=conflicts, audit=audit)


def _downstream(conn, entity):
    """Group equivalent directed edges while retaining every supporting passage."""
    sql = _EVIDENCE + """ AND ((c.predicate = 'DEPENDS_ON' AND c.object = ? COLLATE NOCASE)
        OR (c.predicate IN ('BLOCKS', 'AFFECTS') AND c.subject = ? COLLATE NOCASE))
        ORDER BY c.id"""
    edges = {}
    for row in conn.execute(sql, (entity, entity)):
        subject, predicate, obj = row['subject'], row['predicate'], row['object']
        target = subject if predicate == 'DEPENDS_ON' else obj
        key = (_key(target), predicate)
        if key not in edges:
            edges[key] = {'from': entity, 'to': target, 'subject': subject,
                          'predicate': predicate, 'object': obj, 'evidence': []}
        edges[key]['evidence'].append({k: row[k] for k in row.keys()
                                      if k not in ('subject', 'predicate', 'object')})
    return [edges[key] for key in sorted(edges)]


def impact(conn, entity, depth=2) -> dict:
    """Return one shortest evidenced downstream path per entity, up to 8 hops."""
    entity = _text(entity, 'entity')
    if type(depth) is not int or not 0 <= depth <= 8:
        raise ValueError('depth must be an integer from 0 to 8')
    paths = []
    seen = {_key(entity)}
    queue = deque([(entity, [])])
    with _transaction(conn):
        while queue:
            node, prefix = queue.popleft()
            if len(prefix) == depth:
                continue
            for step in _downstream(conn, node):
                target = step['to']
                key = _key(target)
                if key in seen:
                    continue
                seen.add(key)
                steps = [*prefix, step]
                paths.append(dict(entity=target, depth=len(steps), steps=steps))
                queue.append((target, steps))
    return dict(entity=entity, depth=depth, impacted=[p['entity'] for p in paths], paths=paths)
