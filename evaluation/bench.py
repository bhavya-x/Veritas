"""Paired passage retrieval on the fixed, seed-only Ledger corpus. Run from the worktree:

    .venv/bin/python evaluation/bench.py

Only evaluation/readings.json persists. No server, generation, reviews or network.
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # Do not create caches in the worktree.

import argparse
import hashlib
import json
import math
import platform
import random
import sqlite3
import statistics
import tempfile
from collections import Counter
from contextlib import closing
from pathlib import Path
from time import perf_counter_ns

EVAL = Path(__file__).resolve().parent
ROOT = EVAL.parent
sys.path.insert(0, str(ROOT))

from ledger.__main__ import _seed
from ledger.search import search

K = 3
MODES = ('lexical', 'graph')
KINDS = ('one_hop', 'two_hop', 'prose', 'negative')
FIXTURE = ROOT / 'fixtures/corpus.json'
QUESTIONS = EVAL / 'questions.json'
# Frozen before running either retrieval condition. Do not refit labels to the output.
FIXTURE_SHA = 'eb8745c7c88ebfb6310a31cae5178eae0f569d6876cb33b070a01798e530fdd8'
QUESTIONS_SHA = 'f620d1073219ec18dc9eb20d38df556581d14984336085e5bf06df9e4a471831'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def frozen(path, expected):
    data = path.read_bytes()
    require(digest(data) == expected, f'Frozen input digest mismatch: {path.name}')
    return json.loads(data)


def load_inputs():
    corpus = frozen(FIXTURE, FIXTURE_SHA)
    spec = frozen(QUESTIONS, QUESTIONS_SHA)
    require(spec['k'] == K, 'Wrong cutoff in question set')
    docs = {d['key']: d for d in corpus}
    require(len(docs) == len(corpus), 'Duplicate fixture source key')
    # This fixture uses a single empty line between paragraphs. Do not use the
    # application's splitter to build the offsets against which it is checked.
    spans = {}
    for key, doc in docs.items():
        start = 0
        for ordinal, text in enumerate(doc['body'].split('\n\n'), 1):
            require(text and text == text.strip(), 'Unexpected fixture paragraph format')
            end = start + len(text)
            spans[key, ordinal] = (start, end, text)
            start = end + 2
    qs = spec['questions']
    require(len({q['id'] for q in qs}) == len(qs), 'Duplicate question ID')
    require(len({q['query'] for q in qs}) == len(qs), 'Duplicate query')
    for q in qs:
        require(q['kind'] in KINDS and bool(q['gold']) == (q['kind'] != 'negative'), 'Invalid label')
        for group in q['gold']:
            ids = {tuple(g) for g in group}
            require(0 < len(group) == len(ids) <= K and ids <= spans.keys(), f"Invalid gold for {q['id']}")
            if q['kind'] == 'two_hop':
                require(len({key for key, _ in ids}) >= 2, 'Two-hop gold must cross sources')
        # Equal-size alternatives make both the macro and passage-count denominators unambiguous.
        require(len({len(g) for g in q['gold']}) <= 1, 'Unequal-size gold alternatives')
    return docs, spans, qs


def passage_catalog(conn, docs, spans):
    sql = '''SELECT p.id AS pid, p.ordinal, p.start, p.end, p.text,
                    s.id AS sid, s.source_key AS key, r.id AS rid, r.number, r.body, r.actor
             FROM sources s JOIN revisions r ON r.id = s.current_revision AND r.source_id = s.id
             JOIN passages p ON p.revision_id = r.id'''
    by_id, seen = {}, set()
    for r in conn.execute(sql):
        pid = (r['key'], r['ordinal'])
        require(pid in spans and pid not in seen, 'Unexpected or duplicate seeded passage')
        require(r['number'] == 1 and r['actor'] == 'seed' and r['body'] == docs[r['key']]['body'],
                'Seed does not match the frozen revision')
        require((r['start'], r['end'], r['text']) == spans[pid], 'Seeded passage differs from fixture')
        by_id[r['pid']] = (r['sid'], r['rid'], pid)
        seen.add(pid)
    require(seen == spans.keys(), 'Missing fixture passage in database')
    statuses = dict(conn.execute('SELECT status, count(*) FROM claims GROUP BY status'))
    require(set(statuses) == {'pending'}, 'Expected only seed-created pending claims')
    return by_id, statuses


def call(conn, q, mode):
    start = perf_counter_ns()
    try:
        result = search(conn, q['query'], mode=mode, limit=K)
    except Exception as exc:
        elapsed = perf_counter_ns() - start
        return None, type(exc).__name__, elapsed
    elapsed = perf_counter_ns() - start
    return result, None, elapsed


def decode(result, error, catalog, docs, spans):
    if error is not None:
        return {'passages': [], 'abstained': None, 'error': error}, 0
    cites = result['citations']
    abstained = result['abstained']
    require(type(abstained) is bool and abstained == (not cites), 'Inconsistent abstention flag')
    require(len(cites) <= K, 'Citation budget exceeded')
    pids = []
    for c in cites:
        sid, rid, pid = catalog[c['passage_id']]
        key, ordinal = pid
        require((c['source_id'], c['revision_id'], c['number'], c['ordinal']) == (sid, rid, 1, ordinal),
                'Returned citation identity is inconsistent')
        start, end, text = spans[pid]
        body = docs[key]['body']
        require((c['start'], c['end'], c['text']) == (start, end, text)
                and 0 <= c['start'] < c['end'] <= len(body)
                and body[c['start']:c['end']] == c['text'], 'Returned offsets do not round-trip')
        pids.append(pid)
    require(len(set(pids)) == len(pids), 'Duplicate citation identity')
    return {'passages': pids, 'abstained': abstained}, len(cites)


def collect(conn, qs, rounds, seed, catalog, docs, spans):
    rng = random.Random(seed)
    pairs = {q['id']: {} for q in qs}
    offset_checks = Counter()
    for r in range(-1, rounds):  # -1: one untimed-in-summary warm-up pair per question
        order = list(range(len(qs)))
        rng.shuffle(order)
        for i in order:
            q = qs[i]
            pair = pairs[q['id']]
            for mode in (MODES if (i + r) % 2 == 0 else MODES[::-1]):
                result, error, ns = call(conn, q, mode)
                state, count = decode(result, error, catalog, docs, spans)
                if mode not in pair:
                    pair[mode] = {'state': state, 'ns': []}
                require(pair[mode]['state'] == state, f"Unstable retrieval: {q['id']} {mode}")
                if r >= 0:
                    pair[mode]['ns'].append(ns)
                    offset_checks[mode] += count
    return pairs, offset_checks


def score(q, raw):
    gold = q['gold']
    needed = len(gold[0]) if gold else 0
    found = set(raw['passages'])
    hits = max((sum(tuple(g) in found for g in group) for group in gold), default=0)
    if 'error' in raw:
        outcome = 'search_error'
    elif not gold:
        outcome = 'correct_abstention' if raw['abstained'] else 'false_return'
    elif raw['abstained']:
        outcome = 'false_abstention'
    elif hits == needed:
        outcome = 'complete'
    elif hits:
        outcome = 'partial'
    else:
        outcome = 'returned_without_support'
    return hits, needed, outcome


def summarize(ids, results, mode, negative=False):
    rows = [results[qid][mode] for qid in ids]
    counts = Counter(row['outcome'] for row in rows)
    if negative:
        return {k: counts[k] for k in ('correct_abstention', 'false_return', 'search_error')}
    support = [row['support'] for row in rows]
    return {
        'support_found_needed': [sum(h for h, _ in support), sum(n for _, n in support)],
        'macro_support_recall': round(statistics.mean(h / n for h, n in support), 4),
        'all_required_at_3': round(counts['complete'] / len(ids), 4),
        **{k: counts[k] for k in ('complete', 'partial', 'returned_without_support', 'false_abstention', 'search_error')},
    }


def assemble(qs, pairs, checks, meta):
    results = {}
    for q in qs:
        pair = results[q['id']] = {}
        for mode, data in sorted(pairs[q['id']].items(), key=lambda item: MODES.index(item[0])):
            hits, needed, outcome = score(q, data['state'])
            pair[mode] = {**data['state'], 'outcome': outcome}
            if needed:
                pair[mode]['support'] = [hits, needed]
            pair[mode]['ns'] = data['ns']
    summary = {}
    for kind in ('answerable', *KINDS):
        ids = [q['id'] for q in qs if (q['kind'] != 'negative' if kind == 'answerable' else q['kind'] == kind)]
        summary[kind] = {'n': len(ids), **{m: summarize(ids, results, m, kind == 'negative') for m in MODES}}
    paired = {name: [] for name in ('both', 'lexical_only', 'graph_only', 'neither')}
    for q in qs:
        if q['gold']:
            lex, graph = (results[q['id']][m]['outcome'] == 'complete' for m in MODES)
            key = ('both' if graph else 'lexical_only') if lex else ('graph_only' if graph else 'neither')
            paired[key].append(q['id'])
    timing, integrity, misses = {}, {}, {}
    for m in MODES:
        rows = [p[m] for p in results.values()]
        samples = sorted(ns for r in rows if 'error' not in r for ns in r['ns'])
        n = len(samples)
        timing[m] = {'completed_calls': n, 'median_ms': round(statistics.median(samples) / 1e6, 4) if n else None,
                     'p95_ms': round(samples[math.ceil(.95 * n) - 1] / 1e6, 4) if n else None}
        returned = sum(len(r['passages']) * len(r['ns']) for r in rows)
        require(returned == checks[m], 'Missing citation offset checks')
        integrity[m] = {'checked_citation_occurrences': returned, 'passed': checks[m],
                        'distinct_passages': len({pid for r in rows for pid in r['passages']})}
        misses[m] = {out: [qid for qid, p in results.items() if p[m]['outcome'] == out]
                     for out in ('partial', 'returned_without_support', 'false_abstention', 'false_return', 'search_error')}
    return {
        'protocol': 'ledger-seed-evidence-v1', 'metadata': meta,
        'methodology': {
            'pair': 'Same frozen query verbatim, same seeded file and read-only connection, limit=3. Only search mode varies. No reranking, review edits, confidence threshold or model call.',
            'labels': 'questions.json was fixed from the fixture before running retrieval. Its gold lists enumerate sufficient alternatives; all members of any one list are required. See each basis and the ambiguity notes there.',
            'support': 'On answerable queries, hits = largest number retrieved from any single sufficient set; needed = its size (alternatives here are equal-sized). support_found_needed sums counts. Macro recall averages hits/needed per query. all_required_at_3 is the fraction with a complete set, ignoring order within the cutoff.',
            'abstention': 'Use the API flag. On negatives only an explicit abstention succeeds. A false_return includes returning related excerpts without the requested evidence; it does not imply a fabricated factual answer. On positives count false abstentions separately from partial and zero-support returns. Search exceptions are separate errors and earn no credit.',
            'timing': 'One warm-up pair per query, then seeded shuffled query order per round; run modes consecutively per query. Original query index plus round parity sets first mode, balanced per question over even rounds. perf_counter_ns around search only. Median and nearest-rank p95 pool completed measured calls per mode, including abstentions. Raw ns are in round order.',
            'integrity': 'Every citation resolves by passage ID to the current source/revision and one-based ordinal. Compare returned bounds and text to independently enumerated fixture paragraphs and slice the original body [start:end] in Python characters. Counts include repeat occurrences, not warm-up. Fail closed on drift or integrity failure.',
            'raw': 'Keys are fixed question IDs; passages are ordered [source_key, ordinal]. Stable results are stored once per mode, with all measured timings. support is [found, needed]. Search errors, if any, have null abstention and their class name.',
        },
        'summary': summary, 'paired_complete_answerable_ids': paired, 'miss_ids': misses,
        'warm_latency': timing, 'offset_round_trips': integrity,
        'caveats': [
            'Small hand-labeled fictional corpus and purposively balanced questions. Shared entities and passages make cases correlated. The README example is included. No independent annotator, held-out deployment sample or population inference.',
            'Evidence coverage is not answer correctness. k=3 is a passage budget, not a document or path budget. Competing owner statements are evidence of disagreement. Seeded claims are pending; there are no review or revision changes.',
            'Graph mode includes its own query interpretation, path search and excerpt fallback. This compares the two shipped modes, not the isolated effect of a traversal step. Paraphrases and unsupported requests remain in the denominator.',
            'Local warm serial timings exclude setup, HTTP, generation and scoring. They vary with host load and caches; repeats measure latency, not additional independent questions.',
        ],
        'results': results,
    }


def render(value, depth=0):
    """Keep passage pairs and timing vectors together without packing whole sections onto one line."""
    short = json.dumps(value, ensure_ascii=False)
    if not isinstance(value, (dict, list)) or len(short) + depth * 2 <= 116:
        return short
    pad, child = '  ' * depth, '  ' * (depth + 1)
    if isinstance(value, dict):
        parts = [json.dumps(k) + ': ' + render(v, depth + 1) for k, v in value.items()]
        left, right = '{', '}'
    else:
        parts = [render(v, depth + 1) for v in value]
        left, right = '[', ']'
    return left + '\n' + child + (',\n' + child).join(parts) + '\n' + pad + right


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rounds', type=int, default=8, help='even number of measured paired rounds (default: 8)')
    parser.add_argument('--order-seed', type=int, default=12345, help='question-order RNG seed (default: 12345)')
    args = parser.parse_args()
    if args.rounds < 2 or args.rounds % 2:
        parser.error('--rounds must be even and at least 2')
    docs, spans, qs = load_inputs()
    with tempfile.TemporaryDirectory(prefix='ledger-eval-') as tmp:
        path = Path(tmp) / 'seed.sqlite'
        inserted, skipped = _seed(path)
        require((inserted, skipped) == (len(docs), 0), 'Expected an empty database at seed time')
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute('PRAGMA query_only=ON')
            catalog, statuses = passage_catalog(conn, docs, spans)
            pairs, checks = collect(conn, qs, args.rounds, args.order_seed, catalog, docs, spans)
    meta = {
        'command': f'.venv/bin/python evaluation/bench.py --rounds {args.rounds} --order-seed {args.order_seed}',
        'platform': {'os': platform.system(), 'release': platform.release(), 'architecture': platform.machine()},
        'python': platform.python_implementation() + ' ' + platform.python_version(), 'sqlite': sqlite3.sqlite_version,
        'sha256': {'fixtures/corpus.json': FIXTURE_SHA, 'evaluation/questions.json': QUESTIONS_SHA,
                   'evaluation/bench.py': digest(Path(__file__).read_bytes()),
                   **{f'ledger/{name}.py': digest((ROOT / 'ledger' / (name + '.py')).read_bytes())
                      for name in ('search', 'store', 'extraction')}},
        'setup': {'seed': 'ledger.__main__._seed; new temporary file database', 'inserted': inserted, 'skipped': skipped,
                  'passages': len(catalog), 'claim_statuses': statuses},
        'k': K, 'question_count': len(qs), 'warmup_rounds': 1, 'measured_rounds': args.rounds, 'order_seed': args.order_seed,
    }
    report = assemble(qs, pairs, checks, meta)
    (EVAL / 'readings.json').write_text(render(report) + '\n', encoding='utf-8')
    for mode in MODES:
        pos = report['summary']['answerable'][mode]
        neg = report['summary']['negative'][mode]
        print(f"{mode}: complete {pos['complete']}/{report['summary']['answerable']['n']}; "
              f"correct abstentions {neg['correct_abstention']}/{report['summary']['negative']['n']}; "
              f"median/p95 ms {report['warm_latency'][mode]['median_ms']}/{report['warm_latency'][mode]['p95_ms']}")


if __name__ == '__main__':
    main()
