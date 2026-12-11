"""LUMI mock: the real LUMI screen, fed with a recorded session instead of the real engine.

No API key, no model, no catalog database, no extra packages (Python standard library only).
The tape in tapes/<name>.json holds every answer the real engine gave when the scenario was
recorded; this server hands them out again, one step at a time, as the same buttons are pressed.

    python scripts/lumi-mock/mock_server.py [tape name or path] [--port 8795] [--speed 1.0]

Open http://127.0.0.1:8795 . Reloading the page starts the scenario again.
"""
from __future__ import annotations

import argparse, copy, json, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

HERE = Path(__file__).resolve().parent
IMAGES, TAPES = HERE / "images", HERE / "tapes"
# The screen files: a "web" copy beside this file if there is one, else the repository's own LUMI screen.
WEB = HERE / "web" if (HERE / "web" / "consumer.html").is_file() else HERE.parents[1] / "src" / "stylemate_memory"
# Screen files are served by type from WEB, so new assets of the real screen (scripts, images, fonts) need no change here.
ASSET_TYPES = {".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".png": "image/png",
               ".jpg": "image/jpeg", ".webp": "image/webp", ".svg": "image/svg+xml", ".woff2": "font/woff2"}
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
MARK = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳"
REPLY_WAIT_S = 0.5   # cards are up, LUMI's sentence still being "written"
EDIT_WAIT_S = 0.25   # a panel edit settles almost at once
DEFAULT_WAIT_S = 5.0


def say(*parts: object) -> None:
    print(*parts, flush=True)


def state_of(body):
    if isinstance(body, dict):
        inner = body.get("state", body)
        if isinstance(inner, dict) and "state_version" in inner:
            return inner
    return None


def set_id(state) -> str | None:
    return ((state or {}).get("graph") or {}).get("set_id")


def kind_of(request) -> tuple:
    action = (request or {}).get("action") or {}
    edit = action.get("edit") or {}
    sub = action.get("action") or action.get("operation") or ("save" if action.get("mode") == "save" else None)
    return (action.get("op"), sub, edit.get("operation"))


def typed_text(request) -> str | None:
    action = (request or {}).get("action") or {}
    text = action.get("text") if isinstance(action.get("text"), str) else (request or {}).get("text")
    return text.strip() if isinstance(text, str) and text.strip() else None


class Tape:
    """The recorded exchanges, grouped as: the first screen, then one entry per POST with the states that followed."""

    def __init__(self, path: Path) -> None:
        data = json.loads(path.read_text(encoding="utf-8"))
        self.scenario = data.get("scenario") or {}
        entries = data["tape"]
        self.initial = next(state_of(e["response"]) for e in entries if e["method"] == "GET" and state_of(e["response"]))
        self.posts: list[dict] = []
        self.speed = 1.0
        for index, e in enumerate(entries):
            if e["method"] == "POST":
                self.posts.append({"index": index, "path": e["path"], "request": e["request"], "status": e["status"],
                                   "response": e["response"], "follow": []})
            elif self.posts and state_of(e["response"]):
                self.posts[-1]["follow"].append(state_of(e["response"]))
        steps, marks = self.scenario.get("steps") or [], data.get("marks") or []
        previous = self.initial
        for post in self.posts:
            final = post["follow"][-1] if post["follow"] else state_of(post["response"]) or previous
            post["final"] = final
            post["screen"] = bool(final and set_id(final) and set_id(final) != set_id(previous))
            post["talk"] = post["path"] == "/api/talk"
            step = max((m["step"] for m in marks if m["tape_index"] <= post["index"]), default=None)
            post["step"] = step
            post["wait_s"] = float((steps[step].get("wait_s") if step is not None and step < len(steps) else None) or DEFAULT_WAIT_S)
            previous = final or previous

    def cue(self, k: int) -> str:
        if k >= len(self.posts):
            return "끝. 준비된 장면이 모두 나왔어요. 다시 찍으려면 브라우저에서 F5."
        post = self.posts[k]
        op, action, edit = kind_of(post["request"])
        text = typed_text(post["request"])
        act = ((post["request"] or {}).get("action") or {})
        if op == "start_request":
            who = {"women": "여성", "men": "남성"}.get(act.get("gender"), "성별")
            garment = {"Top": "상의", "Bottom": "하의", "Outer": "아우터", "Skirt": "스커트"}.get(((act.get("targets") or [{}])[0]).get("garment_type"), "품목")
            return f"첫 화면에서 ‘{who}’ 누르고 입력 →  {text}   (옷 종류를 물으면 ‘{garment}’ 누르기)"
        before = self.posts[k - 1]["final"] if k else self.initial
        shown = [e for e in ((before or {}).get("graph") or {}).get("chat", []) if e.get("role") == "lumi" and e.get("kind") == "cards"]
        cards = (shown[-1].get("cards") or []) if shown else []

        def where(ids, field):
            spots = [str(n + 1) for n, c in enumerate(cards) if c.get(field) in ids]
            return ("·".join(spots) + "번째 옷") if spots else "옷"
        if op == "product_action" and action == "request":
            return f"방금 나온 {where(act.get('product_ids') or [], 'product_id')} 사진을 눌러 지정(✓) → 채팅창에 입력 →  {text}"
        if op == "product_action" or (op == "grid_feedback" and action == "save"):
            ids = act.get("product_ids") or [x.get("candidate_id") for x in act.get("selections") or []]
            return f"방금 나온 {where(ids, 'product_id' if act.get('product_ids') else 'candidate_id')}의 하트(♡) 누르기"
        if post["talk"] or op in ("grid_feedback", "submit_feedback"):
            return f"채팅창에 입력 →  {text}"
        if op == "adjust_intent" and action == "panel_edit":
            value = (act.get("edit") or {}).get("value")
            items = (((before or {}).get("graph") or {}).get("understanding") or {}).get("items") or []
            item = next((i for i in items if act.get("key") in ([i.get("key")] + (i.get("member_keys") or []))), None)
            if item:
                value = next((c["label"] for c in item.get("choices") or [] if c.get("value") == value), value)
                name = item.get("chip_label") or item.get("label") or ""
                what = {"confirm": f"‘{name}’의 ‘맞아요’ 누르기", "replace": f"‘{name}’ 옆 연필(수정) → ‘{value}’ 고르고 저장",
                        "remove": f"‘{name}’ × 로 지우기"}.get(edit, edit)
                return f"오른쪽 ‘이해한 것’ 패널: {what}"
            what = {"confirm": "‘맞아요’ 누르기", "replace": f"연필(수정) → 값을 ‘{value}’(으)로 바꾸고 저장", "remove": "× 로 지우기"}.get(edit, edit)
            return f"오른쪽 ‘이해한 것’ 패널: {what}"
        if op == "explore":
            return "오른쪽 패널의 ‘이 조건으로 다시 찾기’ 누르기"
        return f"동작: {op} {action or ''}"

    def expect(self, k: int) -> str:
        """What the screen does after step k, in one line."""
        post = self.posts[k]
        op, action, edit = kind_of(post["request"])
        if post["screen"]:
            entries = [e for e in post["final"]["graph"].get("chat", []) if e.get("role") == "lumi" and e.get("kind") == "cards"]
            cards = len(entries[-1].get("cards") or []) if entries else 0
            said = ((entries[-1].get("natural") or {}).get("text") or "") if entries else ""
            said = said if len(said) <= 34 else said[:33] + "…"
            seconds = round(post["wait_s"] * self.speed + REPLY_WAIT_S * self.speed + 0.6)  # + the page's ~0.65 s polling
            return f"약 {max(seconds, 1)}초 뒤 옷 {cards}벌 + LUMI 한마디 “{said}”"
        if post["talk"]:
            return "LUMI가 말로 답해요"
        if op == "product_action" or (op == "grid_feedback" and action == "save"):
            return f"하트가 채워지고 ‘후보함’ 숫자가 {len(post['final']['graph'].get('shortlist') or [])}이 돼요"
        if op == "adjust_intent" and action == "panel_edit":
            return {"confirm": "그 조건이 ‘원하는 것’으로 올라가요",
                    "replace": "패널의 값이 바뀌고 ‘바꾼 조건으로 다시 찾아볼까요?’가 떠요",
                    "remove": "패널에서 그 조건이 지워져요"}.get(edit, "패널이 바뀌어요")
        return "화면이 바뀌어요"

    def optional(self, k: int) -> bool:
        return kind_of(self.posts[k]["request"]) == ("adjust_intent", "panel_edit", "confirm")


class Session:
    def __init__(self, tape: Tape, speed: float) -> None:
        self.tape, self.speed, self.lock = tape, speed, threading.Lock()
        tape.speed = speed
        self.reset(quiet=True)

    def reset(self, quiet: bool = False) -> None:
        again = not quiet and getattr(self, "k", 0) > 0
        self.k, self.at, self.swaps = 0, 0.0, []
        if again:
            say("\n[mock] 처음부터 다시 시작합니다.")
        if quiet or again:
            self.overview()
            self.next_up()

    def overview(self) -> None:
        tape = self.tape
        say("")
        say(f"──── 시나리오: {tape.scenario.get('title') or '녹화본'} ─── 이 순서대로 하면 돼요 ────")
        for k in range(len(tape.posts)):
            say(f" {MARK[k]} {tape.cue(k)}{'   (건너뛰어도 돼요)' if tape.optional(k) else ''}")
            say(f"      → {tape.expect(k)}")
        say("─" * 60)

    def next_up(self) -> None:
        k = self.k
        if k >= len(self.tape.posts):
            say(f"[mock] {self.tape.cue(k)}")
            return
        say(f"[mock] ▶ 지금 할 차례 {MARK[k]}: {self.tape.cue(k)}{'   (건너뛰어도 돼요)' if self.tape.optional(k) else ''}")
        say(f"[mock]      → {self.tape.expect(k)}")

    def render(self, body):
        """Recorded ids and typed sentences are swapped for the ones this browser session actually sent."""
        text = json.dumps(body, ensure_ascii=False)
        for old, new in self.swaps:
            text = text.replace(old, new)
        return text.encode("utf-8")

    def state(self):
        with self.lock:
            if self.k == 0:
                return self.tape.initial
            post = self.tape.posts[self.k - 1]
            elapsed = time.monotonic() - self.at
            final = post["final"]
            if post["talk"]:
                return final
            if not post["screen"]:
                return final if elapsed >= EDIT_WAIT_S else (state_of(post["response"]) or final)
            wait = post["wait_s"] * self.speed
            if elapsed < wait:
                running = next((s for s in post["follow"] if s.get("operation") == "running"), None)
                return with_new_words(running or state_of(post["response"]) or final, final)
            if elapsed < wait + REPLY_WAIT_S * self.speed:
                pending = copy.deepcopy(final)
                cards = [e for e in pending["graph"].get("chat", []) if e.get("role") == "lumi" and e.get("kind") == "cards"]
                if cards and (cards[-1].get("natural") or {}).get("text"):
                    cards[-1]["natural"] = {"pending": True}
                return pending
            return final

    def post(self, path: str, request) -> tuple[int, object]:
        with self.lock:
            posts, want = self.tape.posts, kind_of(request)
            match = None
            for j in range(self.k, len(posts)):
                same_step = posts[j]["step"] == posts[self.k]["step"]
                if posts[j]["path"] == path and kind_of(posts[j]["request"]) == want:
                    match = j
                    break
                if not same_step or kind_of(posts[j]["request"])[:2] != ("adjust_intent", "panel_edit"):
                    break  # only optional panel edits may be skipped, and only inside the step being played
            if match is None:
                say(f"[mock] (대본에 없는 동작이라 화면은 그대로 둡니다: {want[0]} {want[1] or ''})")
                self.next_up()
                if path == "/api/talk":
                    return 200, {"route": "search", "message": "", "suggest": "", "garment": None, "gender": None}
                return 200, {"outcome": "noop", "state": self._now_unlocked(), "error": None}
            post = posts[match]
            recorded, live = post["request"] or {}, request or {}
            if recorded.get("command_id") and live.get("command_id") and recorded["command_id"] != live["command_id"]:
                self.swaps.append((recorded["command_id"], str(live["command_id"])))
            old, new = typed_text(recorded), typed_text(live)
            if old and new and old != new:
                self.swaps.append((json.dumps(old, ensure_ascii=False), json.dumps(new, ensure_ascii=False)))
            skipped = "".join(MARK[j] for j in range(self.k, match))
            self.k, self.at = match + 1, time.monotonic()
            say(f"[mock] {MARK[match]} 완료" + (f"  ({skipped} 건너뜀)" if skipped else ""))
            self.next_up()
            return post["status"], post["response"]

    def _now_unlocked(self):
        if self.k == 0:
            return self.tape.initial
        return self.tape.posts[self.k - 1]["final"]


def with_new_words(working, final):
    """While LUMI "works", the words just sent already show as a bubble (the recording engine was too fast to catch it)."""
    chat_now = ((working or {}).get("graph") or {}).get("chat")
    chat_end = ((final or {}).get("graph") or {}).get("chat")
    if chat_now is None or not chat_end:
        return working
    have = {e.get("id") for e in chat_now}
    fresh = [e for e in chat_end if e.get("role") == "user" and e.get("id") not in have]
    if not fresh:
        return working
    shown = copy.deepcopy(working)
    shown["graph"]["chat"] = chat_now + fresh
    return shown


def asset_file(url_path: str) -> Path | None:
    name = unquote(url_path).lstrip("/")
    if not name or ".." in name or "\\" in name or name.startswith(("/", ".")) or Path(name).suffix.lower() not in ASSET_TYPES:
        return None
    path = (WEB / name).resolve()
    return path if path.is_file() and WEB.resolve() in path.parents else None


def image_file(image_id: str) -> Path | None:
    for ext in (".jpg", ".jpeg", ".png", ".webp"):
        path = IMAGES / (image_id + ext)
        if path.is_file():
            return path
    return None


def make_handler(session: Session):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format, *args):
            pass

        def _send(self, status, body, content_type="application/json; charset=utf-8", rendered=False):
            data = body if isinstance(body, bytes) else (session.render(body) if rendered else json.dumps(body, ensure_ascii=False).encode("utf-8"))
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", CSP)
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_GET(self):
            url = urlsplit(self.path)
            try:
                if url.path in ("/", "/index.html", "/consumer.html"):
                    html = (WEB / "consumer.html").read_text(encoding="utf-8")
                    html = html.replace('data-adapter="fixture"', 'data-adapter="http"').replace("./consumer.js", "./consumer-http.js")
                    session.reset()
                    self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
                elif asset_file(url.path) is not None:
                    path = asset_file(url.path)
                    self._send(200, path.read_bytes(), ASSET_TYPES[path.suffix.lower()])
                elif url.path == "/api/state":
                    self._send(200, session.state(), rendered=True)
                elif url.path.startswith("/api/images/"):
                    image_id = unquote(url.path[len("/api/images/"):])
                    path = None if ("/" in image_id or "\\" in image_id or ".." in image_id) else image_file(image_id)
                    if path is None:
                        self._send(404, {"error": {"code": "not_found"}})
                    else:
                        mime = {".png": "image/png", ".webp": "image/webp"}.get(path.suffix.lower(), "image/jpeg")
                        self._send(200, path.read_bytes(), mime)
                else:
                    self._send(404, {"error": {"code": "not_found"}})
            except OSError:
                self._send(500, {"error": {"code": "storage_failed"}})

        def do_POST(self):
            try:
                length = int(self.headers.get("Content-Length") or 0)
                request = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            except (ValueError, UnicodeError):
                self._send(400, {"error": {"code": "invalid_input"}})
                return
            if self.path not in ("/api/command", "/api/talk"):
                self._send(404, {"error": {"code": "not_found"}})
                return
            status, body = session.post(self.path, request)
            self._send(status, body, rendered=True)

    return Handler


def main() -> int:
    parser = argparse.ArgumentParser(description="LUMI mock (recorded scenario replay)")
    parser.add_argument("tape", nargs="?", default="date")
    parser.add_argument("--port", type=int, default=8795)
    parser.add_argument("--speed", type=float, default=1.0, help="wait multiplier: 0.5 = twice as fast, 2 = twice as slow")
    args = parser.parse_args()
    path = Path(args.tape)
    if not path.is_file():
        path = TAPES / f"{args.tape}.json"
    if not path.is_file():
        say(f"[mock] 테이프 파일을 찾지 못했어요: {path}")
        say("[mock] 있는 테이프:", ", ".join(p.stem for p in sorted(TAPES.glob("*.json"))) or "(없음)")
        return 2
    tape = Tape(path)
    say(f"[mock] LUMI 목업 — 시나리오: {tape.scenario.get('title') or path.stem}  (API 키·모델 없이 녹화본을 순서대로 보여 줍니다)")
    say(f"[mock] 주소: http://127.0.0.1:{args.port}   (새로고침하면 처음부터, 이 창에서 Ctrl+C 로 종료)")
    session = Session(tape, args.speed)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(session))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
