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
const captures = process.argv[2] || await mkdtemp(join(tmpdir(), 'lumi-dialogue-'));
await mkdir(captures, {recursive:true});
const backend = spawn(process.env.LUMI_GRAPH_PYTHON || 'python3', ['-u','-B','-W','ignore','-m','tests.chat_browser_fixture'],
 {env:{...process.env,PYTHONPATH:'src:.',LUMI_BROWSER_FAKE_VISION:'1'},stdio:['pipe','pipe','pipe']});
let stderr='';backend.stderr.on('data', b=>stderr+=b);
const lines=createInterface({input:backend.stdout})[Symbol.asyncIterator]();
const {url}=JSON.parse((await Promise.race([lines.next(),new Promise((_,r)=>setTimeout(()=>r(Error(stderr||'fixture timeout')),30000))])).value);
const browser=await chromium.launch({headless:true});
const errors=[];
async function settle(page){await page.waitForTimeout(150);await page.locator('.c-thinking').waitFor({state:'detached',timeout:20000});await page.locator('.c-understanding[aria-busy="true"]').waitFor({state:'detached',timeout:20000});await page.waitForTimeout(200);}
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
  const leftBox=await page.locator('.c-shortlist-side').boundingBox();
  const chatBox=await page.locator('.c-thread').boundingBox();
  assert.ok(leftBox.x+leftBox.width<=chatBox.x,condition+': shortlist on the left');
  threadWidths.push(chatBox.width);
  assert.equal(await page.locator('.c-side .c-tray').count(),0,'shortlist is separate from understanding');
  if(condition==='L2'){
   const rightBox=await page.locator('.c-side').boundingBox();
   assert.ok(rightBox.x>=chatBox.x+chatBox.width,'understanding on the right');
  }

  const live=()=>page.locator('.c-cards:not(.past) button.c-card-img:not([disabled])');
  assert.equal(await live().count(),4,condition+': recommendations');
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
  await page.click('[data-action="tray-view"]');await page.waitForSelector('.c-library');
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
  await page.click('[data-action="reference-input"]');
  assert.equal(await page.locator('.c-reference-item img').count(),2);
  assert.equal(await page.locator('#free-text').evaluate(e=>e===document.activeElement),true);
  await page.fill('#free-text','이 옷들 느낌은 좋고, 좀 더 캐주얼하게');
  await snap(page,condition+'-reference-input');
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
  if(condition!=='B'){
   assert.ok((await reply.innerText()).includes('반영한 내용'));
   assert.equal(await reply.locator('.c-reply-evidence[open]').count(),0,'long processing details folded by default');
   await reply.locator('.c-reply-evidence summary').click();
   assert.ok((await reply.locator('.c-reply-evidence').innerText()).includes('반영'));
   await reply.locator('.c-reply-evidence summary').click();
  }
  await snap(page,condition+'-refined');
  await page.fill('#free-text','이번에는 색을 네이비로 보고 싶어요');
  await page.locator('#free-text').press('Enter');await settle(page);
  const plain = await state(page);
  assert.ok(!plain.graph.chat.filter(e=>e.role==='user').at(-1).references?.length,condition+': references apply only once');
  assert.equal(await page.locator('.c-reference-item').count(),0);
  if(condition==='L2'){
   assert.equal(await page.locator('#c-understanding-content').isVisible(),true);
   await page.click('[data-action="panel-toggle"]');
   assert.equal(await page.locator('#c-understanding-content').isVisible(),false);
   await page.click('[data-action="panel-toggle"]');
   const row=page.locator('.c-intent-item').filter({hasText:'캐주얼'}).first();
   const must=page.locator('.c-understanding [data-drop="must"]');
   const liked=page.locator('.c-understanding [data-drop="liked"]');
   assert.match(await must.innerText(),/꼭 있어야 하는 것/);
   assert.match(await liked.innerText(),/있으면 좋은 것/);
   const beforeMove=await state(page);
   await row.dragTo(must);await settle(page);
   let moved=await state(page);
   assert.equal(moved.graph.set_id,beforeMove.graph.set_id,'chip move does not retrieve');
   assert.deepEqual(moved.graph.chat,beforeMove.graph.chat,'chip move does not talk');
   assert.equal(moved.graph.understanding.items.find(i=>i.axis==='Style').required,true);
   assert.equal(moved.graph.understanding.dirty,false);
   assert.equal(await page.locator('[data-action="panel-apply"], [data-action="panel-cancel"]').count(),0);
   assert.ok(!(await page.locator('body').innerText()).includes('패널의 수정 내용을 먼저 적용하거나 취소해 주세요.'));
   assert.equal(await page.locator('#free-text').isEnabled(),true);
   await snap(page,'L2-chip-saved');
   const requiredChip=must.locator('.c-intent-item').filter({hasText:'캐주얼'}).first();
   await requiredChip.dragTo(liked);await settle(page);
   assert.equal((await state(page)).graph.understanding.items.find(i=>i.axis==='Style').required,false);
   await row.locator('[data-panel-op="required"]').click();
   assert.equal(await page.locator('.c-thinking').count(),0,'panel edit has no chat skeleton');
   await settle(page);
   await must.locator('.c-intent-item').filter({hasText:'캐주얼'}).first().locator('[data-panel-op="optional"]').click();await settle(page);
   await row.locator('[data-action="panel-detail"]').click();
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
   const compact=page.locator('.c-intent-item [data-action="panel-detail"]').filter({hasText:'단정함 · 깔끔함'}).first();
   assert.equal(await compact.innerText(),'단정함 · 깔끔함');
   assert.ok(!(await compact.innerText()).includes('원해요'));
   await compact.click();
   assert.ok((await page.locator('.c-intent-detail').innerText()).includes(original));
   await snap(page,'L2-keyword-chips');
   await page.fill('#free-text','빈티지와 스트릿함이 살아있으면. 빈티지한거로 볼래');
   await page.locator('#free-text').press('Enter');await settle(page);
   const unified=page.locator('.c-intent-item').filter({hasText:'빈티지 · 스트리트'});
   assert.equal(await unified.count(),1,'one chip for repeated style wording and PI');
   const grouped=(await state(page)).graph.understanding.items.find(i=>i.chip_label==='빈티지 · 스트리트');
   assert.equal(grouped.member_keys.length,3);
   await unified.locator('[data-action="panel-detail"]').click();
   const detail=await page.locator('.c-intent-detail').innerText();
   assert.ok(detail.includes('빈티지와 스트릿함이 살아있으면'));
   assert.ok(detail.includes('빈티지한거로 볼래'));
   await snap(page,'L2-unified-chip');
   const beforeGroup=await state(page);
   await unified.locator('[data-panel-op="required"]').click();await settle(page);
   const afterGroup=await state(page);
   assert.deepEqual(afterGroup.graph.chat,beforeGroup.graph.chat);
   assert.equal(afterGroup.graph.set_id,beforeGroup.graph.set_id);
   assert.equal(afterGroup.graph.understanding.items.filter(i=>i.chip_label==='빈티지 · 스트리트').length,1);
   await page.locator('.c-intent-item').filter({hasText:'빈티지 · 스트리트'}).locator('[data-panel-op="remove"]').click();await settle(page);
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
  await page.setViewportSize({width:390,height:844});
  if(condition==='L2'){
   await page.click('[data-action="drawer"]');
   const mobileState=await state(page);
   const arrow=page.locator('.c-understanding .c-chip-move').first();
   await arrow.focus();await page.keyboard.press('Enter');await settle(page);
   assert.equal((await state(page)).graph.understanding.dirty,false);
   assert.equal((await state(page)).graph.set_id,mobileState.graph.set_id);
   assert.deepEqual((await state(page)).graph.chat,mobileState.graph.chat);
   await snap(page,'L2-mobile-chips');
  }
  if(condition==='L2') await page.keyboard.press('Escape');
  await page.click('[data-action="shortlist-drawer"]');
  assert.equal(await page.locator('.c-shortlist-side[data-open="true"]').count(),1);
  await page.click('[data-action="tray-view"]');await page.waitForSelector('.c-library');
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
 assert.deepEqual(errors,[]);
 console.log(JSON.stringify({ok:true,conditions:['B','L1','L2'],captures,checks:['save-only','no-preference-on-storage','multi-reference','results-first','popup-links-delete','mobile']}));
} finally {await browser.close();backend.stdin.end(JSON.stringify({op:'close'})+'\n');}
