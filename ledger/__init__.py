"""Loopback-only HTTP interface for a single Ledger operator."""
from __future__ import annotations

import hmac
import ipaddress
import os
import re
import secrets
import sqlite3
import threading
from collections.abc import Mapping
from concurrent.futures import Future, TimeoutError as FutureTimeout
from contextlib import closing, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import importers, receipts, store

if TYPE_CHECKING:
    from flask import Flask

_DEFAULT_DB = "./var/ledger.sqlite"
MAX_REQUEST_BYTES = 5 * 1024 * 1024
_SQLITE_MAX_ID = (1 << 63) - 1
_AUTHORITY = re.compile(r"(localhost|[0-9.]+|\[[0-9a-f:]+\])(?::([0-9]{1,5}))?", re.I | re.ASCII)
_MODEL = re.compile(r"[a-zA-Z0-9][\w.-]*(?:/[a-zA-Z0-9][\w.-]*)*(?::[a-zA-Z0-9][\w.-]*)?", re.ASCII)


def _database_path(value: str | os.PathLike[str]) -> Path:
    if not os.fspath(value) or os.fspath(value) == ":memory:":
        raise ValueError("Ledger requires a file-backed SQLite database.")
    return Path(value).absolute()


def _initialize(path: Path) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        pass
    else:
        os.close(fd)
    with closing(store.connect(str(path))) as conn, conn:
        store.init_db(conn)
        receipts.init_db(conn)


def _authority(value: str, scheme: str) -> tuple[str, int] | None:
    """Parse only loopback authorities. Never resolve an untrusted hostname."""
    match = _AUTHORITY.fullmatch(value) if len(value) <= 100 else None
    if not match or scheme not in ("http", "https"):
        return None
    host, explicit_port = match.groups()
    host = host.lower()
    if host != "localhost":
        try:
            addr = ipaddress.ip_address(host.strip("[]"))
        except ValueError:
            return None
        if not addr.is_loopback or host.startswith("[") != (addr.version == 6):
            return None
        host = str(addr)
    port = int(explicit_port) if explicit_port else (443 if scheme == "https" else 80)
    return (host, port) if 1 <= port <= 65535 else None


def _object(required: set[str], optional: tuple[str, ...] = ()) -> dict:
    from flask import abort, request

    if request.mimetype != "application/json":
        abort(415)
    try:
        obj = request.get_json()
    except RecursionError:
        abort(400)
    if not isinstance(obj, dict) or not required <= obj.keys() or obj.keys() - required - set(optional):
        abort(400)
    return obj


class _FieldTooLarge(ValueError):
    pass


def _text(value: Any, max_chars: int) -> str:
    if not isinstance(value, str):
        raise ValueError("Expected a text field.")
    if len(value) > max_chars:
        raise _FieldTooLarge("Text field exceeds its limit.")
    if not value.strip() or "\x00" in value:
        raise ValueError("Empty text or NUL character.")
    value.encode("utf-8", errors="strict")
    return value


def _source_fields(key, title, body) -> tuple[str, str, str]:
    return _text(key, 128).strip(), _text(title, 256).strip(), _text(body, importers.MAX_BODY_CHARS)


def _integer_arg(name: str, minimum: int, maximum: int, default: int | None = None) -> int | None:
    from flask import abort, request

    values = request.args.getlist(name)
    if not values:
        return default
    if len(values) != 1 or not re.fullmatch(r"[0-9]{1,19}", values[0]):
        abort(400)
    n = int(values[0])
    if not minimum <= n <= maximum:
        abort(400)
    return n


def create_app(test_config: Mapping[str, Any] | None = None) -> Flask:
    """Create one app, with a file-backed VERITAS_DB and a fresh session key.

    Tests may pass {"TESTING": True, "VERITAS_DB": tmp_path / "test.sqlite"}.
    Use the same client for GET /api/session and POST; include Origin and CSRF.
    """
    from flask import Flask, abort, jsonify, request, session
    from werkzeug.exceptions import HTTPException

    from . import search

    app = Flask(__name__, static_folder="static", static_url_path="/static")
    app.config.from_mapping(
        VERITAS_DB=os.environ.get("VERITAS_DB", _DEFAULT_DB),
        VERITAS_MODEL=os.environ.get("VERITAS_MODEL", ""),
        SECRET_KEY=secrets.token_bytes(32), SESSION_COOKIE_NAME="veritas_session",
        SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict",
        MAX_CONTENT_LENGTH=MAX_REQUEST_BYTES, MAX_FORM_MEMORY_SIZE=128 * 1024,
        MAX_FORM_PARTS=3, PROVIDE_AUTOMATIC_OPTIONS=False,
    )
    if test_config is not None:
        app.config.update(test_config)
    app.debug = False
    path = _database_path(app.config["VERITAS_DB"])
    model = app.config["VERITAS_MODEL"] or ""
    if not isinstance(model, str) or len(model) > 128 or (model and not _MODEL.fullmatch(model)):
        raise ValueError("VERITAS_MODEL must be a local model name, not a URL.")
    _initialize(path)
    model_slot = threading.BoundedSemaphore(1)

    @contextmanager
    def database(*, snapshot: bool = False):
        with closing(store.connect(str(path))) as conn:
            if snapshot:
                with conn:
                    yield conn
            else:
                # The write operation owns BEGIN IMMEDIATE, including receipt pinning.
                yield conn

    @app.before_request
    def check_request():
        scheme = request.scheme
        local = _authority(request.environ.get("HTTP_HOST", ""), scheme)
        if local is None:
            abort(403)
        if len(request.query_string) > 8192:
            abort(414)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("Origin", "")
            prefix = scheme + "://"
            if not origin.startswith(prefix) or _authority(origin[len(prefix):], scheme) != local:
                abort(403)
            if request.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin":
                abort(403)
            token = request.headers.get("X-Veritas-CSRF", "")
            expected = session.get("csrf")
            if not isinstance(expected, str) or not token.isascii() or not hmac.compare_digest(token, expected):
                abort(403)
            length = request.content_length
            if length is not None and length > app.config["MAX_CONTENT_LENGTH"]:
                abort(413)

    @app.after_request
    def secure_headers(response):
        response.headers.update({
            "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; "
                "img-src 'self'; font-src 'self'; connect-src 'self'; base-uri 'none'; "
                "form-action 'self'; frame-ancestors 'none'",
            "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer", "Cross-Origin-Resource-Policy": "same-origin",
            "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
            "Cache-Control": "no-store",
        })
        return response

    @app.errorhandler(HTTPException)
    def http_error(exc):
        # Keep protocol headers such as Allow, but never echo client input or exception details.
        response = exc.get_response()
        response.set_data(app.json.dumps({"error": exc.name}))
        response.content_type = "application/json"
        return response

    @app.errorhandler(KeyError)
    def missing(_exc):
        return jsonify(error="Not found"), 404

    @app.errorhandler(_FieldTooLarge)
    def too_large(_exc):
        return jsonify(error="Text field exceeds its limit"), 413

    @app.errorhandler(ValueError)
    def invalid(_exc):
        return jsonify(error="Invalid input"), 400

    @app.errorhandler(Exception)
    def unexpected(exc):
        if isinstance(exc, sqlite3.OperationalError) and any(s in str(exc).lower() for s in ("locked", "busy")):
            return jsonify(error="Database busy"), 503
        app.logger.error("Ledger request failed (%s)", type(exc).__name__)
        return jsonify(error="Internal server error"), 500

    @app.get("/")
    def index():
        return app.send_static_file("index.html")

    @app.get("/healthz")
    def health():
        return jsonify(ok=True)

    @app.get("/api/session")
    def local_session():
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(32)
        return jsonify(csrf=session["csrf"], model_configured=bool(model), pdf_supported=importers.pdf_available())

    @app.get("/api/overview")
    def overview():
        with database(snapshot=True) as conn:
            result = store.overview(conn)
        return jsonify(result)

    @app.get("/api/sources")
    def sources():
        with database(snapshot=True) as conn:
            result = store.sources(conn)
        return jsonify(sources=result)

    @app.get("/api/sources/<int:source_id>")
    def detail(source_id):
        if not 1 <= source_id <= _SQLITE_MAX_ID:
            abort(404)
        revision = _integer_arg("revision", 1, _SQLITE_MAX_ID)
        with database(snapshot=True) as conn:
            result = store.detail(conn, source_id, revision)
        if result is None:
            abort(404)
        return jsonify(result)

    def ingest(key, title, body, expected=None):
        key, title, body = _source_fields(key, title, body)
        with database() as conn, store._transaction(conn, write=True):
            if expected is not None:
                if type(expected) is not int or not 0 <= expected <= _SQLITE_MAX_ID:
                    abort(400)
                row = conn.execute('SELECT current_revision FROM sources WHERE source_key=?', (key,)).fetchone()
                if (row[0] if row else 0) != expected:
                    return jsonify(error='Source has changed. Reopen the current revision before saving.'), 409
            result = store.ingest(conn, key, title, body, "operator")
        return jsonify(result), (201 if result["changed"] else 200)

    @app.post("/api/sources")
    def add_source():
        obj = _object({"key", "title", "body"}, ("expected_head",))
        return ingest(obj["key"], obj["title"], obj["body"], obj.get("expected_head"))

    @app.post("/api/import")
    def import_source():
        if request.mimetype != "multipart/form-data":
            abort(415)
        if set(request.form) != {"key", "title"} or set(request.files) != {"file"}:
            abort(400)
        if any(len(request.form.getlist(k)) != 1 for k in ("key", "title")) or len(request.files.getlist("file")) != 1:
            abort(400)
        key = _text(request.form["key"], 128).strip()
        title = _text(request.form["title"], 256).strip()
        upload = request.files["file"]
        body = importers.extract_text(upload.filename or "", upload.stream)
        return ingest(key, title, body)

    @app.post("/api/claims/<int:claim_id>/review")
    def review(claim_id):
        if not 1 <= claim_id <= _SQLITE_MAX_ID:
            abort(404)
        obj = _object({"status"}, ("expected_status",))
        status = obj["status"]
        expected = obj.get("expected_status")
        if status not in ("approved", "rejected") or expected not in (None, 'pending', 'approved', 'rejected'):
            abort(400)
        try:
            with database() as conn:
                result = store.review(conn, claim_id, status, "operator", expected)
        except store.StaleReview as exc:
            return jsonify(error=str(exc)), 409
        return jsonify(result if result is not None else {"claim_id": claim_id, "status": status})

    @app.get("/api/impact")
    def impact():
        entities = request.args.getlist("entity")
        if len(entities) != 1:
            abort(400)
        entity = _text(entities[0], 256).strip()
        depth = _integer_arg("depth", 0, 8, 2)
        with database(snapshot=True) as conn:
            result = store.impact(conn, entity, depth)
        return jsonify(result)

    @app.get("/api/receipts")
    def list_receipts():
        with database(snapshot=True) as conn:
            return jsonify(receipts=receipts.list_receipts(conn))

    @app.post("/api/receipts")
    def pin_receipt():
        obj = _object({"query"}, ("mode",))
        with database() as conn:
            return jsonify(receipts.pin(conn, _text(obj['query'], 2048).strip(), obj.get('mode', 'graph'))), 201

    @app.get("/api/receipts/<int:receipt_id>")
    def inspect_receipt(receipt_id):
        with database(snapshot=True) as conn:
            return jsonify(receipts.inspect(conn, receipt_id))

    @app.post("/api/search")
    def search_sources():
        obj = _object({"query"}, ("mode", "generate"))
        query = _text(obj["query"], 2048).strip()
        mode = obj.get("mode", "graph")
        generate = obj.get("generate", False)
        if mode not in ("lexical", "graph") or not isinstance(generate, bool):
            abort(400)
        with database(snapshot=True) as conn:
            result = search.search(conn, query, mode=mode)
        if not generate or not model:
            return jsonify(result)
        if not model_slot.acquire(blocking=False):
            abort(503)
        future = Future()

        def generate_answer():
            try:
                future.set_result(search.generate(result, model))
            except Exception as exc:
                future.set_exception(exc)
            finally:
                # A slow model retains its slot even if the HTTP caller has timed out.
                model_slot.release()

        try:
            threading.Thread(target=generate_answer, name="ledger-model", daemon=True).start()
        except Exception:
            model_slot.release()
            raise
        try:
            answer = future.result(timeout=15)
        except FutureTimeout:
            abort(504)
        except Exception:
            abort(502)
        return jsonify(answer)

    return app
