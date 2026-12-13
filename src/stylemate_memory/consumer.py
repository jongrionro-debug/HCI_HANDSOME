"""Loopback-only consumer entry point. No directory listing or public user API."""

from __future__ import annotations

import argparse
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Any, Callable
import unicodedata
from urllib.parse import parse_qs, unquote, urlsplit

from .app import ConsumerService, _error
from .contracts import V1_REGISTRY_VERSIONS
from .errors import StyleMateError
from .settings import ConsumerSettings


MAX_BODY_BYTES = 24000
ASSETS = {
    "/consumer.css": ("consumer.css", "text/css; charset=utf-8"),
    "/consumer.js": ("consumer.js", "text/javascript; charset=utf-8"),
    "/consumer-http.js": ("consumer-http.js", "text/javascript; charset=utf-8"),
    # Phase 3 chat screen (STYLEMATE_UI=chat) and its locally bundled Pretendard (SIL OFL 1.1, no web-font request)
    "/consumer-chat.js": ("consumer-chat.js", "text/javascript; charset=utf-8"),
    "/consumer-character.js": ("consumer-character.js", "text/javascript; charset=utf-8"),
    **{f"/brand/lumi-character-{expression}.png": (f"brand/lumi-character-{expression}.png", "image/png")
       for expression in ("neutral", "smile")},
    "/consumer-chat.css": ("consumer-chat.css", "text/css; charset=utf-8"),
    "/brand/lumi-logo.png": ("brand/lumi-logo.png", "image/png"),  # team logo (LUMI 로고.png, resized)
    "/brand/lumi-logo-1600.png": ("brand/lumi-logo-1600.png", "image/png"),  # same logo, sharp on the large start screen
    **{f"/fonts/Pretendard-{w}.subset.woff2": (f"fonts/Pretendard-{w}.subset.woff2", "font/woff2")
       for w in ("Regular", "Medium", "SemiBold", "Bold")},
}


def _decode(data: bytes) -> Any:
    def unique(pairs: Any) -> dict[str, Any]:
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError("duplicate field")
            value[key] = item
        return value
    def constant(value: str) -> Any:
        raise ValueError("non-finite number")
    return json.loads(data.decode("utf-8"), object_pairs_hook=unique, parse_constant=constant)


USER_HEADER = "X-Lumi-User"


def user_name(raw: str | None) -> str:
    """The display name a visitor typed (URL-encoded in USER_HEADER), normalised; ValueError when unusable."""
    if not raw:
        raise ValueError("user name required")
    name = " ".join(unicodedata.normalize("NFC", unquote(raw, errors="strict")).split())
    if not 1 <= len(name) <= 20 or any(unicodedata.category(ch).startswith("C") for ch in name):
        raise ValueError("invalid user name")
    return name


class UserHub:
    """One ConsumerService per visitor name (LUMI_MULTI_USER=on), so visitors never share a conversation.

    The name is a label, not authentication: the same name reopens the same conversations. Each name gets its own
    memory/graph SQLite files from factory(key); the catalog, images and SigLIP vectors are shared. Services idle for
    longer than idle seconds are closed (their files stay), and at most limit are open at once.
    """

    def __init__(self, factory: Callable[[str], ConsumerService], *, idle: float = 1800, limit: int = 20,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._factory, self._idle, self._limit, self._clock = factory, idle, limit, clock
        self._open: dict[str, tuple[ConsumerService, float]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def key(name: str) -> str:
        return hashlib.sha256(name.casefold().encode("utf-8")).hexdigest()[:16]

    def get(self, raw: str | None) -> ConsumerService:
        key = self.key(user_name(raw))
        closing: list[ConsumerService] = []
        try:
            with self._lock:
                now = self._clock()
                for k, (service, used) in list(self._open.items()):
                    if k != key and now - used > self._idle and not service._jobs:
                        closing.append(self._open.pop(k)[0])
                if key in self._open:
                    service = self._open[key][0]
                else:
                    if len(self._open) >= self._limit:
                        idle = sorted((used, k) for k, (s, used) in self._open.items() if not s._jobs)
                        if not idle:
                            raise StyleMateError("provider_unavailable", "지금 사용하는 사람이 많아요. 잠시 후 다시 시도해 주세요.")
                        closing.append(self._open.pop(idle[0][1])[0])
                    service = self._factory(key)
                self._open[key] = (service, now)
                return service
        finally:
            for service in closing:
                service.close()

    def close(self) -> None:
        with self._lock:
            services = [s for s, _ in self._open.values()]
            self._open.clear()
        for service in services:
            service.close()


def make_server(service: ConsumerService, port: int = 8766, hub: UserHub | None = None) -> ThreadingHTTPServer:
    """hub=None: the single trusted tester. With a hub, state/command/talk go to the caller's own service
    (USER_HEADER); images and static files stay shared and come from service."""
    root = Path(__file__).parent

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            pass

        def _allowed(self) -> bool:
            hosts = self.headers.get_all("Host", [])
            origins = self.headers.get_all("Origin", [])
            allowed = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
            return (len(hosts) == 1 and hosts[0] in allowed and len(origins) <= 1
                    and (not origins or origins[0] == "http://" + hosts[0]))

        def _send(self, status: int, body: Any, content_type: str = "application/json; charset=utf-8") -> None:
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def _service(self) -> ConsumerService:
            return service if hub is None else hub.get(self.headers.get(USER_HEADER))

        def _fail(self, status: int, code: str) -> None:
            self._send(status, {"error": _error(StyleMateError(code))})

        def do_GET(self) -> None:
            if not self._allowed():
                self._fail(403, "invalid_input")
                return
            try:
                url = urlsplit(self.path)
                if url.scheme or url.netloc or url.fragment:
                    raise StyleMateError("invalid_input")
                query = parse_qs(url.query, keep_blank_values=True, strict_parsing=True)
                # ADR 0025: the entry page may carry one study condition (?condition=B|L1|L2), nothing else.
                study = (set(query) == {"condition"} and len(query["condition"]) == 1
                         and query["condition"][0].upper() in ("B", "L1", "L2"))
                if url.path in ("/", "/index.html", "/consumer.html") and (not query or study):
                    # E's fixture assets stay untouched. Only the served entry
                    # chooses A's real local command/state adapter.
                    html = (root / "consumer.html").read_text(encoding="utf-8")
                    html = html.replace('data-adapter="fixture"', 'data-adapter="http"' + (' data-multi-user="on"' if hub else '')).replace('./consumer.js', './consumer-http.js')
                    self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
                elif url.path in ASSETS and not query:
                    name, mime = ASSETS[url.path]
                    self._send(200, (root / name).read_bytes(), mime)
                elif url.path == "/api/state":
                    if set(query) - {"request_id"} or any(len(v) != 1 or not v[0] for v in query.values()):
                        raise StyleMateError("invalid_input")
                    self._send(200, self._service().state(query.get("request_id", [None])[0]))
                elif url.path.startswith("/api/images/"):
                    image_id = unquote(url.path[len("/api/images/"):])
                    if (set(query) != {"version"} or len(query["version"]) != 1
                            or not re.fullmatch(r"[1-9][0-9]{0,9}", query["version"][0])
                            or not image_id or "/" in image_id or "\\" in image_id or "\0" in image_id or image_id in (".", "..")):
                        raise StyleMateError("invalid_input")
                    data, mime = service.image(image_id, int(query["version"][0]))
                    self._send(200, data, mime)
                else:
                    self._fail(404, "not_found")
            except StyleMateError as exc:
                self._send(404 if exc.code == "not_found" else 503 if exc.code == "provider_unavailable" else 409 if exc.code in ("stale_context", "version_conflict", "request_expired") else 400,
                           {"error": _error(exc)})
            except (ValueError, UnicodeError, RecursionError):
                self._fail(400, "invalid_input")
            except (OSError, sqlite3.Error, RuntimeError):
                self._fail(500, "storage_failed")

        def do_POST(self) -> None:
            self.close_connection = True
            if not self._allowed():
                self._fail(403, "invalid_input")
                return
            if self.path not in ("/api/command", "/api/talk"):
                self._fail(404, "not_found")
                return
            if self.headers.get("Content-Type", "").split(";", 1)[0].strip() != "application/json":
                self._fail(415, "invalid_input")
                return
            try:
                lengths = self.headers.get_all("Content-Length", [])
                if len(lengths) != 1 or self.headers.get("Transfer-Encoding") is not None:
                    raise ValueError
                length = int(lengths[0])
                if not 0 < length <= MAX_BODY_BYTES:
                    raise ValueError
                self.connection.settimeout(10)
                data = self.rfile.read(length)
                if len(data) != length:
                    raise ValueError
                try:
                    caller = self._service()
                except StyleMateError as exc:
                    self._send(503 if exc.code == "provider_unavailable" else 400, {"error": _error(exc)})
                    return
                if self.path == "/api/talk":
                    try:
                        self._send(200, caller.talk(_decode(data)))
                    except StyleMateError as exc:
                        self._send(503 if exc.code == "provider_unavailable" else 400, {"error": _error(exc)})
                    return
                result = caller.command(_decode(data))
                status = 400 if result["outcome"] == "rejected" else 202 if result["outcome"] == "accepted" else 200
                if result["error"] and result["error"]["code"] in ("version_conflict", "stale_context", "idempotency_conflict"):
                    status = 409
                self._send(status, result)
            except (ValueError, UnicodeError, RecursionError, TimeoutError):
                self._fail(400, "invalid_input")
            except (OSError, sqlite3.Error, RuntimeError):
                self._fail(500, "storage_failed")

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def add_options(parser: argparse.ArgumentParser, *, provider: bool = True) -> None:
    parser.add_argument("--db", help="외부 메모리 SQLite 경로 (STYLEMATE_DB)")
    parser.add_argument("--catalog-db", help="외부 상품 SQLite 경로 (STYLEMATE_CATALOG_DB)")
    parser.add_argument("--image-root", help="외부 로컬 이미지 root (STYLEMATE_IMAGE_ROOT)")
    parser.add_argument("--user", help="서버에 고정할 trusted user (STYLEMATE_USER_ID)")
    parser.add_argument("--registry", choices=V1_REGISTRY_VERSIONS,
                        help="실행 사전 (STYLEMATE_REGISTRY; 기본 lumi-pi-v5.1, 이전 상·하의 사전 lumi-pi-v3, 논문 차용 fixture는 park-2025-source-v1)")
    parser.add_argument("--engine", choices=("legacy", "graph"),
                        help="흐름 엔진 (STYLEMATE_ENGINE; 기본 graph(선택 의존성 graph 필요), 이전 비교 흐름은 legacy)")
    if provider:
        parser.add_argument("--provider", choices=("fake", "openai", "opencode-go"), help="기본 fake; 실제 provider는 명시적 설정")
        parser.add_argument("--model", help="STYLEMATE_MODEL(opencode-go) / STYLEMATE_OPENAI_MODEL(openai)")
        parser.add_argument("--endpoint", help="opencode-go 전용 https chat/completions 주소 (STYLEMATE_OPENCODE_ENDPOINT)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LUMI 로컬 단일 테스터 소비자 서버")
    add_options(parser)
    parser.add_argument("--port", type=int, help="루프백 포트 (STYLEMATE_PORT; 기본 8766)")
    args = parser.parse_args(argv)
    try:
        settings = ConsumerSettings.from_options(args)
        return serve(settings)
    except StyleMateError as exc:
        print(json.dumps({"error": _error(exc)}, ensure_ascii=False))
        return 2
    except (OSError, sqlite3.Error, ValueError):
        print(json.dumps({"error": _error(StyleMateError("storage_failed"))}, ensure_ascii=False))
        return 2


def multi_user() -> bool:
    return os.environ.get("LUMI_MULTI_USER", "off").strip().casefold() == "on"


def open_hub(settings: ConsumerSettings) -> UserHub:
    """Per-name services: <db dir>/users/<key>.sqlite3 (+ .graph.sqlite3), sharing one model gateway."""
    import dataclasses
    gateway = settings.gateway()
    users = settings.db.parent / "users"
    users.mkdir(parents=True, exist_ok=True)

    def factory(key: str) -> ConsumerService:
        return dataclasses.replace(settings, db=users / f"{key}.sqlite3", user_id=f"lumi-{key}").open_service(gateway=gateway)
    return UserHub(factory, idle=float(os.environ.get("LUMI_USER_IDLE", "1800")),
                   limit=int(os.environ.get("LUMI_MAX_USERS", "20")))


def serve(settings: ConsumerSettings) -> int:
    hub = open_hub(settings) if multi_user() else None
    with settings.open_service() as service:
        server = make_server(service, settings.port, hub)
        print(f"LUMI consumer: http://127.0.0.1:{server.server_port} (provider={settings.provider}, engine={settings.engine})", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
            if hub is not None:
                hub.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
