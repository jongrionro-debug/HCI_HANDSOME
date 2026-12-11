/** Final LUMI panel over HTTP/SQLite. Scripted model and fake vision; no external API calls.
 * LUMI_GRAPH_PYTHON=... node tests/check_lumi_panel_browser.mjs [captures]
 */
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createInterface } from 'node:readline';
import { mkdir, mkdtemp } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { chromium } from 'playwright';

const captures=process.argv[2] || await mkdtemp(join(tmpdir(),'lumi-panel-'));
await mkdir(captures,{recursive:true});
const backend=spawn(process.env.LUMI_GRAPH_PYTHON || 'python3',['-u','-B','-W','ignore','-m','tests.chat_browser_fixture'],
  {env:{...process.env,PYTHONPATH:'src:.',LUMI_APP:'on',LUMI_STUDY_CONDITION:'',LUMI_BROWSER_FAKE_VISION:'1'},stdio:['pipe','pipe','pipe']});
let stderr='';backend.stderr.on('data',b=>stderr+=b);
let browser;
try {
  const lines=createInterface({input:backend.stdout})[Symbol.asyncIterator]();
  const first=await Promise.race([lines.next(),new Promise((_,r)=>setTimeout(()=>r(Error(stderr || 'fixture timeout')),30000))]);
  if(first.done) throw Error(stderr || 'fixture exited before serving');
  const {url}=JSON.parse(first.value);
  browser=await chromium.launch({headless:true});
  const page=await browser.newPage({viewport:{width:1440,height:1000},reducedMotion:'reduce'});
  const errors=[];page.on('pageerror',e=>errors.push(e.message));
  let requestId;
  const state=async()=>{
    if(!requestId) {
      const initial=await (await page.request.get(url+'/api/state')).json();
      requestId=initial.requests.find(r=>r.status==='open')?.id;
    }
    return (await page.request.get(url+'/api/state'+(requestId?'?request_id='+encodeURIComponent(requestId):''))).json();
  };
  const settle=async()=>{
    await page.waitForTimeout(150);
    await page.locator('.c-thinking').waitFor({state:'detached',timeout:20000});
    await page.locator('.c-understanding[aria-busy="true"]').waitFor({state:'detached',timeout:20000});
    await page.waitForTimeout(200);
  };
  const say=async(text)=>{await page.fill('#free-text',text);await page.press('#free-text','Enter');await settle();};
  await page.goto(url);
  await page.click('[data-action="home-gender"][data-gender="women"]');
  await page.fill('#home-text','니트 캐주얼하게');await page.press('#home-text','Enter');await settle();
  for(let i=0;i<8 && await page.locator('.c-ask.is-live').count();i++){
    await page.locator('.c-ask.is-live [data-choice="skip"]').click();await settle();
  }
  assert.equal((await state()).lumi_app,true);
  assert.equal((await state()).graph.condition,'L2','final LUMI defaults to L2 without a separate condition setting');
  assert.ok((await state()).graph.understanding);
  const panel=page.locator('.c-understanding');
  const condition=word=>panel.locator('.c-condition').filter({has:page.locator('.c-val',{hasText:word})}).first();
  assert.equal(await panel.locator('.c-intent-detail, [data-action="panel-detail"]').count(),0);
  await say('선택한 옷과 비슷한 옷을 더 보여줘');
  assert.ok(!/추가 요구|선택한 옷과 비슷한 옷을 더 보여줘/.test(await panel.innerText()),'navigation is not a clothing preference');
  const before=await state();
  await condition(/^캐주얼$/).locator('[data-action="tile-must"]').click();await settle();
  await page.waitForTimeout(1700);  // exceeds the removed 1100ms automatic re-pick timer
  const changed=await state();
  assert.equal(changed.graph.set_id,before.graph.set_id,'no automatic cards after a must toggle');
  assert.deepEqual(changed.graph.chat,before.graph.chat);
  assert.equal(changed.graph.understanding.search_pending,true);
  assert.equal(await panel.locator('[data-action="panel-search"]').isEnabled(),true);
  await condition(/^캐주얼$/).locator('[data-action="panel-editor"]').click();
  await page.selectOption('#panel-value','Minimal');
  await panel.locator('[data-form="panel-edit"] button[type="submit"]').click();await settle();
  assert.equal((await state()).graph.set_id,before.graph.set_id,'inline save keeps the current cards');
  assert.equal(await panel.locator('.c-inline-edit').count(),0);
  await page.fill('#free-text','작성 중인 대화');
  await panel.locator('[data-action="panel-search"]').click();await settle();
  const searched=await state();
  assert.notEqual(searched.graph.set_id,before.graph.set_id);
  assert.equal(searched.graph.understanding.search_pending,false);
  assert.ok(searched.graph.chat.find(e=>e.set_id===searched.graph.set_id).cards.every(c=>c.facts.Style.includes('Minimal')));
  assert.equal(await page.inputValue('#free-text'),'작성 중인 대화','applying panel changes preserves the composer draft');
  await page.fill('#free-text','');
  await say('너무 화려하기보다');
  assert.deepEqual(await panel.locator('.c-preference-group').evaluateAll(els=>els.map(e=>e.dataset.preference)).then(a=>a.slice(0,2)),['prefer','avoid']);
  assert.equal(await panel.locator('[data-preference="avoid"] .c-val').filter({hasText:'화려한 디자인'}).count(),1);
  const widths=await panel.locator('.c-ftile').evaluateAll(els=>els.map(e=>e.getBoundingClientRect().width));
  assert.ok(widths.every(w=>Math.abs(w-widths[0])<1),'same feature tile width');
  await page.screenshot({path:join(captures,'desktop.png'),fullPage:true});
  const removed=await state();
  await condition('화려한 디자인').locator('[data-action="panel-editor"]').click();
  assert.equal(await panel.locator('.c-inline-edit').count(),1);
  await condition('화려한 디자인').locator('[data-panel-op="remove"]').click();await settle();
  await page.waitForTimeout(1700);
  assert.equal((await state()).graph.set_id,removed.graph.set_id,'deleting also waits for explicit search');
  assert.equal(await panel.locator('.c-val').filter({hasText:'화려한 디자인'}).count(),0);
  assert.equal(await panel.locator('[data-action="panel-search"]').isEnabled(),true,'deleting the edited chip leaves no stale editor');
  await page.setViewportSize({width:390,height:844});
  await page.click('[data-action="drawer"]');
  const edit=panel.locator('[data-action="panel-editor"]:visible').first();
  await edit.focus();await page.keyboard.press('Enter');
  assert.equal(await panel.locator('.c-inline-edit:visible').count(),1);
  await page.keyboard.press('Escape');
  assert.equal(await panel.locator('.c-inline-edit').count(),0,'Escape cancels the inline editor');
  assert.equal(await panel.isVisible(),true,'cancel keeps the panel open');
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),true);
  await page.screenshot({path:join(captures,'mobile.png'),fullPage:true});
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify({ok:true,captures,checks:['final-app','navigation-filter','direct-edit-delete','no-auto-repick','explicit-search','draft-preserved','equal-width','mobile-keyboard']}));
} finally {
  await browser?.close();
  backend.stdin.write(JSON.stringify({op:'close'})+'\n');backend.stdin.end();
}
