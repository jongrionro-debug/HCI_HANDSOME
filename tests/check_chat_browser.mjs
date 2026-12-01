/** Phase 3 chat screen over real HTTP + SQLite with a scripted agent (tests/chat_browser_fixture.py), no network.
 * Start (gender · garment) -> questions -> picks -> compare (shortlist) -> decide -> recap and close (nothing saved)
 * -> study conditions B · L1 · L2 (ADR 0025).
 * LUMI_GRAPH_PYTHON=~/.venvs/lumi-graph/bin/python node tests/check_chat_browser.mjs [capture-dir]
 */
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { mkdir, mkdtemp } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { chromium } from "playwright";

const captures = process.argv[2] || await mkdtemp(join(tmpdir(), "lumi-chat-"));
await mkdir(captures, { recursive: true });
let stderr = "";
const backend = spawn(process.env.LUMI_GRAPH_PYTHON || "python3", ["-u", "-B", "-W", "ignore", "-m", "tests.chat_browser_fixture"],
  { env: { ...process.env, PYTHONPATH: "src:." }, stdio: ["pipe", "pipe", "pipe"] });
backend.stderr.on("data", data => { stderr += data; });
const lines = createInterface({ input: backend.stdout })[Symbol.asyncIterator]();
const first = await Promise.race([lines.next(), new Promise((_, reject) => setTimeout(() => reject(new Error(stderr || "fixture timeout")), 30000))]);
const { url } = JSON.parse(first.value);
const browser = await chromium.launch({ headless: true });
const errors = [];
const modes = new Set();
let shot = 0;
const snap = async (page, name, full = true) => page.screenshot({ path: join(captures, `${String(++shot).padStart(2, "0")}-${name}.png`), fullPage: full });

async function settle(page) {
  await page.waitForTimeout(150);
  await page.locator(".c-thinking").waitFor({ state: "detached", timeout: 15000 });  // the page CSP forbids eval
  await page.waitForTimeout(150);
}
// colour chips: several at once, nothing is sent until 확인 (2026-12-01)
async function textMulti(page, ask) {
  if (await ask.locator('[data-action="ask-pick"]').count() < 2) return false;
  await ask.locator('[data-action="ask-pick"]').nth(0).click();
  await ask.locator('[data-action="ask-pick"]').nth(1).click();
  assert.equal(await ask.locator('[data-action="ask-pick"][aria-pressed="true"]').count(), 2);
  modes.add("text_multi");
  await ask.locator('[data-action="ask-submit"]').click();
  await settle(page);
  assert.match(await page.locator(".c-row.user").last().innerText(), /, /, "both colours in the answer bubble");
  return true;
}

async function say(page, text) {
  await page.fill("#free-text", text);
  await page.press("#free-text", "Enter");
  await settle(page);
}
async function noOverflow(page) {
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), true, "page scrolls sideways");
}

try {
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, reducedMotion: "reduce" });
  page.on("pageerror", e => errors.push(e.message));
  await page.goto(url);
  await page.waitForSelector(".c-start-card");
  // start: gender segment and garment tiles; no situation, skirt only for women/all
  assert.equal(await page.locator(".c-seg-btn").count(), 3);
  await page.click('[data-action="gender"][data-gender="men"]');
  assert.equal(await page.locator('[data-garment="Skirt"]').count(), 0);
  await page.click('[data-action="gender"][data-gender="women"]');
  assert.equal(await page.locator('[data-garment="Skirt"]').count(), 1);
  await page.click('[data-action="garment"][data-garment="Top"]');
  await snap(page, "start");
  await page.setViewportSize({ width: 390, height: 844 });
  await noOverflow(page);
  await snap(page, "start-mobile");
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.click(".c-cta");
  // the conversation opens but nothing is recommended until the occasion is sent
  await page.waitForSelector("#start-text");
  assert.equal(await page.locator(".c-card, .c-ask").count(), 0);
  assert.equal(await page.locator('[data-form="chat-start"] .c-send').isDisabled(), true);
  assert.match(await page.locator(".c-pill").innerText(), /여성 · 상의/);
  await snap(page, "occasion");
  await page.click('[data-action="start-quick"]');  // 출근할 때 입을 옷이에요: a chip sends itself
  await page.waitForSelector(".c-thread .c-row.user");
  await settle(page);
  assert.match(await page.locator(".c-row.user").first().innerText(), /출근할 때 입을 옷이에요/);
  await snap(page, "first-turn");

  let texts = ["깔끔한 니트로 볼래요"];
  let decided = false, compared = false, critiqued = false, answeredThenAsked = 0;
  for (let step = 0; step < 40 && !decided; step++) {
    const ask = page.locator(".c-ask.is-live");
    let repeat = false;
    if (await ask.count()) {  // a mode counts once it is on screen (captured), whatever the step then does
      const shown = await ask.getAttribute("data-mode");
      repeat = modes.has(shown);
      if (!repeat) { modes.add(shown); await snap(page, `ask-${shown}`); }
      assert.equal(await ask.locator(".c-type").count(), 1, `직접 입력 chip on ${shown}`);
      assert.equal(await ask.locator('[data-choice="switch"][data-mode="text_options"]').count(), 0, "말로 할게요 became 직접 입력");
      assert.equal(await ask.locator('[data-action="answer-q"][data-choice="options"]').count(), 0, `multi-select on ${shown}`);
    }
    const propose = page.locator(".c-propose:not(.is-done) [data-action='answer-q']");
    const compareDecide = page.locator(".c-compare [data-action='preview-final']");
    if (await compareDecide.count()) {
      compared = true;
      await snap(page, "compare");
      await compareDecide.first().click();
      await page.waitForSelector('.sheet [data-action="confirm-final"]');
      await snap(page, "decide-sheet", false);
      await page.click('.sheet [data-action="confirm-final"]');
      await settle(page);
      decided = true;
      break;
    }
    if (await propose.count()) {
      const want = ["explain_images"];  // proactive modes are checked in the second request
      const accept = want.every(m => modes.has(m)) || step > 30;
      if (!modes.has("propose_compare")) await snap(page, "propose");
      modes.add("propose_compare");
      await propose.nth(accept ? 0 : 1).click();  // 비교해 볼게요 / 더 둘러볼게요 until every mode was seen
      await settle(page);
      continue;
    }
    const all = ["explain_images", "reason_chips"];
    if (all.every(m => modes.has(m)) && await page.locator('.c-side [data-adjust="shortlist_compare"]:not([disabled])').count()) {
      await page.click('.c-side [data-adjust="shortlist_compare"]');  // the panel's "후보 비교하기" path
      await settle(page);
      continue;
    }
    if (texts.length && step >= 1) {
      await say(page, texts.shift());
      continue;
    }
    if (await ask.count()) {
      const mode = await ask.getAttribute("data-mode");
      if (mode === "text_options" && !modes.has("text_multi") && await textMulti(page, ask)) continue;
      if (repeat && ["photo_chips", "text_options", "explain_images"].includes(mode)) {
        await ask.locator('[data-action="answer-q"][data-choice="skip"]').first().click();  // no pin: keeps axes open
        await settle(page);
        continue;
      }
      if (mode === "reason_chips") {  // one tap per chip, no 꼭/있으면 좋아요 pair (2026-12-01)
        assert.equal(await ask.locator("[data-strength]").count(), 0);
        await ask.locator('[data-action="ask-pick"]').first().click();
        await ask.locator('[data-action="ask-submit"]').click();
      } else if (await ask.locator('[data-action="ask-pick"]').count()) {
        await ask.locator('[data-action="ask-pick"]').first().click();
        await ask.locator('[data-action="ask-submit"]').click();
      } else {
        await ask.locator('[data-action="answer-q"][data-choice="options"]').first().click();
      }
      await settle(page);
      if (await page.locator(".c-ask.is-live").count()) answeredThenAsked += 1;
      continue;
    }
    const cards = page.locator("button.c-card-img:not([disabled])");
    if (await cards.count() && !critiqued) {  // #52: "이것보다 ~" in the input box replaces the base-product screen
      critiqued = true;
      await say(page, "이것보다 조금 더 밝게");
      const notice = await page.locator(".c-say").allInnerTexts();
      assert.ok(notice.some(t => /톤만 더 밝은|그 방향으로는 더 없어요/.test(t)), "critique sentence");
      continue;
    }
    if (await cards.count()) {
      // one card once: that pick is asked about ("어떤 점이 좋았어요?"); later two, so the picks share values
      const many = await cards.count() > 2;  // picking every card leaves no contrast to learn from
      // Pick two cards with the same facts line when there is one, so the picks share values (shared-value chips).
      const facts = await page.locator(".c-cards:not(.past) .c-card-why").allInnerTexts();
      const match = facts.flatMap((f, i) => facts.map((g, j) => (i < j && f === g ? [i, j] : null))).find(Boolean);
      const pair = match ?? [0, 1];
      await cards.nth(pair[0]).click();
      if (many) await cards.nth(pair[1]).click();
      assert.match(await page.locator('.c-next [data-submit="grid"]').innerText(), many ? /2벌 담고 더 보기/ : /1벌 담고 더 보기/);
      await page.click('.c-next [data-submit="grid"]');
      await settle(page);
      continue;
    }
    if (await page.locator('[data-adjust="shortlist_compare"]:not([disabled])').count()) {
      await page.click('[data-adjust="shortlist_compare"]');
      await settle(page);
      continue;
    }
    await snap(page, "stuck");
    break;
  }
  for (const mode of ["explain_images"]) {
    assert.ok(modes.has(mode), `mode not seen: ${mode} (seen ${[...modes].join(", ")})`);
  }
  assert.ok(!modes.has("propose_compare"), "no comparison offer in chat: the user opens the shortlist");
  assert.ok(compared && decided, `compare and decision (seen ${[...modes].join(", ")})`);
  // answered questions stay in the thread, locked
  assert.ok(await page.locator(".c-ask.is-done .c-done-tag").count() >= 1);  // fewer questions by design (chat pacing)
  assert.ok(await page.locator(".c-tray li").count() >= 2);
  assert.ok(await page.locator(".c-tray li").count() <= 4, "the tray shows the latest four");
  if (await page.locator(".c-tray-more").count()) {  // older picks fold away
    await page.click(".c-tray-more");
    assert.ok(await page.locator(".c-tray li").count() > 4);
    await page.click(".c-tray-more");
  }
  await snap(page, "decided");
  // a shortlist item opens large (photo, title, link, decide) and closes again
  await page.click(".c-tray-open");
  await page.waitForSelector(".sheet.c-detail");
  await snap(page, "tray-detail", false);
  await page.click('.c-detail .c-btn[data-action="tray-close"]');
  assert.equal(await page.locator(".sheet.c-detail").count(), 0);
  // mobile: one column, the panel opens as a drawer
  await page.setViewportSize({ width: 390, height: 844 });
  await noOverflow(page);
  await page.click(".c-drawer-btn");
  await page.waitForTimeout(350);
  assert.equal(await page.locator('.c-side[data-open="true"]').count(), 1);
  await snap(page, "mobile-drawer", false);
  await page.keyboard.press("Escape");
  await page.setViewportSize({ width: 1440, height: 1000 });
  // [마치기]: a recap sheet (decided product, shortlist, what was understood), nothing saved, then the closed page
  await page.click('.c-top [data-action="end"]');
  await page.waitForSelector(".sheet.c-wrap");
  assert.equal(await page.locator(".sheet.c-wrap .c-wrap-final").count(), 1, "the decided product");
  await snap(page, "wrap-sheet", false);
  await page.click('.sheet [data-action="wrap-cancel"]');
  assert.equal(await page.locator(".sheet.c-wrap").count(), 0);
  await page.click('.c-top [data-action="end"]');
  await page.click('.sheet [data-action="wrap-end"]');
  await page.waitForSelector(".c-wrap-page");
  await settle(page);
  await snap(page, "done");
  // second request: only "다른 옷 보기" (no picks, so no reactive questions). Proactive questions then come one at a time,
  // never on the first screen and never two in a row; "니트로 볼래요" fixes the Type so the image comparison can come.
  await page.click('[data-action="new"]');
  await page.waitForSelector(".c-start-card");
  await page.click('[data-action="garment"][data-garment="Top"]');
  await page.click(".c-cta");
  await page.fill("#start-text", "주말에 편하게 입을 거예요");
  await page.press("#start-text", "Enter");
  await page.waitForSelector(".c-thread .c-row.user");
  await settle(page);
  assert.equal(await page.locator(".c-ask.is-live").count(), 0, "the first screen after the occasion recommends");
  let lastWasQuestion = false, knit = false;
  const proactive = ["photo_chips", "text_options"];
  for (let step = 0; step < 45 && !proactive.every(m => modes.has(m)); step++) {
    const ask = page.locator(".c-ask.is-live");
    if (await ask.count()) {
      const mode = await ask.getAttribute("data-mode");
      if (["photo_chips", "text_options"].includes(mode)) {  // proactive-only modes
        assert.equal(lastWasQuestion, false, `two proactive questions in a row (${mode})`);
        lastWasQuestion = true;
      }
      if (!modes.has(mode)) { modes.add(mode); await snap(page, `ask-${mode}`); }
      if (mode === "text_options" && await textMulti(page, ask)) continue;
      if (await ask.locator('[data-action="ask-pick"]').count()) {
        await ask.locator('[data-action="ask-pick"]').first().click();
        await ask.locator('[data-action="ask-submit"]').click();
      } else {
        await ask.locator('[data-action="answer-q"][data-choice="options"]').first().click();
      }
      await settle(page);
      continue;
    }
    const offer = page.locator(".c-propose:not(.is-done) [data-action='answer-q']");
    if (await offer.count()) { await offer.nth(1).click(); await settle(page); continue; }  // 더 둘러볼게요
    if (await page.locator(".c-cards:not(.past) button.c-card-img").count()) lastWasQuestion = false;  // a recommendation screen
    // synthetic knits are all navy: fix the Type only after the colour question, or no colour choice is left to ask
    if (modes.has("photo_chips") && modes.has("text_options") && !knit) { knit = true; await say(page, "니트로 볼래요"); continue; }
    await page.click('.c-next [data-action="explore"]');
    await settle(page);
  }
  assert.ok(modes.has("text_multi"), `colour chips with two picks (seen ${[...modes].join(", ")})`);
  // "담지 않고 비슷한 옷 보기": check two cards, the row's second button sends them as the anchor (not picks)
  assert.equal(await page.locator('.c-cards:not(.past) [data-action="similar-go"]').count(), 0, "no per-card similar button");
  if (!await page.locator(".c-cards:not(.past) button.c-card-img:not([disabled])").count()) { await page.click('.c-next [data-action="explore"]'); await settle(page); }
  const live = page.locator(".c-cards:not(.past) button.c-card-img:not([disabled])");
  assert.match(await page.locator(".c-next").innerText(), /다른 방향으로 보기/);
  await live.nth(0).click();
  await live.nth(1).click();
  assert.match(await page.locator(".c-next").innerText(), /2벌 담고 더 보기[\s\S]*담지 않고 비슷한 옷 보기/);
  const trayBefore = await page.locator(".c-tray li").count();
  await page.click('.c-next [data-action="similar-go"]');
  await settle(page);
  assert.match(await page.locator(".c-row.user").last().innerText(), /이 2벌과 비슷한 걸 보여 주세요/);
  assert.equal(await page.locator(".c-row.user").last().locator("img").count(), 2);
  assert.equal(await page.locator(".c-tray li").count(), trayBefore, "checked cards did not go into the tray");
  assert.equal(await page.locator(".c-ask.is-live").count(), 0);
  assert.equal(await page.locator(".c-row.user").last().locator("~ .c-row.lumi .c-cards:not(.past)").count(), 1);
  await snap(page, "similar");
  // the row under the cards: two choices on one line
  const next = page.locator(".c-next .c-btn");
  assert.equal(await next.count(), 2);
  await next.first().scrollIntoViewIfNeeded();
  await snap(page, "next-row", false);
  await page.mouse.move(0, 0);  // a hovered button lifts 1-2px (transform); measure the row at rest
  await page.waitForTimeout(250);
  const tops = await next.evaluateAll(els => els.map(e => Math.round(e.getBoundingClientRect().top)));
  assert.equal(new Set(tops).size, 1, `one row: ${tops}`);
  const before = await page.locator(".c-row.lumi").count();
  await page.click('.c-next [data-action="all-bad-go"]');  // "다른 방향으로 보기" in one tap
  await settle(page);
  assert.ok(await page.locator(".c-user").filter({ hasText: "다른 방향으로 볼래요" }).count() >= 1);
  assert.ok(await page.locator(".c-row.lumi").count() > before);
  // panel: a named Type is 좋아하는 것 (not a filter); drag it to 꼭, the cards wait, then [바뀐 조건으로 보기] under the cards
  if (!await page.locator('.c-zone [data-drag="said"]').count()) await say(page, "니트로 볼래요");
  assert.equal(await page.locator('.c-zone[data-drop="must"] [data-drag="said"]').count(), 0, "naming a Type is not 꼭");
  assert.ok(await page.locator(".c-card-match").count() >= 1, "cards say why (말씀하신 …)");
  const sets = await page.locator(".c-row.lumi").count();
  await page.locator('.c-zone[data-drop="liked"] [data-drag="said"]').first().dragTo(page.locator('.c-zone[data-drop="must"]'));
  await page.waitForSelector(".c-dirty");
  await settle(page);
  assert.equal(await page.locator('.c-zone[data-drop="must"] [data-drag="said"]').count(), 1);
  assert.equal(await page.locator(".c-row.lumi").count(), sets);
  await page.locator('.c-zone[data-drop="must"] [data-drag="said"] .c-p-text').click();  // a tap moves it back
  await page.waitForSelector('.c-zone[data-drop="liked"] [data-drag="said"]');
  await snap(page, "panel-dirty", false);
  assert.equal(await page.locator('.c-panel-u [data-action="explore"]').count(), 0, "no separate search button while cards show");
  assert.match(await page.locator('.c-next [data-action="explore"]').innerText(), /바뀐 조건으로 보기/);
  await page.click('.c-next [data-action="explore"]');
  await settle(page);
  assert.equal(await page.locator(".c-dirty").count(), 0);
  assert.ok(await page.locator(".c-row.lumi").count() > sets);  // new cards (or a question in their place)
  // guesses grouped by attribute: a tab opens its values
  await say(page, "깔끔한 느낌이면 좋겠어요");
  const tab = page.locator(".c-axis-tab").first();
  await tab.click();
  assert.equal(await tab.getAttribute("aria-expanded"), "true");
  assert.ok(await page.locator(".c-axis-open .c-p.hyp").count() >= 1);
  await snap(page, "panel-guess", false);
  // "직접 입력": the open question takes the user's own words in the card
  const typing = page.locator(".c-ask.is-live .c-type");
  for (let i = 0; i < 8 && !await typing.count(); i++) {  // a question opens only every other screen (2026-12-01)
    await page.click('.c-next [data-action="explore"]');
    await settle(page);
  }
  assert.equal(await typing.count(), 1);
  await typing.click();
  await page.fill("#ask-text", "단정하지만 너무 차갑지 않게");
  await snap(page, "ask-typing", false);
  await page.press("#ask-text", "Enter");
  await settle(page);
  assert.ok(await page.locator(".c-user").filter({ hasText: "단정하지만 너무 차갑지 않게" }).count() === 1);
  // going back: "고치기" on an earlier bubble drops everything after it and sends the corrected words from there
  const said = page.locator(".c-row.user").filter({ hasText: "깔끔한 느낌이면 좋겠어요" });
  await said.hover();
  await said.locator('[data-action="rewind-edit"]').click();
  await page.fill("#rewind-text", "편한 느낌이면 좋겠어요");
  await snap(page, "rewind-edit", false);
  await page.click('[data-form="rewind-edit"] button[type="submit"]');
  for (let i = 0; i < 40 && await page.locator(".c-user").filter({ hasText: "편한 느낌이면 좋겠어요" }).count() === 0; i++) await page.waitForTimeout(250);
  await settle(page);
  assert.equal(await page.locator(".c-user").filter({ hasText: "깔끔한 느낌이면 좋겠어요" }).count(), 0);
  assert.equal(await page.locator(".c-user").filter({ hasText: "단정하지만 너무 차갑지 않게" }).count(), 0);
  assert.equal(await page.locator(".c-user").filter({ hasText: "편한 느낌이면 좋겠어요" }).count(), 1);
  // "여기로 돌아가기" with a confirm: the bubbles after it are gone, that screen is live again
  const rows = await page.locator(".c-row.user").count();
  const back = page.locator(".c-row.user").filter({ has: page.locator('[data-action="rewind-back"]') }).nth(-2);
  await back.hover();
  await back.locator('[data-action="rewind-back"]').click();
  await snap(page, "rewind-confirm", false);
  await page.click('[data-action="rewind-go"]');
  await settle(page);
  assert.ok(await page.locator(".c-row.user").count() < rows);
  assert.ok(await page.locator(".c-cards:not(.past) button.c-card-img, .c-ask.is-live").count() >= 1, "that screen is live again");
  // no long-term memory in chat: no 평소 취향 menu, no memory chips, no "새로운 스타일" card
  assert.equal(await page.locator('[data-action="preferences"], .c-mems, .c-new').count(), 0);
  assert.equal(await page.locator('[data-mode="reason_prompt"]').count(), 0, "no 어떤 점이 좋았어요? in chat");
  assert.ok(answeredThenAsked === 0, "a question never follows an answer directly");
  for (const mode of [...proactive, "reason_chips"]) {
    assert.ok(modes.has(mode), `mode not seen: ${mode} (seen ${[...modes].join(", ")})`);
  }
  // study conditions (?condition=B|L1|L2): no research condition shows the understanding panel (ADR 0030), B asks nothing
  async function finish(condition) {
    await page.click('.c-top [data-action="end"]');
    await page.waitForSelector(".sheet.c-wrap");
    if (condition) {
      const labels = await page.locator(".sheet.c-wrap .c-wrap-label").allTextContents();
      assert.ok(!labels.includes("이해한 것"), `${condition}: no understanding in the recap without the panel`);
    }
    await page.click('.sheet [data-action="wrap-end"]');
    await page.waitForSelector(".c-wrap-page");
    await settle(page);
  }
  for (const mode of ["select_images", "relative_adjust"]) assert.ok(!modes.has(mode), `#52: no ${mode} in chat`);
  await finish(null);
  for (const condition of ["B", "L1", "L2"]) {
    const address = new URL(url);
    address.searchParams.set("condition", condition);
    await page.goto(address.href);
    await page.waitForSelector('.c-start-card, [data-action="new"]');
    if (!await page.locator(".c-start-card").count()) await page.click('[data-action="new"]');
    await page.waitForSelector(".c-start-card");
    await page.click('[data-action="gender"][data-gender="women"]');
    await page.click('[data-action="garment"][data-garment="Top"]');
    await page.click(".c-cta");
    await page.fill("#start-text", "출근할 때 입을 옷이에요");
    await page.press("#start-text", "Enter");
    await page.waitForSelector(".c-thread .c-row.user");
    await settle(page);
    const panel = false;  // ADR 0030: the panel belongs to the final LUMI only
    assert.equal(await page.locator("#c-understood").count(), panel ? 1 : 0, `${condition}: understanding panel`);
    assert.equal(await page.locator("#c-tray").count(), 1, `${condition}: shortlist stays`);
    assert.equal(await page.locator('[data-action="preferences"]').count(), 0, `${condition}: no memory menu`);
    assert.equal((await page.locator(".c-drawer-btn").textContent()).includes("이해한 것"), panel, `${condition}: drawer label`);
    if (condition === "B") {
      for (let i = 0; i < 4; i++) {  // L1/L2 open a question within a few screens; B never does
        assert.equal(await page.locator(".c-ask.is-live").count(), 0, "B: no question");
        await page.click('.c-next [data-action="explore"]');
        await settle(page);
      }
      const live = page.locator(".c-cards:not(.past) button.c-card-img:not([disabled])");
      assert.ok(await live.count() >= 2, "B: recommendations shown");
      await live.nth(0).click();
      await live.nth(1).click();
      await page.click('.c-next [data-submit="grid"]');
      await settle(page);
      assert.equal(await page.locator(".c-ask.is-live").count(), 0, "B: picks ask nothing");
      assert.ok(await page.locator(".c-tray li").count() >= 2, "B: picks fill the shortlist");
    }
    await snap(page, `condition-${condition}`);
    if (condition === "L2") {
      // ADR 0030 C10: this fixture has no SigLIP vectors, so L2 must say so instead of recommending like L1
      // (the visual paths themselves run with fake vectors in tests/test_hybrid.py)
      assert.ok((await page.locator(".c-thread").textContent()).includes("사진 임베딩이 준비되지 않았어요"), "L2: not-ready message");
      assert.equal(await page.locator(".c-cards button.c-card-img").count(), 0, "L2: no recommendations without vectors");
      assert.equal(await page.locator(".c-ask.is-live").count(), 0, "L2: no question without vectors");
    } else if (condition === "L1") {
      // ADR 0030 L1: an open axis is asked on real photos; the answer is followed by a screen without a question
      const ask = page.locator(".c-ask.is-live");
      assert.equal(await ask.count(), 1, `${condition}: one open question on the first screen`);
      assert.equal(await ask.getAttribute("data-mode"), "photo_chips", `${condition}: photo chips`);
      await say(page, "이 용어가 무슨 뜻이야?");
      assert.equal(await ask.count(), 1, "L1: term help keeps one live question");
      assert.equal(await ask.getAttribute("data-mode"), "photo_chips", "L1: term help uses real photos");
      assert.match(await ask.innerText(), /용어 대신 사진/);
      assert.equal(await page.locator(".c-cards:not(.past) button.c-card-img:not([disabled])").count(), 0,
        "L1: question-only clarification has no stale active recommendations");
      await snap(page, "condition-L1-term-help");
      await ask.locator('[data-action="ask-pick"]').first().click();
      await ask.locator('[data-action="ask-submit"]').click();
      await settle(page);
      assert.equal(await page.locator(".c-ask.is-live").count(), 0, `${condition}: no question right after an answer`);
      const live = page.locator(".c-cards:not(.past) button.c-card-img:not([disabled])");
      assert.equal(await live.count(), 4, `${condition}: four recommendations`);
      await live.nth(0).click();
      await live.nth(1).click();
      await live.nth(2).click();
      await page.click('.c-next [data-submit="grid"]');
      await settle(page);
      assert.equal(await page.locator(".c-tray li").count(), 3, `${condition}: three picks in the shortlist`);
      assert.ok((await page.locator(".c-thread").textContent()).includes("후보함에 3벌이 모였어요"), `${condition}: task-complete notice`);
      await snap(page, `condition-${condition}-shortlist`);
    }
    await finish(condition);
  }
  assert.deepEqual(errors, []);
  console.log(JSON.stringify({ ok: true, captures, modes: [...modes] }));
} finally {
  await browser.close();
  backend.stdin.end(`${JSON.stringify({ op: "close" })}\n`);
}
