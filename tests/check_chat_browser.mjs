/** Current B/L1/L2 dialogue UX over real HTTP/SQLite, scripted model and optional fake SigLIP vectors.
 * Personal Chrome is never used. LUMI_GRAPH_PYTHON=... node tests/check_chat_browser.mjs [captures]
 */
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createInterface } from 'node:readline';
import { mkdir, mkdtemp } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { chromium } from 'playwright';

// The tray lives in the side panel's 후보함 tab (2026-12-11): open that tab first when tabs are shown.
async function openLibrary(page){
  const tab=page.locator('[data-action="side-tab"][data-tab="t"]:visible');
  if(await tab.count() && await tab.getAttribute('aria-selected')!=='true') await tab.click();
  await page.click('[data-action="tray-view"]');await page.waitForSelector('.c-library');
}

const captures = process.argv[2] || await mkdtemp(join(tmpdir(), 'lumi-dialogue-'));
await mkdir(captures, {recursive:true});
const backend = spawn(process.env.LUMI_GRAPH_PYTHON || 'python3', ['-u','-B','-W','ignore','-m','tests.chat_browser_fixture'],
 {env:{...process.env,PYTHONPATH:'src:.',LUMI_BROWSER_FAKE_VISION:'1'},stdio:['pipe','pipe','pipe']});
let stderr='';backend.stderr.on('data', b=>stderr+=b);
const lines=createInterface({input:backend.stdout})[Symbol.asyncIterator]();
const {url}=JSON.parse((await Promise.race([lines.next(),new Promise((_,r)=>setTimeout(()=>r(Error(stderr||'fixture timeout')),30000))])).value);
const browser=await chromium.launch({headless:true});
const errors=[];
async function settle(page){
 await page.waitForTimeout(150);
 try {await page.locator('.c-thinking').waitFor({state:'detached',timeout:20000});}
 catch(error){const s=await state(page);console.error(JSON.stringify({operation:s.operation,error:s.error,phase:s.phase,graph:s.graph?.summary,chat:s.graph?.chat?.at(-1),fixture:stderr}));throw error;}
 await page.locator('.c-understanding[aria-busy="true"]').waitFor({state:'detached',timeout:20000});await page.waitForTimeout(200);
}
async function state(page){return (await page.request.get(url+'/api/state')).json();}
async function snap(page,name){await page.screenshot({path:join(captures,name+'.png'),fullPage:true});}
try {
 const threadWidths=[];
 const page=await browser.newPage({viewport:{width:1440,height:1000},reducedMotion:'reduce'});
 page.on('pageerror',e=>errors.push(e.message));
 for(const condition of ['B','L1','L2']){
  await page.goto(url+'/?condition='+condition);
  if(!await page.locator('.c-start-card').count()){
   // Close the preceding condition's request through the normal UI.
   await page.click('.c-top [data-action="end"]');await page.click('[data-action="wrap-end"]');
   await page.waitForSelector('.c-wrap-page');await page.click('[data-action="new"]');
  }
  await page.click('[data-action="gender"][data-gender="women"]');
  await page.click('[data-action="garment"][data-garment="Top"]');await page.click('.c-cta');
  await page.fill('#start-text','출근할 때 입을 옷이에요');await page.press('#start-text','Enter');await settle(page);
  for(let i=0;i<4 && await page.locator('.c-ask.is-live').count();i++){
   await page.locator('.c-ask.is-live [data-choice="skip"]').click();await settle(page);
  }
  assert.equal(await page.locator('.c-understanding').count(),condition==='L2'?1:0,condition+': panel treatment only');
  // 2026-12-11: one side panel on the right; L2 has [이해한 것 | 후보함] tabs, B/L1 show only the tray
  const chatBox=await page.locator('.c-thread').boundingBox();
  threadWidths.push(chatBox.width);
  const rightBox=await page.locator('.c-side').boundingBox();
  assert.ok(rightBox.x>=chatBox.x+chatBox.width,condition+': side panel on the right');
  assert.equal(await page.locator('.c-shortlist-side').count(),0,condition+': no separate shortlist column');
  assert.equal(await page.locator('.c-side .c-tabs').count(),condition==='L2'?1:0,condition+': tabs only with the understanding panel');
  if(condition!=='L2') assert.equal(await page.locator('.c-side [aria-labelledby="c-tray"]').count(),1,condition+': the tray fills the side');

  const live=()=>page.locator('.c-cards:not(.past) button.c-card-img:not([disabled])');
  assert.equal(await live().count(),4,condition+': recommendations');
  const continuationSeen=new Set((await state(page)).cards.map(c=>c.product_id));
  for(let pageNo=0;pageNo<2;pageNo++){
   const previous=await state(page);
   await page.click('.c-next [data-action="explore"]');await settle(page);
   const more=await state(page);
   assert.equal(more.graph.ask,null,condition+': same-direction more never asks a question');
   assert.equal(await live().count(),4,condition+': next four recommendations stay visible');
   assert.equal(more.graph.chat.at(-1).continuation,true);
   const composerTop=(await page.locator('.c-composer').boundingBox()).y;
   const photoBoxes=await live().evaluateAll(els=>els.map(e=>({top:e.getBoundingClientRect().top,bottom:e.getBoundingClientRect().bottom})));
   assert.ok(photoBoxes.every(b=>b.top>=68 && b.bottom<=composerTop+1),condition+': scroll to the new four photos instead of an old user message');
   assert.equal(more.graph.chat.filter(e=>e.kind==='ask').length,previous.graph.chat.filter(e=>e.kind==='ask').length);
   assert.deepEqual(more.graph.shortlist,previous.graph.shortlist);
   assert.ok(more.cards.every(c=>!continuationSeen.has(c.product_id)),condition+': next page contains only unseen products');
   more.cards.forEach(c=>continuationSeen.add(c.product_id));
   assert.match(await page.locator('.c-thread .c-row.lumi').last().innerText(),/같은 조건과 추천 방향/);
  }
  await snap(page,condition+'-same-direction-next-page');
  const before=await state(page);
  const saveButtons=()=>page.locator('.c-cards:not(.past) [data-action="card-save"]');
  assert.equal(await saveButtons().count(),4,condition+': each product has its own save button');
  await live().nth(0).click();
  await saveButtons().nth(2).click();await settle(page);
  assert.deepEqual((await state(page)).graph.shortlist.map(c=>c.product_id),[before.cards[2].product_id]);
  assert.equal(await live().nth(0).getAttribute('aria-pressed'),'true',condition+': saving is independent of reference selection');
  await saveButtons().nth(0).click();await settle(page);
  await saveButtons().nth(2).click();await settle(page);
  assert.equal((await state(page)).graph.shortlist.length,1,condition+': individual unsave');
  await saveButtons().nth(2).click();await settle(page);
  await live().nth(0).click();
  assert.equal(await page.locator('[data-action="save-only"], [data-action="save-similar"]').count(),0);
  const saved=await state(page);
  assert.equal(saved.graph.turn,before.graph.turn,condition+': save has no new recommendation');
  assert.equal(saved.graph.set_id,before.graph.set_id);
  assert.equal(saved.graph.chat.length,before.graph.chat.length,condition+': save is not a conversation turn');
  assert.equal(saved.graph.shortlist.length,2);
  assert.equal(await page.locator('[data-action="tray-decide"], [data-action="preview-final"]').count(),0,condition+': storage has no forced single final choice');
  await openLibrary(page);
  assert.equal(await page.locator('.c-library-grid li').count(),2);
  assert.equal(await page.locator('.c-library a[target="_blank"]').count(),2);
  await snap(page,condition+'-shortlist');
  await page.locator('#c-library-close').focus();await page.keyboard.press('Shift+Tab');
  assert.equal(await page.locator('.c-library [data-action="tray-remove"]').last().evaluate(e=>e===document.activeElement),true);
  await page.keyboard.press('Tab');
  assert.equal(await page.locator('#c-library-close').evaluate(e=>e===document.activeElement),true);
  await page.locator('.c-library [data-action="tray-remove"]').first().click();await settle(page);
  assert.equal(await page.locator('.c-library-grid li').count(),1);
  assert.equal(await page.locator('#c-library-close').evaluate(e=>e===document.activeElement),true);
  assert.equal((await state(page)).graph.set_id,before.graph.set_id);
  await page.locator('.c-library .c-btn[data-action="tray-close"]').click();
  await live().nth(0).click();await live().nth(1).click();
  assert.equal(await page.locator('[data-action="reference-input"], [data-action="object-input"], .c-object-question').count(),0,condition+': image selection needs no extra input button');
  assert.equal(await page.locator('.c-reference-item img').count(),2);
  assert.equal(await page.locator('#free-text').evaluate(e=>e===document.activeElement),false,condition+': selecting a photo does not open the keyboard');
  assert.equal(await live().nth(1).evaluate(e=>e===document.activeElement),true,condition+': focus stays at selected photo');
  const selectionState=await state(page);
  assert.deepEqual(selectionState.graph.chat,before.graph.chat,condition+': selection alone never sends');
  assert.equal(selectionState.graph.turn,before.graph.turn);
  await page.locator('.c-reference-item [data-action="object-remove"]').first().click();
  assert.equal(await live().nth(0).getAttribute('aria-pressed'),'false','thumbnail removal syncs photo');
  await live().nth(0).click();
  assert.equal(await page.locator('.c-reference-item').count(),2);
  await page.fill('#free-text','이 옷들 느낌은 좋고, 좀 더 캐주얼하게');
  await snap(page,condition+'-selected-for-chat');
  assert.equal(await page.locator('[data-action="similar-go"]').isEnabled(),true,condition+': typed text must not disable similar');
  await page.click('[data-action="similar-go"]');await settle(page);
  assert.equal(await page.locator('#free-text').inputValue(),'');
  const refined=await state(page);
  assert.equal(refined.graph.shortlist.length,1,condition+': reference requests do not save');
  assert.equal(refined.graph.ask,null,condition+': answer refinement before an old question');
  assert.equal(refined.graph.chat.filter(e=>e.role==='user').at(-1).references.length,2);
  assert.ok(refined.cards.length>0);
  const reply=page.locator('.c-row.lumi').filter({has:page.locator('.c-cards:not(.past)')}).locator('.c-assistant').first();
  assert.equal(await reply.count(),1,condition+': assistant text is in a bubble');
  // LUMI (2026-12-11): one spoken paragraph, no report headings; reasons fold into 자세히
  assert.equal(await reply.locator('.c-reply-sections, dt').count(),0,condition+': no report-style section headings');
  assert.ok(!/(?:상품명|\bPI\b|등록된 속성)/.test(await reply.innerText()),condition+': no internal terminology in recommendation explanation');
  assert.ok(!/(?:사진에서 보이는 느낌을 참고|어울릴 것 같아 참고|\(추정\)|·\s*추정)/.test(await reply.innerText()),condition+': no generic photo-method or guess boilerplate');
  assert.ok(!/추정|참고한 후보/.test(await page.locator('.c-cards:not(.past) .c-card-match').allTextContents().then(xs=>xs.join(' '))),condition+': card reasons name concrete features');
  if(condition==='B') assert.equal(await page.locator('.c-card-match').count(),0,'B: no per-card reason under products');
  assert.ok((await reply.boundingBox()).height<340,condition+': concise explanation bubble');
  if(condition!=='B'){
   assert.ok(!/반영한 내용|고른 이유/.test(await reply.locator('.c-reply-summary').innerText()),'applied changes are spoken, not labelled');
   assert.equal(await reply.locator('.c-reply-evidence[open]').count(),0,'long processing details folded by default');
   assert.ok((await reply.locator('.c-reply-evidence summary').boundingBox()).height<=26,'collapsed evidence has no inherited 44px blank area');
   await reply.locator('.c-reply-evidence summary').click();
   assert.ok((await reply.locator('.c-reply-evidence').innerText()).trim().length>2,'details open');
   await reply.locator('.c-reply-evidence summary').click();
  }
  await snap(page,condition+'-refined');
  const historicalId=before.cards[1].product_id;
  const historical=page.locator(`.c-cards.past [data-action="product-save"][data-product="${historicalId}"]`).first();
  const beforeHistorical=await state(page);
  await page.fill('#free-text','아직 보내지 않은 초안');
  await historical.click();await settle(page);
  assert.ok((await state(page)).graph.shortlist.some(p=>p.product_id===historicalId),'past recommendation can be saved later');
  assert.equal(await page.inputValue('#free-text'),'아직 보내지 않은 초안','save preserves draft');
  assert.equal((await state(page)).graph.set_id,beforeHistorical.graph.set_id);
  assert.deepEqual((await state(page)).graph.chat,beforeHistorical.graph.chat);
  await historical.click();await settle(page);
  assert.ok(!(await state(page)).graph.shortlist.some(p=>p.product_id===historicalId),'past save can be undone');

  await page.fill('#free-text','이번에는 색을 네이비로 보고 싶어요');
  await page.locator('#free-text').press('Enter');await settle(page);
  const plain = await state(page);
  assert.ok(!plain.graph.chat.filter(e=>e.role==='user').at(-1).references?.length,condition+': references apply only once');
  assert.equal(await page.locator('.c-reference-item').count(),0);
  if(condition==='L2'){
   await page.click('[data-action="side-tab"][data-tab="u"]');
   assert.equal(await page.locator('#c-understanding-content').isVisible(),true);
   await page.click('[data-action="side-tab"][data-tab="t"]');
   assert.equal(await page.locator('#c-understanding-content').count(),0,'tray tab replaces the understanding');
   assert.equal(await page.locator('.c-side [aria-labelledby="c-tray"]').count(),1);
   await page.click('[data-action="side-tab"][data-tab="u"]');
   assert.ok((await page.locator('.c-summary').count())<=1,'one summary sentence at most');
   const row=page.locator('.c-understanding [data-action="panel-detail"]').filter({hasText:'캐주얼'}).first();
   // 2026-12-11 design C: one tile per feature in a fixed order with a 꼭 switch; a value opens its detail
   assert.equal(await page.locator('.c-intent-zone, [data-drop]').count(),0,'no strength/direction cells');
   assert.equal(await page.locator('.c-ftile[data-feature="Style"] [data-action="panel-detail"]').filter({hasText:'캐주얼'}).count(),1,'style values sit on the style tile');
   const order=await page.locator('.c-ftile:not(.is-guess):not(.is-avoid)').evaluateAll(els=>els.map(e=>e.dataset.feature));
   const fixedOrder=(await state(page)).graph.understanding.feature_order;
   assert.deepEqual(order,[...order].sort((a,b)=>fixedOrder.indexOf(a)-fixedOrder.indexOf(b)),'rows follow the fixed feature order');
   assert.equal(new Set(order).size,order.length,'one row per feature');
   assert.equal(await page.locator('.c-understanding .c-chip-move, .c-understanding [data-panel-op="required"], .c-understanding [data-panel-op="optional"]').count(),0,'no per-chip importance toggle');
   assert.ok((await page.locator('.c-side').boundingBox()).width>=340,'side panel keeps a readable width');
   const beforeMove=await state(page);
   await row.click();
   assert.deepEqual((await state(page)).graph.chat,beforeMove.graph.chat,'selecting a chip only shows its evidence');
   assert.equal(await page.locator('.c-place [data-action="panel-place"]').count(),4,'four placements in the detail');
   await page.locator('[data-placement="required_avoid"]').click();await settle(page);
   let moved=await state(page);
   assert.equal(moved.graph.set_id,beforeMove.graph.set_id,'chip move does not retrieve');
   assert.deepEqual(moved.graph.chat,beforeMove.graph.chat,'chip move does not talk');
   assert.equal(moved.graph.understanding.items.find(i=>i.axis==='Style').polarity,'avoid');
   assert.equal(moved.graph.understanding.items.find(i=>i.axis==='Style').required,true,'one placement updates direction and importance atomically');
   assert.equal(moved.graph.understanding.dirty,false);
   assert.equal(await page.locator('.c-ftile.is-avoid .c-val.is-must').filter({hasText:'캐주얼'}).count(),1,'꼭 피하기 moves to the avoid tile with its 꼭 switch on');
   assert.equal(await page.locator('[data-action="panel-apply"], [data-action="panel-cancel"]').count(),0);
   assert.equal(await page.locator('#free-text').isEnabled(),true);
   await snap(page,'L2-chip-saved');
   await row.click();
   await page.locator('[data-placement="optional_prefer"]').click();await settle(page);
   assert.equal((await state(page)).graph.understanding.items.find(i=>i.axis==='Style').polarity,'prefer');
   assert.equal((await state(page)).graph.understanding.items.find(i=>i.axis==='Style').required,false);
   await row.focus();await page.keyboard.press('Enter');
   const requiredDestination=page.locator('[data-placement="required_prefer"]');
   await requiredDestination.focus();await page.keyboard.press('Enter');await settle(page);
   assert.equal((await state(page)).graph.understanding.items.find(i=>i.axis==='Style').required,true,'keyboard placement');
   await row.click();
   await page.locator('[data-placement="optional_prefer"]').click();await settle(page);
   assert.equal((await state(page)).graph.understanding.items.find(i=>i.axis==='Style').required,false);
   const styleSwitch=page.locator('.c-ftile[data-feature="Style"] [data-action="tile-must"]');
   await styleSwitch.click();await settle(page);
   assert.equal((await state(page)).graph.understanding.items.find(i=>i.axis==='Style').required,true,'the tile switch keeps the feature 꼭');
   await page.locator('.c-ftile[data-feature="Style"] [data-action="tile-must"]').click();await settle(page);
   assert.equal((await state(page)).graph.understanding.items.find(i=>i.axis==='Style').required,false,'and lets it go');
   await row.click();
   await page.locator('.c-intent-detail [data-action="panel-editor"]').click();
   await page.locator('#panel-value').selectOption('Minimal');
   const beforePanel=await state(page);
   await page.locator('[data-form="panel-edit"] button[type="submit"]').click();await settle(page);
   const savedPanel=await state(page);
   assert.equal(savedPanel.graph.set_id,beforePanel.graph.set_id,'saved edit keeps current results');
   assert.deepEqual(savedPanel.graph.chat,beforePanel.graph.chat,'saved edit keeps chat');
   assert.equal(savedPanel.graph.understanding.dirty,false);
   assert.deepEqual(savedPanel.graph.understanding.items.find(i=>i.axis==='Style').values,['Minimal']);
   await snap(page,'L2-panel-silent');
   await page.fill('#free-text','같은 조건으로 다시 보여줘');await page.locator('#free-text').press('Enter');await settle(page);
   const nextTurn=await state(page);
   assert.notEqual(nextTurn.graph.set_id,beforePanel.graph.set_id,'next dialogue retrieves using saved settings');
   const newCards=nextTurn.graph.chat.find(e=>e.set_id===nextTurn.graph.set_id).cards;
   assert.ok(newCards.every(c=>c.facts.Style.includes('Minimal')),'next results obey edited style');
   const original='단정하고 깔끔한 인상을 주는 상의를 원해요.';
   await page.fill('#free-text',original);await page.locator('#free-text').press('Enter');await settle(page);
   const compact=page.locator('.c-understanding .c-val').filter({hasText:'단정함 · 깔끔함'}).first();
   assert.equal(await compact.innerText(),'단정함 · 깔끔함');
   assert.ok(!(await compact.innerText()).includes('원해요'));
   await compact.click();
   assert.ok((await page.locator('.c-intent-detail').innerText()).includes(original));
   await snap(page,'L2-keyword-chips');
   await page.fill('#free-text','빈티지와 스트릿함이 살아있으면. 빈티지한거로 볼래');
   await page.locator('#free-text').press('Enter');await settle(page);
   const unified=page.locator('.c-understanding .c-val').filter({hasText:'빈티지 · 스트리트'});
   assert.equal(await unified.count(),1,'one chip for repeated style wording and PI');
   const grouped=(await state(page)).graph.understanding.items.find(i=>i.chip_label==='빈티지 · 스트리트');
   assert.equal(grouped.member_keys.length,3);
   await unified.click();
   const detail=await page.locator('.c-intent-detail').innerText();
   assert.ok(detail.includes('빈티지와 스트릿함이 살아있으면'));
   assert.ok(detail.includes('빈티지한거로 볼래'));
   await snap(page,'L2-unified-chip');
   const beforeGroup=await state(page);
   await page.locator('[data-placement="required_prefer"]').click();await settle(page);
   const afterGroup=await state(page);
   assert.deepEqual(afterGroup.graph.chat,beforeGroup.graph.chat);
   assert.equal(afterGroup.graph.set_id,beforeGroup.graph.set_id);
   assert.equal(afterGroup.graph.understanding.items.filter(i=>i.chip_label==='빈티지 · 스트리트').length,1);
   await page.locator('.c-understanding .c-val').filter({hasText:'빈티지 · 스트리트'}).click();
   await page.locator('.c-intent-detail [data-panel-op="remove"]').click();await settle(page);
   assert.ok(!(await state(page)).graph.understanding.items.some(i=>/빈티지|스트리트/.test(i.chip_label)));

  }
  const savedBefore = refined.graph.shortlist.length;
  const chosen = (await state(page)).cards.slice(0,2).map(c=>c.product_id);
  await live().nth(0).click();await live().nth(1).click();
  await saveButtons().nth(0).click();await settle(page);
  assert.equal((await state(page)).graph.shortlist.length,savedBefore+1);
  assert.equal(await page.locator('[data-action="similar-go"]').innerText(),'선택한 옷들과 비슷하게 더 보기');
  await page.click('[data-action="similar-go"]');await settle(page);
  const continued=await state(page);
  assert.equal(continued.graph.shortlist.length,savedBefore+1,condition+': similar search never saves the other references');
  assert.ok(continued.graph.shortlist.some(c=>c.product_id===chosen[0]));
  assert.ok(!continued.graph.shortlist.some(c=>c.product_id===chosen[1]));
  assert.ok(continued.cards.length>0);
  assert.ok(continued.cards.every(c=>!chosen.includes(c.product_id)),condition+': no repeated references');
  assert.equal(continued.graph.ask,null);
  await snap(page,condition+'-individual-save-and-similar');
  // One product selection, regardless of which surface displays it. Keep history in view.
  const currentId=continued.cards[0].product_id;
  const savedId=continued.graph.shortlist[0].product_id;
  const pastId=before.cards.find(c=>![currentId,savedId].includes(c.product_id)).product_id;
  const imageFor=id=>page.locator(`.c-thread .c-cards [data-action="object-reference"][data-product="${id}"]`).first();
  await live().nth(0).click();
  const pastPhoto=imageFor(pastId);
  await pastPhoto.scrollIntoViewIfNeeded();
  // Measure before our click handler, after the browser's native focus/scroll on pointer down.
  await pastPhoto.evaluate(e=>e.addEventListener('click',()=>{window.selectionScroll=document.querySelector('.c-thread').scrollTop;},{once:true,capture:true}));
  await pastPhoto.click();
  const [oldScroll,newScroll]=await page.evaluate(()=>[window.selectionScroll,document.querySelector('.c-thread').scrollTop]);
  assert.ok(Math.abs(newScroll-oldScroll)<2,condition+`: historical selection keeps reading position (${oldScroll} -> ${newScroll})`);
  assert.equal(await pastPhoto.evaluate(e=>e===document.activeElement),true,condition+': clicked historical photo keeps focus');
  if(condition==='L2') await page.click('[data-action="side-tab"][data-tab="t"]');
  const sidebar=page.locator(`.c-side [data-action="object-reference"][data-product="${savedId}"]`);
  await sidebar.click();
  assert.equal(await page.locator('.c-reference-item').count(),3,condition+': current, history and shortlist combine');
  assert.equal(await imageFor(savedId).getAttribute('aria-pressed'),'true','saved reference syncs historical photo');
  await imageFor(savedId).click();
  assert.equal(await sidebar.getAttribute('aria-pressed'),'false','same product toggles across surfaces');
  assert.equal(await page.locator('.c-reference-item').count(),2);
  await sidebar.click();
  await page.fill('#free-text','이 세 옷을 비교해줘');
  const unchanged=await state(page);
  await page.route('**/api/command',route=>route.fulfill({status:200,contentType:'application/json',body:JSON.stringify({outcome:'rejected',state:unchanged,error:{code:'context_blocked'}})}),{times:1});
  await page.press('#free-text','Enter');await settle(page);
  assert.equal(await page.inputValue('#free-text'),'이 세 옷을 비교해줘','rejection preserves unsent text');
  assert.equal(await page.locator('.c-reference-item').count(),3,'rejection preserves selected photos');
  await page.press('#free-text','Enter');await settle(page);
  const mixed=await state(page);
  assert.deepEqual(new Set(mixed.graph.chat.at(-2).references.map(c=>c.product_id)),new Set([currentId,pastId,savedId]),condition+': sends exactly the selected products');
  assert.equal(mixed.graph.set_id,unchanged.graph.set_id);
  assert.deepEqual(mixed.graph.shortlist,unchanged.graph.shortlist);
  assert.equal(await page.locator('.c-reference-item').count(),0,'successful send clears all selections');
  assert.equal(await page.locator('.c-cards [data-action="object-reference"][aria-pressed="true"], .c-tray [aria-pressed="true"]').count(),0);
  const beforeComparison=await state(page);
  await openLibrary(page);
  const trayTargets=page.locator('.c-library [data-action="object-reference"]');
  assert.ok(await trayTargets.count()>=2);
  await trayTargets.nth(0).click();await trayTargets.nth(1).click();
  assert.equal(await page.locator('.c-library button.c-card-img[aria-pressed="true"]').count(),2,'shortlist photos select directly');
  await page.click('#c-library-close');
  assert.equal(await page.locator('.c-reference-item').count(),2);
  await page.fill('#free-text','이 두 옷을 비교해줘');await page.press('#free-text','Enter');await settle(page);
  const afterComparison=await state(page);
  assert.equal(afterComparison.graph.set_id,beforeComparison.graph.set_id,'explanation does not recommend');
  assert.deepEqual(afterComparison.graph.shortlist,beforeComparison.graph.shortlist);
  assert.equal(afterComparison.graph.chat.length,beforeComparison.graph.chat.length+2);
  assert.equal(afterComparison.graph.chat.at(-2).references.length,2,'shortlist objects are attached');
  assert.equal(afterComparison.graph.chat.at(-1).cards?.length||0,0);
  assert.equal(await page.locator('.c-reference-item').count(),0,'question references reset after submission');
  await snap(page,condition+'-shortlist-question');

  const distinct=[...new Set(await page.locator('.c-thread .c-cards [data-action="object-reference"]').evaluateAll(els=>els.map(e=>e.dataset.product)))];
  assert.ok(distinct.length>=9);
  for(const id of distinct.slice(0,8))await imageFor(id).click();
  assert.equal(await page.locator('.c-reference-item').count(),8);
  await imageFor(distinct[8]).click();
  assert.equal(await page.locator('.c-reference-item').count(),8,'eight-product request limit');
  assert.equal(await imageFor(distinct[8]).getAttribute('aria-pressed'),'false');
  assert.match(await page.locator('.c-status-slot').innerText(),/8벌까지/);
  while(await page.locator('.c-reference-item').count())await page.locator('.c-reference-item [data-action="object-remove"]').first().click();

  await page.setViewportSize({width:390,height:844});
  if(condition==='L2'){
   await page.click('[data-action="drawer"]');
   const mobileState=await state(page);
   const chip=page.locator('.c-understanding [data-action="panel-detail"]:visible').first();
   await chip.focus();await page.keyboard.press('Enter');
   const destination=page.locator('.c-understanding .c-place [data-action="panel-place"]:not([disabled])').first();
   await destination.focus();await page.keyboard.press('Enter');await settle(page);
   assert.ok(await page.locator('.c-ftile').count()>=1,'feature tiles on mobile');
   assert.equal((await state(page)).graph.understanding.dirty,false);
   assert.equal((await state(page)).graph.set_id,mobileState.graph.set_id);
   assert.deepEqual((await state(page)).graph.chat,mobileState.graph.chat);
   await snap(page,'L2-mobile-chips');
  }
  if(condition==='L2') await page.keyboard.press('Escape');
  await page.click('[data-action="shortlist-drawer"]');
  assert.equal(await page.locator('.c-side[data-open="true"] [aria-labelledby="c-tray"]').count(),1);
  await openLibrary(page);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),true,condition+': no mobile overflow');
  while(await page.locator('.c-library [data-action="tray-remove"]').count()) {
   await page.locator('.c-library [data-action="tray-remove"]').first().click();await settle(page);
  }
  assert.match(await page.locator('.c-library').innerText(),/아직 저장한 옷이 없어요/);
  await snap(page,condition+'-mobile-empty');
  await page.keyboard.press('Escape');assert.equal(await page.locator('.c-library').count(),0);
  await page.keyboard.press('Escape');await page.setViewportSize({width:1440,height:1000});
 }
 assert.ok(threadWidths.every(w=>Math.abs(w-threadWidths[0])<1),'same conversation width in every study condition');
 // A separate fresh request protects implicit comparison independently of saved/selected examples.
 for(const condition of ['B','L1','L2']){
  await page.goto(url+'/?condition='+condition);
  await page.click('.c-top [data-action="end"]');await page.click('[data-action="wrap-end"]');
  await page.waitForSelector('.c-wrap-page');await page.click('[data-action="new"]');
  await page.click('[data-action="gender"][data-gender="women"]');
  await page.click('[data-action="garment"][data-garment="Top"]');await page.click('.c-cta');
  await page.fill('#start-text','밝은 톤으로');await page.press('#start-text','Enter');await settle(page);
  for(let i=0;i<6 && await page.locator('.c-ask.is-live').count();i++){
   await page.locator('.c-ask.is-live [data-choice="skip"]').click();await settle(page);
  }
  const before=await state(page);
  assert.equal(before.cards.length,4);
  if(condition!=='B') assert.ok(before.graph.chat.find(e=>e.set_id===before.graph.set_id).cards.every(c=>c.facts.Tone.includes('Light')));
  await page.fill('#free-text','좀 더 어두운 색감으로');await page.press('#free-text','Enter');await settle(page);
  const after=await state(page),user=after.graph.chat.filter(e=>e.role==='user').at(-1);
  assert.deepEqual(user.comparison_basis,{source:'latest_grid',count:4},condition+': latest group inferred');
  assert.ok(!user.references?.length && !user.picks?.length,condition+': no fabricated image selection');
  assert.deepEqual(after.graph.shortlist,before.graph.shortlist,condition+': comparison never saves');
  assert.ok((await page.locator('.c-comparison-basis').last().innerText()).includes('4벌'));
  if(condition!=='B'){
   assert.ok(after.cards.length>0);
   const assistant=page.locator('.c-row.lumi').filter({has:page.locator('.c-cards:not(.past)')}).locator('.c-assistant').first();
   assert.ok(!(await assistant.innerText()).includes('아직 추천에 반영하지 못했어요'));
   assert.ok(after.graph.chat.find(e=>e.set_id===after.graph.set_id).cards.every(c=>!c.facts.Tone.includes('Light')),condition+': actual darker candidates');
  }
  await snap(page,condition+'-implicit-comparison');
 }
 for(const condition of ['L1','L2']){
  await page.goto(url+'/?condition='+condition);
  await page.click('.c-top [data-action="end"]');await page.click('[data-action="wrap-end"]');
  await page.waitForSelector('.c-wrap-page');await page.click('[data-action="new"]');
  await page.click('[data-action="gender"][data-gender="women"]');
  await page.click('[data-action="garment"][data-garment="Top"]');await page.click('.c-cta');
  await page.fill('#start-text','출근용 옷의 색감은 어느 정도가 좋을지 비교해서 보여줘');await page.press('#start-text','Enter');await settle(page);
  const before=await state(page),question=before.graph.ask;
  assert.equal(question.kind,'degree');assert.equal(question.axis,'Tone');
  assert.equal(question.options.length,3);assert.equal(new Set(question.options.map(o=>o.product_id)).size,3);
  assert.equal(await page.locator('.c-ask.is-live .c-photos img').count(),3,'three real catalog photos');
  await snap(page,condition+'-degree');
  await page.locator('.c-ask.is-live [data-choice="options"]').nth(1).click();await settle(page);
  const after=await state(page);
  assert.equal(after.graph.ask,null);assert.deepEqual(after.graph.shortlist,[],'degree choice is not a save');
  assert.equal(after.operation,'idle');
 }
 await page.setViewportSize({width:1440,height:1000});
 await page.goto(url+'/?condition=L2');
 await page.click('.c-top [data-action="end"]');await page.click('[data-action="wrap-end"]');
 await page.waitForSelector('.c-wrap-page');await page.click('[data-action="new"]');
 await page.click('[data-action="gender"][data-gender="women"]');
 await page.click('[data-action="garment"][data-garment="Top"]');await page.click('.c-cta');
 await page.fill('#start-text','너무 화려하기보다 단정함과 복실함의 경계');await page.press('#start-text','Enter');await settle(page);
 for(let i=0;i<5 && await page.locator('.c-ask.is-live').count();i++){await page.locator('.c-ask.is-live [data-choice="skip"]').click();await settle(page);}
 for(const text of ['너무 털달린 옷보다 적당한 정도로','털이 너무 많이 없으면 좋겠어']){
  await page.fill('#free-text',text);await page.press('#free-text','Enter');await settle(page);
 }
 const panel=page.locator('.c-understanding');
 assert.equal(await panel.locator('.c-val').filter({hasText:/^화려한 디자인$/}).count(),1,'one positive feature in avoidance');
 assert.equal(await panel.locator('.c-ftile.is-avoid .c-val:not(.is-must)').filter({hasText:/^화려한 디자인$/}).count(),1);
 assert.equal(await panel.locator('.c-val').filter({hasText:/^과한 털감$/}).count(),1,'equivalent amounts share one chip');
 assert.equal(await panel.locator('.c-val').filter({hasText:/^단정한 복실함$/}).count(),1,'compound mood keeps both concepts');
 const beforeEvidence=await state(page);
 await panel.locator('.c-val').filter({hasText:/^화려한 디자인$/}).click();
 assert.ok((await panel.locator('.c-intent-detail').innerText()).includes('너무 화려하기보다'),'original quote remains evidence');
 assert.deepEqual((await state(page)).graph.chat,beforeEvidence.graph.chat,'reading evidence is not an input');
 await panel.locator('[data-placement="required_avoid"]').click();await settle(page);
 assert.equal(await panel.locator('.c-ftile.is-avoid .c-val.is-must').filter({hasText:/^화려한 디자인$/}).count(),1,'moving the canonical feature preserves avoidance');
 const contrasts=await panel.locator('.c-val:visible, .c-guess-v:visible').evaluateAll(els=>els.map(el=>{
  const rgb=s=>s.match(/[\d.]+/g).slice(0,3).map(Number).map(v=>{v/=255;return v<=.04045?v/12.92:((v+.055)/1.055)**2.4;});
  const lum=values=>values[0]*.2126+values[1]*.7152+values[2]*.0722;
  const a=lum(rgb(getComputedStyle(el).color)),b=lum(rgb(getComputedStyle(el.closest('.c-ftile')).backgroundColor));
  return (Math.max(a,b)+.05)/(Math.min(a,b)+.05);
 }));
 assert.ok(contrasts.every(ratio=>ratio>=4.5),'chip labels maintain readable contrast');
 await panel.screenshot({path:join(captures,'L2-clean-keywords.png')});
 assert.deepEqual(errors,[]);
 console.log(JSON.stringify({ok:true,conditions:['B','L1','L2'],captures,checks:['save-only','no-preference-on-storage','multi-reference','results-first','popup-links-delete','past-save','shortlist-questions','four-cell-panel','keyboard-placement','atomic-placement','canonical-negation','semantic-chip-dedup','chip-contrast','degree-comparison','mobile']}));
} finally {await browser.close();backend.stdin.end(JSON.stringify({op:'close'})+'\n');}
