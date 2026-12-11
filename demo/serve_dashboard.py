#!/usr/bin/env python3
"""One-command launcher for the Veritas visual dashboard.

This script:
  1. (Re)generates ``demo/graph_export.json`` from the sample dataset.
  2. Starts a local HTTP server for the ``demo/`` folder, plus the ``/api/ask``
     endpoint that runs retrieval and LLM answer generation.
  3. Opens the dashboard in the default browser.

It uses only the Python standard library, so no ``pip install`` is required.
Answer generation uses a local Ollama model (``ollama serve``); see README.

Usage
-----
    python3 demo/serve_dashboard.py
    python3 demo/serve_dashboard.py --port 9000 --no-browser
"""

from __future__ import annotations

import argparse
import http.server
import json
import socketserver
import threading
import webbrowser
from functools import partial
from pathlib import Path

import build_graph_export  # local module (same directory)
from graph_rag_service import DemoGraphRAG

DEMO_DIR = Path(__file__).resolve().parent


def regenerate_export() -> None:
    """Rebuild the graph export so the dashboard always shows fresh data."""
    print("Generating knowledge-graph export...")
    build_graph_export.main()


class DashboardHandler(http.server.SimpleHTTPRequestHandler):
    """Static files plus a small JSON API for the Graph RAG tab.

    ``GET  /api/status`` -> which LLM backend/model is configured and reachable.
    ``POST /api/ask``    -> ``{"query": "..."}`` returns retrieval + generated answer.
    """

    rag: DemoGraphRAG  # set in serve()

    def _send_json(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 (http.server naming)
        if self.path == "/api/status":
            provider = self.rag.generator.provider
            self._send_json({"model": provider.model, "llm_available": provider.is_available()})
        else:
            super().do_GET()

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/api/ask":
            self._send_json({"error": "not found"}, 404)
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            query = str(json.loads(self.rfile.read(length) or b"{}").get("query", "")).strip()
        except (ValueError, json.JSONDecodeError):
            self._send_json({"error": "invalid JSON body"}, 400)
            return
        if not query or len(query) > 500:
            self._send_json({"error": "query must be 1-500 characters"}, 400)
            return
        subgraph, answer = self.rag.ask(query)
        self._send_json({"subgraph": subgraph, "answer": answer.to_dict()})

    def log_message(self, fmt: str, *args) -> None:  # keep the console readable
        if "/api/" in (args[0] if args else ""):
            super().log_message(fmt, *args)


def serve(port: int, open_browser: bool) -> None:
    """Serve the demo directory over HTTP until interrupted."""
    DashboardHandler.rag = DemoGraphRAG()
    handler = partial(DashboardHandler, directory=str(DEMO_DIR))

    # Allow quick restarts without "address already in use"; threaded so a slow
    # LLM call never blocks the page from loading.
    class Server(socketserver.ThreadingMixIn, socketserver.TCPServer):
        allow_reuse_address = True
        daemon_threads = True

    with Server(("127.0.0.1", port), handler) as httpd:
        url = f"http://127.0.0.1:{port}/dashboard.html"
        print("=" * 60)
        print("  Veritas dashboard is live at:")
        print(f"    {url}")
        print("  Press Ctrl+C to stop.")
        print("=" * 60)
        if open_browser:
            threading.Timer(0.6, lambda: webbrowser.open(url)).start()
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nShutting down dashboard server.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Serve the Veritas visual dashboard.")
    parser.add_argument("--port", type=int, default=8000, help="HTTP port (default 8000).")
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open the browser.")
    parser.add_argument("--skip-export", action="store_true", help="Skip regenerating the export.")
    args = parser.parse_args()

    if not args.skip_export:
        regenerate_export()

    serve(args.port, open_browser=not args.no_browser)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
