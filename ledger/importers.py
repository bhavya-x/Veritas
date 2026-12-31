"""Read bounded UTF-8 documents; parse PDFs only in a limited Linux child."""
from __future__ import annotations

import importlib.util
import io
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import BinaryIO

MAX_UPLOAD_BYTES = 4 * 1024 * 1024
MAX_BODY_CHARS = 120_000
_PDF_PAGES = 32
_PAGE_STREAM_BYTES = 2 * 1024 * 1024
_PDF_TIMEOUT = 6
_PDF_SLOT = threading.BoundedSemaphore(1)
_INVALID, _LIMIT, _UNAVAILABLE = 2, 3, 4


def pdf_available() -> bool:
    # Only enable the parser where RLIMIT_AS is an enforced address-space cap.
    return sys.platform == "linux" and importlib.util.find_spec("pypdf") is not None


def _worker_limits() -> None:
    import resource

    for kind, cap in (
        (resource.RLIMIT_AS, 256 * 1024 * 1024), (resource.RLIMIT_CPU, 4),
        (resource.RLIMIT_FSIZE, 0), (resource.RLIMIT_CORE, 0), (resource.RLIMIT_NOFILE, 32),
    ):
        soft, hard = resource.getrlimit(kind)
        bound = min([cap] + [n for n in (soft, hard) if n != resource.RLIM_INFINITY])
        resource.setrlimit(kind, (bound, bound))


def _pdf_worker() -> int:
    if sys.platform != "linux":
        return _UNAVAILABLE
    try:
        _worker_limits()
        # Import the parser only after the hard caps are in force.
        from pypdf import PdfReader
    except (AttributeError, ImportError, OSError, ValueError):
        return _UNAVAILABLE
    try:
        data = sys.stdin.buffer.read(MAX_UPLOAD_BYTES + 1)
        if len(data) > MAX_UPLOAD_BYTES:
            return _LIMIT
        if not data.startswith(b"%PDF-"):
            return _INVALID
        reader = PdfReader(io.BytesIO(data), strict=True)
        if reader.is_encrypted:
            return _INVALID
        if len(reader.pages) > _PDF_PAGES:
            return _LIMIT
        texts = []
        size = 0
        for page in reader.pages:
            box = page.mediabox
            scale = float(page.get("/UserUnit", 1))
            if not (scale > 0 and 0 < float(box.width) * scale <= 14_400
                    and 0 < float(box.height) * scale <= 14_400):
                return _LIMIT
            content = page.get_contents()
            if content is None:
                continue
            if len(content.get_data()) > _PAGE_STREAM_BYTES:
                return _LIMIT
            text = page.extract_text() or ""
            size += len(text) + (2 if texts else 0)
            if size > MAX_BODY_CHARS:
                return _LIMIT
            texts.append(text)
        body = "\n\n".join(texts)
        if not body.strip() or "\x00" in body:
            return _INVALID
        sys.stdout.buffer.write(body.encode("utf-8"))
        return 0
    except MemoryError:
        return _LIMIT
    except Exception:
        # Malformed PDF structures can raise several parser-specific exceptions.
        return _INVALID


def extract_text(filename: str, stream: BinaryIO) -> str:
    from werkzeug.exceptions import BadRequest, RequestEntityTooLarge, ServiceUnavailable, UnsupportedMediaType

    suffix = Path(filename).suffix.lower()
    if suffix not in (".txt", ".md", ".eml", ".pdf") or (suffix == ".pdf" and not pdf_available()):
        raise UnsupportedMediaType()
    data = stream.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise RequestEntityTooLarge()
    if suffix == '.eml':
        # Deliberately accept single-part text/plain mail only. Do not unpack or
        # walk nested messages, run HTML, decode attachments or fetch content.
        from email import policy
        from email.parser import BytesHeaderParser
        head, sep, payload = data.partition(b'\r\n\r\n') if b'\r\n\r\n' in data else data.partition(b'\n\n')
        if not sep or len(head) > 16384:
            raise BadRequest()
        message = BytesHeaderParser(policy=policy.default).parsebytes(head + sep)
        if (message.get_content_type() != 'text/plain' or message.get_content_disposition() == 'attachment'
                or message.get('Content-Transfer-Encoding', '8bit').lower() not in ('7bit', '8bit')):
            raise UnsupportedMediaType()
        data = payload
    if suffix == ".pdf":
        if not data.startswith(b"%PDF-"):
            raise BadRequest()
        if not _PDF_SLOT.acquire(blocking=False):
            raise ServiceUnavailable()
        try:
            proc = subprocess.run(
                [sys.executable, "-I", "-B", os.path.abspath(__file__), "--pdf-worker"],
                input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                env={}, close_fds=True, timeout=_PDF_TIMEOUT, check=False,
            )
        except subprocess.TimeoutExpired:
            # subprocess.run kills and waits for the worker before returning here.
            raise RequestEntityTooLarge() from None
        finally:
            _PDF_SLOT.release()
        if proc.returncode == _UNAVAILABLE:
            raise UnsupportedMediaType()
        if proc.returncode == _LIMIT or proc.returncode < 0:
            raise RequestEntityTooLarge()
        if proc.returncode != 0:
            raise BadRequest()
        data = proc.stdout
    try:
        text = data.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError:
        raise BadRequest() from None
    if len(text) > MAX_BODY_CHARS:
        raise RequestEntityTooLarge()
    if not text.strip() or "\x00" in text:
        raise BadRequest()
    return text


if __name__ == "__main__":
    sys.exit(_pdf_worker() if sys.argv[1:] == ["--pdf-worker"] else _INVALID)
