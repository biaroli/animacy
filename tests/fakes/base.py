"""Threaded HTTP server shared by the fakes. Runs in its own threads, so sync and async tests can both use it.

Every request is recorded with monotonic times (the same clock as asyncio's loop.time()): when it arrived, when the
fake finished answering, and when the client closed the connection while the fake was holding it open.
"""
from __future__ import annotations

import json
import select
import socket
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable


@dataclass
class Record:
    method: str
    path: str
    headers: dict[str, str]
    body: bytes
    port: int
    at: float
    behaviour: str = ""
    model: str | None = None
    json: Any = None
    finished_at: float | None = None
    closed_at: float | None = None

    @property
    def closed_by_client(self) -> bool:
        return self.closed_at is not None


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False


class FakeServer:
    """Subclasses implement handle(handler, record)."""

    max_hold = 60.0

    def __init__(self) -> None:
        self.requests: list[Record] = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, *args: Any) -> None:
                pass

            def _record(self) -> Record:
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                record = Record(self.command, self.path, {k.lower(): v for k, v in self.headers.items()}, body,
                                fake.port, time.monotonic())
                try:
                    record.json = json.loads(body) if body else None
                except ValueError:
                    record.json = None
                with fake._lock:
                    fake.requests.append(record)
                return record

            def do_GET(self) -> None:
                record = self._record()
                fake._safe(self, record)

            do_POST = do_GET
            do_PUT = do_GET
            do_DELETE = do_GET

        self.httpd = _Server(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self._thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self._thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def _safe(self, handler: BaseHTTPRequestHandler, record: Record) -> None:
        try:
            self.handle(handler, record)
            record.finished_at = time.monotonic()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            record.closed_at = record.closed_at or time.monotonic()

    def handle(self, handler: BaseHTTPRequestHandler, record: Record) -> None:  # pragma: no cover
        raise NotImplementedError

    # helpers for subclasses

    def hold(self, handler: BaseHTTPRequestHandler, record: Record, seconds: float | None = None) -> bool:
        """Keep the connection open without sending anything. Returns True if the client closed it."""
        end = time.monotonic() + (self.max_hold if seconds is None else seconds)
        conn = handler.connection
        while time.monotonic() < end and not self._stop.is_set():
            try:
                ready, _, _ = select.select([conn], [], [], 0.02)
                if ready and not conn.recv(1, socket.MSG_PEEK):
                    record.closed_at = time.monotonic()
                    return True
            except OSError:
                record.closed_at = time.monotonic()
                return True
        return False

    def pause(self, handler: BaseHTTPRequestHandler, record: Record, seconds: float) -> None:
        """Wait `seconds`; raises ConnectionAbortedError when the client leaves meanwhile."""
        if seconds > 0 and self.hold(handler, record, seconds):
            raise ConnectionAbortedError("client closed")

    @staticmethod
    def send_json(handler: BaseHTTPRequestHandler, value: Any, status: int = 200) -> None:
        payload = json.dumps(value, ensure_ascii=False).encode("utf-8")
        handler.send_response(status)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(payload)))
        handler.end_headers()
        handler.wfile.write(payload)

    @staticmethod
    def send_bytes(handler: BaseHTTPRequestHandler, payload: bytes, content_type: str, status: int = 200) -> None:
        handler.send_response(status)
        handler.send_header("Content-Type", content_type)
        handler.send_header("Content-Length", str(len(payload)))
        handler.end_headers()
        handler.wfile.write(payload)

    def wait_for(self, condition: Callable[[], bool], timeout: float = 5.0) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if condition():
                return True
            time.sleep(0.01)
        return condition()

    def close(self) -> None:
        self._stop.set()
        self.httpd.shutdown()
        self.httpd.server_close()

    def __enter__(self):
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()
