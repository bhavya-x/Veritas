"""Command-line entry point: python -m ledger {serve,seed,backup}."""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path

from . import MAX_REQUEST_BYTES, _DEFAULT_DB, _database_path, _initialize, _source_fields, create_app, store

_CORPUS = Path(__file__).resolve().parent.parent / "fixtures" / "corpus.json"
_FIXTURE_BYTES = 8 * 1024 * 1024
_SIDECARS = ("-journal", "-wal", "-shm")


class CommandError(Exception):
    """An operator-facing message that contains no document or exception details."""


def _seed(path: Path) -> tuple[int, int]:
    with _CORPUS.open("rb") as corpus:
        raw = corpus.read(_FIXTURE_BYTES + 1)
    if len(raw) > _FIXTURE_BYTES:
        raise CommandError("Fixture corpus exceeds the size limit.")
    try:
        rows = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, RecursionError):
        raise CommandError("Fixture corpus must be valid UTF-8 JSON.") from None
    if not isinstance(rows, list):
        raise CommandError("Fixture corpus must be an array.")
    keys = set()
    for row in rows:
        if not isinstance(row, dict) or row.keys() != {"key", "title", "body"}:
            raise CommandError("Each fixture must contain key, title and body.")
        try:
            row["key"], row["title"], row["body"] = _source_fields(row["key"], row["title"], row["body"])
        except ValueError:
            raise CommandError("Fixture contains an invalid text field.") from None
        if row["key"] in keys:
            raise CommandError("Fixture source keys must be unique.")
        keys.add(row["key"])

    _initialize(path)
    inserted = 0
    with closing(store.connect(str(path))) as conn:
        # Reserve the writer before reading the heads. Seed never updates an existing key,
        # even when its title or body no longer matches the shipped fixture.
        conn.execute("BEGIN IMMEDIATE")
        with conn:
            existing = {source["source_key"] for source in store.sources(conn)}
            for row in rows:
                if row["key"] not in existing:
                    store.ingest(conn, row["key"], row["title"], row["body"], "seed")
                    inserted += 1
    return inserted, len(rows) - inserted


def _backup(source: Path, destination: Path) -> None:
    def require_fresh():
        if os.path.lexists(destination) or any(os.path.lexists(str(destination) + s) for s in _SIDECARS):
            raise CommandError("Backup destination and its SQLite sidecars must not already exist.")

    if destination.name.endswith(_SIDECARS):
        raise CommandError("A SQLite sidecar name cannot be used as a backup destination.")
    require_fresh()
    if not source.is_file():
        raise CommandError("There is no database to back up.")
    # Build a standalone snapshot privately on the destination filesystem. link() publishes
    # the finished database atomically and fails if anyone else created the destination.
    with tempfile.TemporaryDirectory(prefix=".ledger-backup-", dir=destination.parent) as scratch:
        snapshot = Path(scratch) / "snapshot.sqlite"
        snapshot.touch(mode=0o600, exist_ok=False)
        uri = source.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=5)) as src, closing(sqlite3.connect(snapshot)) as dst:
            src.backup(dst, pages=256, sleep=0.05)
            dst.execute("PRAGMA journal_mode=DELETE").fetchone()
            if dst.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise CommandError("Backup failed its SQLite consistency check.")
        with snapshot.open("rb") as completed:
            os.fsync(completed.fileno())
        require_fresh()
        try:
            os.link(snapshot, destination)
        except FileExistsError:
            raise CommandError("Backup destination already exists.") from None


def _port(value: str) -> int:
    try:
        port = int(value)
    except ValueError:
        port = 0
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("port must be an integer from 1 to 65535")
    return port


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ledger", description="Local evidence ledger")
    commands = parser.add_subparsers(dest="command", required=True)
    server = commands.add_parser("serve", help="serve on IPv4 loopback with Waitress")
    server.add_argument("--port", type=_port, default=8765, help="loopback port (default: 8765)")
    commands.add_parser("seed", help="insert missing sources from fixtures/corpus.json")
    backup = commands.add_parser("backup", help="write a new standalone SQLite snapshot")
    backup.add_argument("path", type=Path, metavar="PATH")
    args = parser.parse_args(argv)
    try:
        if args.command == "serve":
            try:
                from waitress import serve
                app = create_app()
            except ImportError:
                raise CommandError("Install Flask 3.1 and waitress to use the serve command.") from None
            serve(app, host="127.0.0.1", port=args.port, threads=4, connection_limit=32,
                  channel_timeout=30, max_request_header_size=16 * 1024,
                  max_request_body_size=MAX_REQUEST_BYTES, expose_tracebacks=False,
                  clear_untrusted_proxy_headers=True)
        else:
            path = _database_path(os.environ.get("VERITAS_DB", _DEFAULT_DB))
            if args.command == "seed":
                inserted, skipped = _seed(path)
                print(json.dumps({"inserted": inserted, "skipped": skipped}))
            else:
                _backup(path, args.path.absolute())
                print("Backup complete.")
    except CommandError as exc:
        parser.exit(1, f"ledger: {exc}\n")
    except (OSError, sqlite3.Error, ValueError):
        parser.exit(1, "ledger: operation failed; check the configuration, inputs and filesystem permissions.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
