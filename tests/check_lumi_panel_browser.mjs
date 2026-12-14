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
  const commands=[];page.on('request',r=>{if(new URL(r.url()).pathname==='/api/command')commands.push(r.postDataJSON().action.op);});
  const classifierCalls=[];page.on('request',r=>{if(new URL(r.url()).pathname==='/api/talk')classifierCalls.push(r.url());});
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
  await page.fill('#home-text','니트 캐주얼하게 추천해줘');await page.press('#home-text','Enter');await settle();
  for(let i=0;i<8 && await page.locator('.c-ask.is-live').count();i++){
    await page.locator('.c-ask.is-live [data-choice="skip"]').click();await settle();
  }
  assert.equal((await state()).lumi_app,true);
  assert.equal((await state()).graph.condition,'L2','final LUMI defaults to L2 without a separate condition setting');
  assert.ok((await state()).graph.understanding);
  assert.equal(classifierCalls.length,0,'an explicit opening search does not wait for the talk classifier');
  const panel=page.locator('.c-understanding');
  const condition=word=>panel.locator('.c-condition').filter({has:page.locator('.c-val',{hasText:word})}).first();
  assert.equal(await panel.locator('.c-intent-detail, [data-action="panel-detail"]').count(),0);
  assert.equal(await panel.locator('[data-action="panel-search"]').isVisible(),true,'search button is present before editing');
  assert.equal(await panel.locator('[data-action="panel-search"]').isEnabled(),true);
  const unchanged=await state();
  await panel.locator('[data-action="panel-search"]').click();await settle();
  assert.notEqual((await state()).graph.set_id,unchanged.graph.set_id,'search works without any panel edit');
  assert.deepEqual((await state()).graph.understanding.items,unchanged.graph.understanding.items);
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
  assert.equal(await panel.locator('[data-action="panel-search"]').isVisible(),true);
  assert.equal(await panel.locator('[data-action="panel-search"]').isEnabled(),true);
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
  await condition(/^미니멀$/).locator('[data-action="panel-editor"]').click();
  await page.selectOption('#panel-value','Casual');
  const commandStart=commands.length;
  assert.equal(await panel.locator('[data-action="panel-search"]').isEnabled(),true,'editing does not disable search');
  await panel.locator('[data-action="panel-search"]').click();await settle();
  assert.deepEqual(commands.slice(commandStart),['adjust_intent','explore'],'search saves an open editor before retrieving');
  assert.deepEqual((await state()).graph.understanding.items.find(i=>i.axis==='Style').values,['Casual']);
  assert.equal(await panel.locator('.c-inline-edit').count(),0);
  // A crowded state reproduces a long panel without creating fake preferences in the real HTTP/SQLite session.
  const stress=await browser.newPage({viewport:{width:390,height:700},reducedMotion:'reduce'});
  await stress.goto(url);
  const stressState=structuredClone(searched);
  const oldReply=stressState.graph.chat.find(e=>e.cards?.length);
  if(oldReply)oldReply.natural={text:'다시 골랐어요 — 원하신 정도까지 맞추지는 못했어요'};
  const template=stressState.graph.understanding.items.find(i=>i.group!=='guess');
  stressState.graph.understanding.items=Array.from({length:24},(_,i)=>({...template,key:'dense-'+i,chip_label:'취향 '+i}));
  stressState.graph.understanding.items.push({...template,key:'other',feature:'Other',feature_label:'그 밖의 요구',chip_label:'좋은 인상을 주고 싶어요'});
  stressState.graph.understanding.search_pending=true;
  await stress.evaluate(async data=>{
    const {mountConsumer}=await import('/consumer.js');
    const root=document.createElement('div');document.body.replaceChildren(root);
    const view=mountConsumer(root,{state:async()=>structuredClone(data),command:async()=>{throw Error('display-only fixture');}});
    await view.ready;
  },stressState);
  const footer=stress.locator('.c-panel-search');
  await stress.click('[data-action="drawer"]');
  assert.ok(!(await stress.locator('.c-thread').innerText()).includes('원하신 정도까지 맞추지는 못했어요'),'old natural replies omit the removed sentence too');
  assert.ok(!(await stress.locator('.c-understanding').innerText()).includes('그 밖의 요구'));
  assert.ok(await stress.locator('.c-understanding .is-guess .c-condition').count()<=1);
  const footerBox=await footer.boundingBox();
  assert.ok(footerBox.y>=0 && footerBox.y+footerBox.height<=700,'button remains on screen with a long panel');
  const heights=await stress.locator('.c-condition-row').evaluateAll(els=>els.map(e=>e.getBoundingClientRect().height));
  assert.ok(heights.every(h=>h<=40),'conditions use compact rows');
  await stress.locator('#c-understanding-content').evaluate(el=>{el.scrollTop=el.scrollHeight;});
  assert.ok(Math.abs((await footer.boundingBox()).y-footerBox.y)<1,'only the conditions scroll, not the action button');
  await stress.screenshot({path:join(captures,'mobile-long-panel.png'),fullPage:true});
  await stress.close();
  // 2026-12-13: a request for clothes without a category asks it (no 스커트 for men); 원피스 is not sold here
  for(const [gender,text,expect] of [['women','데이트 때 입을 옷 추천해줘',['아우터','상의','바지','스커트']],['men','면접 볼 때 입을 거 찾아줘',['아우터','상의','바지']],
                                     ['women','원피스 추천해줘',['아우터','상의','바지','스커트']]]){
    const scopePage=await browser.newPage({viewport:{width:390,height:844},reducedMotion:'reduce'});
    const started=[];scopePage.on('request',r=>{if(new URL(r.url()).pathname==='/api/command'&&r.postDataJSON().action.op==='start_request')started.push(r.postDataJSON().action);});
    const talked=[];scopePage.on('request',r=>{if(new URL(r.url()).pathname==='/api/talk')talked.push(1);});
    await scopePage.goto(url);await scopePage.click(`[data-action="home-gender"][data-gender="${gender}"]`);
    await scopePage.fill('#home-text',text);await scopePage.press('#home-text','Enter');
    await scopePage.locator('[data-action="scope-garment"]').first().waitFor();
    assert.deepEqual(await scopePage.locator('[data-action="scope-garment"]').allInnerTexts(),expect,text);
    assert.equal(talked.length+started.length,0,'asking the category needs no model call');
    if(text.includes('원피스')) assert.ok((await scopePage.locator('.c-thread').innerText()).includes('원피스는 아직 준비하지 못했어요'));
    await scopePage.click('[data-action="scope-garment"][data-garment="Top"]');
    for(let i=0;i<40&&!started.length;i++) await scopePage.waitForTimeout(100);
    assert.equal(started[0].targets[0].garment_type,'Top');
    assert.equal(started[0].text,text.includes('원피스')?null:text,'the situation words go along, the dress words do not');
    await scopePage.close();
  }
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify({ok:true,captures,checks:['final-app','search-fast-path','navigation-filter','direct-edit-delete','no-auto-repick','explicit-search','draft-preserved','compact-rows','fixed-action','mobile-keyboard','category-question']}));
} finally {
  await browser?.close();
  backend.stdin.write(JSON.stringify({op:'close'})+'\n');backend.stdin.end();
}
