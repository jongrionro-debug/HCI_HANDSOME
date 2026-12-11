"""Play a tape's scenario against a running mock_server.py like a person would, and check every screen.

    python check_mock.py <mock url> <shots dir> <tape.json> [loose]

"loose" types the sentences with small changes and skips the optional "맞아요" step.
"""
import json, sys, time
from pathlib import Path
from playwright.sync_api import sync_playwright

URL, shots = sys.argv[1].rstrip("/"), Path(sys.argv[2]); shots.mkdir(parents=True, exist_ok=True)
scenario = json.loads(Path(sys.argv[3]).read_text(encoding="utf-8"))["scenario"]
loose = len(sys.argv) > 4 and sys.argv[4] == "loose"
problems = []


def check(ok, what):
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        problems.append(what)


def photos(page):
    return page.evaluate("""() => { const imgs = [...document.querySelectorAll('.c-thread .c-card img')].filter(i => i.src.includes('/api/images/'));
      return { n: imgs.length, loaded: imgs.filter(i => i.complete && i.naturalWidth > 0).length,
               last4: imgs.slice(-4).map(i => decodeURIComponent(i.src.split('/api/images/')[1].split('?')[0]).replace(/-0$/, '')) }; }""")


def panel(page):
    return page.evaluate("() => [...document.querySelectorAll('.c-understanding .c-val')].map(e => e.textContent.trim())")


def wait_for(page, fn, seconds, what):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if fn():
            return True
        page.wait_for_timeout(100)
    check(False, "timed out: " + what)
    return False


def screen(page, n, step, t, total):
    wait_for(page, lambda: photos(page)["n"] >= total, 15, f"step {n}: cards")
    wait_for(page, lambda: step["reply"] in page.inner_text(".c-thread"), 8, f"step {n}: LUMI's sentence")
    took = round(time.monotonic() - t, 1)
    page.wait_for_timeout(700); page.screenshot(path=str(shots / f"{n}_done.png"))
    c = photos(page)
    check(c["loaded"] == total and c["last4"] == step["products"], f"step {n}: the 4 scripted photos, loaded, in order ({took} s)")
    check(took <= 3.2, f"step {n}: shown within about 3 s ({took} s)")


with sync_playwright() as pw:
    browser = pw.chromium.launch(args=["--disable-background-networking"])
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    errors = []
    page.on("console", lambda m: errors.append(m.text[:200]) if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append(str(e)[:200]))
    page.goto(URL + "/"); page.wait_for_timeout(1200)
    total = saved = 0
    for n, step in enumerate(scenario["steps"], 1):
        said = step.get("say", "")
        typed = said.replace(".", "!").replace("줘", "주세요") if loose and step["kind"] != "start" else said
        if step["kind"] == "start":
            page.click(f'[data-action="home-gender"][data-gender="{scenario["gender"]}"]')
            page.click("#home-text"); page.keyboard.type(said, delay=20); page.keyboard.press("Enter"); page.wait_for_timeout(800)
            chip = page.locator(f'[data-action="scope-garment"][data-garment="{scenario["garment"]}"]')
            check(chip.count() == 1, "step 1: asks which garment")
            t = time.monotonic(); chip.first.click(); total += 4
            page.wait_for_timeout(600); page.screenshot(path=str(shots / f"{n}_working.png"))
            screen(page, n, step, t, total)
        elif step["kind"] == "say":
            for pid in step.get("select") or []:
                page.locator(f'[data-action="object-reference"][data-product="{pid}"]').last.click(); page.wait_for_timeout(300)
            if step.get("select"):
                check("대화 대상" in page.inner_text("#feedback-form"), f"step {n}: the picked photo shows as 대화 대상")
                page.screenshot(path=str(shots / f"{n}_selected.png"))
            page.click("#free-text"); page.keyboard.type(typed, delay=15); t = time.monotonic(); page.keyboard.press("Enter"); total += 4
            screen(page, n, step, t, total)
            check(typed in page.inner_text(".c-thread"), f"step {n}: the bubble shows exactly what was typed")
        elif step["kind"] == "panel":
            for edit in step["edits"]:
                if edit["op"] == "confirm":
                    if loose:
                        continue
                    page.locator('[data-action="guess-yes"]').first.click(); page.wait_for_timeout(1200)
                elif edit["op"] == "replace":
                    before = panel(page)
                    key = page.evaluate('f => document.querySelector(".c-understanding .c-ftile[data-feature=" + JSON.stringify(f) + "] .c-condition")?.dataset.intentKey', edit["feature"])
                    page.click(f'[data-action="panel-editor"][data-panel-key="{key}"]'); page.wait_for_timeout(300)
                    page.select_option("#panel-value", edit["to"]); page.wait_for_timeout(200); page.screenshot(path=str(shots / f"{n}_editing.png"))
                    page.click('[data-form="panel-edit"] button[type="submit"]'); page.wait_for_timeout(1500)
                    check(panel(page) != before and "바꾼 조건으로 다시 찾아볼까요" in page.inner_text(".c-understanding"), f"step {n}: the panel shows the edit and offers a new search")
            page.screenshot(path=str(shots / f"{n}_edited.png"))
            t = time.monotonic(); page.click('[data-action="panel-search"]'); total += 4
            screen(page, n, step, t, total)
        elif step["kind"] == "save":
            page.locator(f'.c-heart[data-product="{step["product"]}"]').last.click(); page.wait_for_timeout(1800)
            page.screenshot(path=str(shots / f"{n}_saved.png"))
            check(page.locator(f'.c-heart[data-product="{step["product"]}"][aria-pressed="true"]').count() >= 1, f"step {n}: the heart is filled")
            saved += 1
            check(page.locator('.c-tab .c-badge').first.inner_text().strip() == str(saved), f"step {n}: 후보함 shows {saved}")
    print("  panel at the end:", panel(page))
    if saved:  # the shortlist sheet and its shop links work without the server
        page.click('[data-action="side-tab"][data-tab="t"]'); page.wait_for_timeout(500)
        page.click('[data-action="tray-view"]'); page.wait_for_timeout(700); page.screenshot(path=str(shots / "library.png"))
        links = page.eval_on_selector_all('.c-library a[href^="https://www.29cm.co.kr/products/"]', 'a => a.map(x => x.href)')
        check(len(links) == saved, f"후보함 sheet: {saved} items, each with its 29CM link {links}")
        page.click('#c-library-close'); page.wait_for_timeout(400)
    page.click("#free-text"); page.keyboard.type("검정색으로도 보여줘", delay=10); page.keyboard.press("Enter"); page.wait_for_timeout(2000)
    check(photos(page)["n"] == total, "an unscripted message leaves the cards as they are")
    check(not errors, f"no console errors {errors[:3]}")
    page.reload(); page.wait_for_timeout(1200)
    check(page.locator("#home-text").count() == 1, "reload returns to the start screen")
    browser.close()
print("PROBLEMS:", problems if problems else "none")
