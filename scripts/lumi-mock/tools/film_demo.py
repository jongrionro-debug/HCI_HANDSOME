"""Film the `date` scenario on a running mock_server.py like a person using it: visible cursor, typing, pauses.

    python film_demo.py <mock url> <tape.json> <out dir>
    ffmpeg -i <out dir>/<page>.webm -vf "fps=30,format=yuv420p" -c:v libx264 -preset veryfast -crf 18 lumi_demo.mp4

The steps below follow scenarios/date.json; a new scenario needs its own sequence here.
The film ends on the click of "29CM에서 보기"; the shop page opens in a new tab, which this file does not film.
"""
import json, sys, time
from pathlib import Path
from playwright.sync_api import sync_playwright

URL = sys.argv[1].rstrip("/")
SC = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))["scenario"]
OUT = Path(sys.argv[3]); OUT.mkdir(parents=True, exist_ok=True)
for old in OUT.glob("*.webm"): old.unlink()

CURSOR = r"""
(() => {
  const add = () => {
    if (document.getElementById('__cur')) return;
    const s = document.createElement('style');
    s.textContent = `#__cur{position:fixed;left:0;top:0;width:26px;height:26px;z-index:2147483647;pointer-events:none;
      transform:translate(-3px,-2px);filter:drop-shadow(0 2px 3px rgba(0,0,0,.35));transition:none}
      .__ring{position:fixed;z-index:2147483646;pointer-events:none;width:14px;height:14px;margin:-7px 0 0 -7px;border-radius:50%;
      border:3px solid rgba(52,75,190,.85);animation:__r .55s ease-out forwards}
      @keyframes __r{from{transform:scale(.6);opacity:1}to{transform:scale(3.4);opacity:0}}`;
    document.head.appendChild(s);
    const c = document.createElement('div'); c.id = '__cur';
    c.innerHTML = '<svg width="26" height="26" viewBox="0 0 24 24"><path d="M3 2l7.5 19 2.6-7.9L21 10.5z" fill="#111" stroke="#fff" stroke-width="1.6" stroke-linejoin="round"/></svg>';
    document.body.appendChild(c);
    const pos = window.__curPos || [960, 540];
    c.style.left = pos[0] + 'px'; c.style.top = pos[1] + 'px';
  };
  document.addEventListener('mousemove', e => { window.__curPos = [e.clientX, e.clientY]; const c = document.getElementById('__cur');
    if (c) { c.style.left = e.clientX + 'px'; c.style.top = e.clientY + 'px'; } }, true);
  document.addEventListener('mousedown', e => { const r = document.createElement('div'); r.className = '__ring';
    r.style.left = e.clientX + 'px'; r.style.top = e.clientY + 'px'; document.body.appendChild(r); setTimeout(() => r.remove(), 600); }, true);
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', add); else add();
  new MutationObserver(add).observe(document.documentElement, {childList: true, subtree: true});
})();
"""

with sync_playwright() as pw:
    browser = pw.chromium.launch(args=["--disable-background-networking", "--font-render-hinting=none"])
    ctx = browser.new_context(viewport={"width": 1920, "height": 1080}, record_video_dir=str(OUT),
                              record_video_size={"width": 1920, "height": 1080})
    ctx.add_init_script(CURSOR)
    page = ctx.new_page()
    pos = [960, 600]
    marks = []
    t0 = time.monotonic()

    def mark(label):
        marks.append((round(time.monotonic() - t0, 2), label)); print(marks[-1], flush=True)

    def glide(x, y, ms=650):
        steps = max(12, int(ms / 16))
        page.mouse.move(x, y, steps=steps)
        pos[:] = [x, y]

    def to(locator, dx=0.5, dy=0.5, ms=650):
        locator.scroll_into_view_if_needed()
        b = locator.bounding_box()
        glide(b["x"] + b["width"] * dx, b["y"] + b["height"] * dy, ms)

    def click(locator, dx=0.5, dy=0.5, ms=650, pause=180):
        to(locator, dx, dy, ms); page.wait_for_timeout(pause)
        page.mouse.down(); page.wait_for_timeout(70); page.mouse.up()

    def type_(text, delay=75):
        page.keyboard.type(text, delay=delay)

    def wait_reply(text, limit=15):
        end = time.monotonic() + limit
        while time.monotonic() < end:
            if text in page.inner_text(".c-thread"):
                return
            page.wait_for_timeout(100)
        raise SystemExit("reply did not appear: " + text[:20])

    page.goto(URL + "/"); page.mouse.move(960, 600); page.wait_for_timeout(2200)
    s = SC["steps"]

    # ① start
    mark("① 시작")
    click(page.locator('[data-action="home-gender"][data-gender="women"]')); page.wait_for_timeout(500)
    click(page.locator("#home-text"), 0.3); page.wait_for_timeout(300)
    type_(s[0]["say"]); page.wait_for_timeout(600); page.keyboard.press("Enter")
    page.wait_for_timeout(900)
    click(page.locator('[data-action="scope-garment"][data-garment="Top"]'), ms=550)
    wait_reply(s[0]["reply"]); mark("① 결과")
    page.wait_for_timeout(1200)
    to(page.locator(".c-thread .c-card").nth(1), 0.5, 0.35, 700); page.wait_for_timeout(1400)   # look at the logo knit
    to(page.locator(".c-understanding"), 0.5, 0.35, 800); page.wait_for_timeout(1800)

    # ② say
    mark("② 말하기")
    click(page.locator("#free-text"), 0.3); page.wait_for_timeout(250)
    type_(s[1]["say"]); page.wait_for_timeout(600); page.keyboard.press("Enter")
    wait_reply(s[1]["reply"]); mark("② 결과")
    page.wait_for_timeout(1500)
    to(page.locator('.c-understanding .c-ftile[data-feature="Pattern"]'), 0.5, 0.5, 800); page.wait_for_timeout(1800)

    # ③ select a photo, then talk about it
    mark("③ 사진 지정")
    target = page.locator(f'[data-action="object-reference"][data-product="{s[2]["select"][0]}"]').last
    click(target, 0.5, 0.45, 800); page.wait_for_timeout(1300)
    click(page.locator("#free-text"), 0.3); page.wait_for_timeout(250)
    type_(s[2]["say"]); page.wait_for_timeout(600); page.keyboard.press("Enter")
    wait_reply(s[2]["reply"]); mark("③ 결과")
    page.wait_for_timeout(1500)
    to(page.locator('.c-understanding .c-ftile[data-feature="Texture"]'), 0.5, 0.5, 800); page.wait_for_timeout(1600)

    # ♡ keep one of the ivory knits
    mark("♡ 아이보리 담기")
    click(page.locator(f'.c-heart[data-product="{s[3]["product"]}"]').last, ms=750); page.wait_for_timeout(1300)

    # confirm a guess
    mark("맞아요")
    click(page.locator('[data-action="guess-yes"]').first, ms=750); page.wait_for_timeout(1600)

    # edit the colour in the panel
    mark("패널 수정")
    key = page.evaluate('() => document.querySelector(\'.c-understanding .c-ftile[data-feature="Color"] .c-condition\')?.dataset.intentKey')
    click(page.locator(f'[data-action="panel-editor"][data-panel-key="{key}"]'), ms=750); page.wait_for_timeout(700)
    click(page.locator("#panel-value"), ms=450); page.wait_for_timeout(500)
    page.select_option("#panel-value", "Pink"); page.wait_for_timeout(900)
    click(page.locator('[data-form="panel-edit"] button[type="submit"]'), ms=500); page.wait_for_timeout(1700)

    # search again with the edited panel
    mark("다시 찾기")
    click(page.locator('[data-action="panel-search"]'), ms=650)
    wait_reply(s[4]["reply"]); mark("다시 찾기 결과")
    page.wait_for_timeout(2000)

    # ♡♡ keep two of the pink knits
    mark("♡ 분홍 담기")
    click(page.locator(f'.c-heart[data-product="{s[5]["product"]}"]').last, ms=700); page.wait_for_timeout(1000)
    click(page.locator(f'.c-heart[data-product="{s[6]["product"]}"]').last, ms=600); page.wait_for_timeout(1400)

    # next scene: three in the shortlist. Open it, hesitate between them, pick one and go to its shop page.
    mark("후보함 열기")
    click(page.locator('[data-action="side-tab"][data-tab="t"]'), ms=800); page.wait_for_timeout(1500)
    click(page.locator('[data-action="tray-view"]'), ms=750); page.wait_for_timeout(1500)
    items = page.locator(".c-library-grid > li")
    order = [s[3]["product"], s[5]["product"], s[6]["product"]]          # as saved: ivory, pink cable, pink mohair
    pick = order.index(s[5]["product"])
    mark("고민")
    for n, pause in zip([0, 2, 1], [300, 300, 350]):  # a quick back-and-forth, under 3 s in all
        b = items.nth(n).locator("img").first.bounding_box()
        glide(b["x"] + b["width"] * .5, b["y"] + b["height"] * .35, 220); page.wait_for_timeout(pause)
    link = items.nth(pick).locator('a[href^="https://www.29cm.co.kr/products/"]')
    b = link.bounding_box()
    mark("고민 끝")
    glide(b["x"] + b["width"] * .5, b["y"] + b["height"] * .5, 300); page.wait_for_timeout(400)
    mark("29CM 링크 클릭")
    page.mouse.down(); page.wait_for_timeout(70); page.mouse.up()
    page.wait_for_timeout(700)
    mark("끝")
    print("OPENED", [p.url for p in ctx.pages if p is not page], "LINK", link.get_attribute("href"))
    video = page.video
    ctx.close(); browser.close()
    path = video.path()
    print("VIDEO", path)
    (OUT / "marks.json").write_text(json.dumps(marks, ensure_ascii=False), encoding="utf-8")
