"""Play the mock like a person would and check each screen. python check_mock.py <url> <shots dir> [variant]"""
import json, sys, time
from pathlib import Path
from playwright.sync_api import sync_playwright

URL, shots = sys.argv[1].rstrip("/"), Path(sys.argv[2]); shots.mkdir(parents=True, exist_ok=True)
variant = sys.argv[3] if len(sys.argv) > 3 else "exact"
problems = []


def check(ok, what):
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        problems.append(what)


def cards(page):
    return page.evaluate("""() => { const sets = [...document.querySelectorAll('.c-thread .c-row.lumi')];
      const imgs = [...document.querySelectorAll('.c-thread img')].filter(i => i.src.includes('/api/images/'));
      return { n: imgs.length, loaded: imgs.filter(i => i.complete && i.naturalWidth > 0).length, last4: imgs.slice(-4).map(i => i.src.split('/api/images/')[1].split('?')[0]) }; }""")


def panel(page):
    return page.evaluate("() => [...document.querySelectorAll('.c-understanding .c-val')].map(e => e.textContent.trim())")


def wait_for(page, fn, seconds, what):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if fn():
            return True
        page.wait_for_timeout(200)
    check(False, "timed out: " + what)
    return False


with sync_playwright() as pw:
    browser = pw.chromium.launch(args=["--disable-background-networking"])
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    errors = []
    page.on("console", lambda m: errors.append(m.text[:200]) if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append(str(e)[:200]))
    page.goto(URL + "/"); page.wait_for_timeout(1500); page.screenshot(path=str(shots / "0_home.png"))
    page.click('[data-action="home-gender"][data-gender="women"]')
    page.click("#home-text"); page.keyboard.type("데이트 때 입고 싶은 옷 찾아줘", delay=40)
    page.keyboard.press("Enter"); page.wait_for_timeout(900)
    chip = page.locator('[data-action="scope-garment"][data-garment="Top"]')
    check(chip.count() == 1, "garment chips asked after the first sentence")
    t = time.monotonic(); chip.first.click()
    page.wait_for_timeout(1000); page.screenshot(path=str(shots / "1_working.png"))
    check(page.locator(".c-thinking, .c-skeleton, [class*=skel]").count() > 0 or "고르는 중" in page.inner_text("body"), "step 1 shows the working state")
    wait_for(page, lambda: cards(page)["n"] >= 4, 20, "step 1 cards")
    print("  step 1 cards after", round(time.monotonic() - t, 1), "s")
    page.wait_for_timeout(300); page.screenshot(path=str(shots / "1_cards_reply_pending.png"))
    wait_for(page, lambda: "골고루 골라 봤어요" in page.inner_text(".c-thread"), 8, "step 1 reply sentence")
    print("  step 1 reply after", round(time.monotonic() - t, 1), "s")
    page.wait_for_timeout(800); page.screenshot(path=str(shots / "1_done.png"))
    c = cards(page); check(c["n"] == 4 and c["loaded"] == 4, f"step 1: 4 product photos loaded {c}")
    check(c["last4"] == ["29cm-4184227-0", "29cm-4338124-0", "29cm-4304450-0", "29cm-4319091-0"], "step 1: the scripted products, in order")
    check("데이트 때 입고 싶은" in panel(page), f"step 1 panel {panel(page)}")

    say2 = "포근한 니트가 좋겠어. 색은 아이보리 쪽으로, 로고 있는 건 빼 줘" if variant == "exact" else "포근한 니트가 좋겠어요! 색은 아이보리 쪽으로, 로고 있는건 빼줘"
    page.click("#free-text"); page.keyboard.type(say2, delay=30); t = time.monotonic(); page.keyboard.press("Enter")
    page.wait_for_timeout(1000); page.screenshot(path=str(shots / "2_working.png"))
    wait_for(page, lambda: cards(page)["n"] >= 8, 20, "step 2 cards")
    wait_for(page, lambda: "분위기가 조금씩 달라요" in page.inner_text(".c-thread"), 8, "step 2 reply sentence")
    print("  step 2 reply after", round(time.monotonic() - t, 1), "s")
    page.wait_for_timeout(800); page.screenshot(path=str(shots / "2_done.png"))
    c = cards(page); check(c["loaded"] == 8 and c["last4"] == ["29cm-3599064-0", "29cm-4309736-0", "29cm-3754805-0", "29cm-4359214-0"], f"step 2 products {c}")
    check(say2 in page.inner_text(".c-thread"), "step 2: the bubble shows exactly what was typed")
    p = panel(page); check(all(w in p for w in ["스웨터·니트", "포근함", "에크루", "로고", "밝은 톤"]), f"step 2 panel {p}")

    if variant == "exact":
        page.click('[data-action="guess-yes"]'); page.wait_for_timeout(1500)
    key = page.evaluate("() => [...document.querySelectorAll('.c-understanding .c-condition')].find(e => e.querySelector('.c-val')?.textContent.trim() === '에크루')?.dataset.intentKey")
    page.click(f'[data-action="panel-editor"][data-panel-key="{key}"]'); page.wait_for_timeout(400)
    page.select_option("#panel-value", "Pink"); page.wait_for_timeout(300); page.screenshot(path=str(shots / "3_editing.png"))
    page.click('[data-form="panel-edit"] button[type="submit"]'); page.wait_for_timeout(1800)
    page.screenshot(path=str(shots / "3_edited.png"))
    p = panel(page); check("분홍" in p and "에크루" not in p, f"step 3 panel after the edit {p}")
    check("바꾼 조건으로 다시 찾아볼까요" in page.inner_text(".c-understanding"), "step 3: the panel asks to search again")
    t = time.monotonic(); page.click('[data-action="panel-search"]'); page.wait_for_timeout(1000); page.screenshot(path=str(shots / "3_working.png"))
    wait_for(page, lambda: cards(page)["n"] >= 12, 20, "step 3 cards")
    wait_for(page, lambda: "분홍 니트로 바꿔 봤어요" in page.inner_text(".c-thread"), 8, "step 3 reply sentence")
    print("  re-search reply after", round(time.monotonic() - t, 1), "s")
    page.wait_for_timeout(800); page.screenshot(path=str(shots / "3_done.png"))
    c = cards(page); check(c["loaded"] == 12 and c["last4"] == ["29cm-3599066-0", "29cm-4349275-0", "29cm-4190123-0", "29cm-3623537-0"], f"step 3 products {c}")

    # things outside the script must leave the screen as it is
    page.click("#free-text"); page.keyboard.type("검정색으로도 보여줘", delay=20); page.keyboard.press("Enter"); page.wait_for_timeout(2500)
    page.screenshot(path=str(shots / "4_after_unscripted.png"))
    check(cards(page)["n"] == 12, "an unscripted message leaves the cards as they are")
    check(not errors, f"no console errors {errors[:3]}")
    page.reload(); page.wait_for_timeout(1500)
    check(page.locator("#home-text").count() == 1, "reload returns to the start screen")
    browser.close()
print("PROBLEMS:", problems if problems else "none")
