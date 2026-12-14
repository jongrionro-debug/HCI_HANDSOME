"""Consumer entry point: loopback by default, or the same Wi-Fi with --lan. No directory listing or public user API."""

from __future__ import annotations

import argparse
from collections import OrderedDict
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import ipaddress
import re
import secrets
import socket
import sqlite3
import threading
from typing import Any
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


DEVICE_COOKIE = "lumi_device"
DEVICE_RE = re.compile(r"[A-Za-z0-9_-]{22}")


class DevicePool:
    """--lan: one ConsumerService per phone (cookie), so people on the same Wi-Fi never share a conversation.

    Each device gets its own memory/graph DB beside the configured one; the catalog, the model gateway and
    the SigLIP index (graph/vision.load is shared per file) are shared. Past `limit` devices the least recently
    used idle session is closed; its DB stays, so that phone resumes after the start screen."""

    def __init__(self, open_service: Any, limit: int = 12) -> None:
        self._open = open_service  # device id -> ConsumerService
        self._limit = limit
        self._services: OrderedDict[str, ConsumerService] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, device: str) -> ConsumerService:
        with self._lock:
            service = self._services.get(device)
            if service is not None:
                self._services.move_to_end(device)
                return service
            if len(self._services) >= self._limit:
                idle = next((d for d, s in self._services.items() if not s._jobs), None)
                if idle is None:
                    raise StyleMateError("provider_unavailable", "지금 접속한 사람이 많아요. 잠시 뒤 다시 열어 주세요.")
                threading.Thread(target=self._services.pop(idle).close, daemon=True).start()
            service = self._services[device] = self._open(device)
            return service

    def close(self) -> None:
        with self._lock:
            for service in self._services.values():
                service.close()
            self._services.clear()


def _lan_host(host: str, port: int) -> bool:
    """Host header a phone on the same network may send: a private/loopback IP or a .local / localhost name."""
    name, sep, given = host.rpartition(":")
    if not sep or given != str(port):
        return False
    if name in ("localhost",) or (name.endswith(".local") and re.fullmatch(r"[A-Za-z0-9.-]+", name)):
        return True
    try:
        ip = ipaddress.ip_address(name.strip("[]"))
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback  # public names stay out (DNS rebinding)


def lan_addresses() -> list[str]:
    """This machine's private IPv4 addresses (for the printed phone URL)."""
    found: list[str] = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("10.255.255.255", 1))  # no packet is sent; picks the outgoing interface
            found.append(probe.getsockname()[0])
    except OSError:
        pass
    try:
        found += [a[4][0] for a in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)]
    except OSError:
        pass
    return [a for a in dict.fromkeys(found) if ipaddress.ip_address(a).is_private and not ipaddress.ip_address(a).is_loopback]


def make_server(service: ConsumerService | DevicePool, port: int = 8766, *, lan: bool = False) -> ThreadingHTTPServer:
    root = Path(__file__).parent
    pool = service if isinstance(service, DevicePool) else None

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            pass

        def _allowed(self) -> bool:
            hosts = self.headers.get_all("Host", [])
            origins = self.headers.get_all("Origin", [])
            allowed = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
            ok_host = len(hosts) == 1 and (hosts[0] in allowed or (lan and _lan_host(hosts[0], self.server.server_port)))
            return ok_host and len(origins) <= 1 and (not origins or origins[0] == "http://" + hosts[0])

        def _device(self, *, issue: bool = False) -> str | None:
            """The phone's id from its cookie; the entry page issues one when missing (LAN mode only)."""
            for header in self.headers.get_all("Cookie", []):
                for part in header.split(";"):
                    name, _, value = part.strip().partition("=")
                    if name == DEVICE_COOKIE and DEVICE_RE.fullmatch(value):
                        return value
            if issue:
                self._new_device = secrets.token_urlsafe(16)
                return self._new_device
            return None

        def _service(self) -> ConsumerService:
            if pool is None:
                return service  # type: ignore[return-value]
            device = self._device()
            if device is None:
                raise StyleMateError("request_expired", "처음 화면을 다시 열어 주세요.")
            return pool.get(device)

        def _send(self, status: int, body: Any, content_type: str = "application/json; charset=utf-8") -> None:
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if getattr(self, "_new_device", None):
                self.send_header("Set-Cookie", f"{DEVICE_COOKIE}={self._new_device}; Path=/; Max-Age=2592000; HttpOnly; SameSite=Strict")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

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
                    if pool is not None:
                        self._device(issue=True)
                    html = (root / "consumer.html").read_text(encoding="utf-8")
                    html = html.replace('data-adapter="fixture"', 'data-adapter="http"').replace('./consumer.js', './consumer-http.js')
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
                    data, mime = self._service().image(image_id, int(query["version"][0]))
                    self._send(200, data, mime)
                else:
                    self._fail(404, "not_found")
            except StyleMateError as exc:
                self._send(404 if exc.code == "not_found" else 409 if exc.code in ("stale_context", "version_conflict", "request_expired") else 400,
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
                if self.path == "/api/talk":
                    try:
                        self._send(200, self._service().talk(_decode(data)))
                    except StyleMateError as exc:
                        self._send(503 if exc.code == "provider_unavailable" else 400, {"error": _error(exc)})
                    return
                try:
                    result = self._service().command(_decode(data))
                except StyleMateError as exc:
                    self._send(409 if exc.code == "request_expired" else 503, {"error": _error(exc)})
                    return
                status = 400 if result["outcome"] == "rejected" else 202 if result["outcome"] == "accepted" else 200
                if result["error"] and result["error"]["code"] in ("version_conflict", "stale_context", "idempotency_conflict"):
                    status = 409
                self._send(status, result)
            except (ValueError, UnicodeError, RecursionError, TimeoutError):
                self._fail(400, "invalid_input")
            except (OSError, sqlite3.Error, RuntimeError):
                self._fail(500, "storage_failed")

    return _Server(("0.0.0.0" if lan else "127.0.0.1", port), Handler)


class _Server(ThreadingHTTPServer):
    # The default listen backlog (5) drops connections when a few phones load the page at once
    # (each opens several asset requests): a script or /api/talk then fails with a socket error.
    request_queue_size = 128
    daemon_threads = True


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
    parser.add_argument("--port", type=int, help="포트 (STYLEMATE_PORT; 기본 8766)")
    parser.add_argument("--lan", action="store_true",
                        help="같은 Wi-Fi의 휴대폰도 접속(0.0.0.0, 사설 IP Host만 허용, 기기별 대화 분리). 로그인 없음")
    args = parser.parse_args(argv)
    try:
        settings = ConsumerSettings.from_options(args)
        return serve(settings, lan=args.lan)
    except StyleMateError as exc:
        print(json.dumps({"error": _error(exc)}, ensure_ascii=False))
        return 2
    except (OSError, sqlite3.Error, ValueError):
        print(json.dumps({"error": _error(StyleMateError("storage_failed"))}, ensure_ascii=False))
        return 2


def serve(settings: ConsumerSettings, *, lan: bool = False) -> int:
    if lan:
        return serve_lan(settings)
    with settings.open_service() as service:
        server = make_server(service, settings.port)
        print(f"LUMI consumer: http://127.0.0.1:{server.server_port} (provider={settings.provider}, engine={settings.engine})", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
    return 0


def serve_lan(settings: ConsumerSettings) -> int:
    gateway = settings.gateway()
    def open_device(device: str) -> ConsumerService:
        db = settings.db.with_name(f"{settings.db.stem}-{device}{settings.db.suffix}")
        return replace(settings, db=db, user_id=f"device-{device[:8]}").open_service(gateway=gateway)
    pool = DevicePool(open_device)
    server = make_server(pool, settings.port, lan=True)
    urls = [f"http://{ip}:{server.server_port}" for ip in lan_addresses()]
    print(f"LUMI consumer (LAN): http://127.0.0.1:{server.server_port}  phones on this Wi-Fi: {', '.join(urls) or '(no private IP found)'} "
          f"(provider={settings.provider}, engine={settings.engine})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        pool.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
