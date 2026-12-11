"""Drive the real page through a scenario against engine_server.py and save the tape that mock_server.py replays.

  python record.py <scenario.json> <engine url> <out tape.json> [shots dir] [max steps]
"""
import json, sys, time
from pathlib import Path
from playwright.sync_api import sync_playwright

scenario = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
URL, out = sys.argv[2].rstrip("/"), Path(sys.argv[3])
shots = Path(sys.argv[4]) if len(sys.argv) > 4 else None
limit = int(sys.argv[5]) if len(sys.argv) > 5 else 99
if shots:
    shots.mkdir(parents=True, exist_ok=True)
GARMENT_KO = {"Outer": "아우터", "Top": "상의", "Bottom": "하의", "Skirt": "스커트"}
tape, t0 = [], time.monotonic()


def on_response(r):
    path = r.url.replace(URL, "")
    if not path.startswith("/api/") or path.startswith("/api/images"):
        return
    try:
        body = r.json()
    except Exception:
        body = None
    post = r.request.post_data
    tape.append({"t": round((time.monotonic() - t0) * 1000), "method": r.request.method, "path": path.split("?")[0],
                 "request": json.loads(post) if post else None, "status": r.status, "response": body})


def last_state():
    for e in reversed(tape):
        s = e["response"]
        if isinstance(s, dict):
            s = s.get("state", s)
            if isinstance(s, dict) and "graph" in s:
                return s
    return None


def settled(s, set_before):
    if not s or s.get("operation") != "idle" or not s.get("graph"):
        return False
    g = s["graph"]
    if any((e.get("natural") or {}).get("pending") for e in g.get("chat", [])):
        return False
    return g.get("set_id") and g.get("set_id") != set_before


def wait_screen(page, set_before, seconds=240):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        page.wait_for_timeout(400)
        if settled(last_state(), set_before):
            page.wait_for_timeout(1500)
            return
    raise SystemExit("timed out waiting for the next screen")


def shot(page, name):
    if shots:
        page.screenshot(path=str(shots / f"{name}.png"))


with sync_playwright() as pw:
    browser = pw.chromium.launch(args=["--disable-background-networking"])
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    page.on("response", on_response)
    page.on("console", lambda m: print("console:", m.text[:300]) if m.type == "error" else None)
    page.goto(URL + "/"); page.wait_for_timeout(1500); shot(page, "00_home")
    marks = []
    for n, step in enumerate(scenario["steps"][:limit]):
        before = (last_state() or {}).get("graph", {}).get("set_id") if last_state() and last_state().get("graph") else None
        marks.append({"step": n, "kind": step["kind"], "tape_index": len(tape)})
        if step["kind"] == "start":
            page.click(f'[data-action="home-gender"][data-gender="{scenario["gender"]}"]')
            page.fill("#home-text", step["say"]); page.wait_for_timeout(400); shot(page, f"{n + 1:02}_a_typed")
            page.keyboard.press("Enter"); page.wait_for_timeout(1200)
            chip = page.locator(f'[data-action="scope-garment"][data-garment="{scenario["garment"]}"]')
            if chip.count():
                shot(page, f"{n + 1:02}_b_garment"); chip.first.click()
        elif step["kind"] in ("say", "talk"):
            for k, pid in enumerate(step.get("select") or []):  # 사진을 눌러 대화 대상으로 지정
                page.locator(f'[data-action="object-reference"][data-product="{pid}"]').last.click()
                page.wait_for_timeout(500); shot(page, f"{n + 1:02}_s_selected{k}")
            page.fill("#free-text", step["say"]); page.wait_for_timeout(400); shot(page, f"{n + 1:02}_a_typed")
            page.keyboard.press("Enter")
        elif step["kind"] == "panel":
            for k, edit in enumerate(step["edits"]):
                items = last_state()["graph"]["understanding"]["items"]
                item = next(i for i in items if i.get("feature") == edit["feature"] and (edit.get("from") is None or edit["from"] in (i.get("values") or [])))
                key = item["key"]
                if edit["op"] == "replace":
                    page.click(f'[data-action="panel-editor"][data-panel-key="{key}"]'); page.wait_for_timeout(500)
                    page.select_option("#panel-value", edit["to"]); page.wait_for_timeout(400); shot(page, f"{n + 1:02}_a_edit{k}")
                    page.click('[data-form="panel-edit"] button[type="submit"]')
                elif edit["op"] == "confirm":
                    page.click(f'[data-action="guess-yes"][data-panel-key="{key}"]')
                elif edit["op"] == "remove":
                    page.click(f'[data-action="panel-command"][data-panel-op="remove"][data-panel-key="{key}"]')
                elif edit["op"] == "must":
                    page.click(f'[data-action="tile-must"][data-keys="{key}"]')
                page.wait_for_timeout(2500)
            shot(page, f"{n + 1:02}_b_edited")
            page.click('[data-action="panel-search"]')
        elif step["kind"] == "save":
            page.locator(f'.c-heart[data-product="{step["product"]}"]').last.click()
        if step["kind"] in ("talk", "save"):
            page.wait_for_timeout(4000)
        else:
            page.wait_for_timeout(900); shot(page, f"{n + 1:02}_c_working")
            wait_screen(page, before)
        shot(page, f"{n + 1:02}_z_done")
    browser.close()

out.write_text(json.dumps({"scenario": scenario, "marks": marks, "tape": tape}, ensure_ascii=False), encoding="utf-8")
print("tape entries:", len(tape), "->", out)
for e in tape:
    if e["method"] == "POST":
        a = (e["request"] or {}).get("action") or {}
        print(e["t"], e["path"], a.get("op"), a.get("action"), str(e["request"])[:160])
