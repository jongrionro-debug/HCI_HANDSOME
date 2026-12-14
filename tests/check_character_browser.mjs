/** Image LUMI: real HTTP/SQLite, scripted agent and synthetic vision; no external model calls.
 * LUMI_GRAPH_PYTHON=... node tests/check_character_browser.mjs [captures]
 */
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createInterface } from 'node:readline';
import { mkdir, mkdtemp } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { chromium } from 'playwright';

const captures=process.argv[2] || await mkdtemp(join(tmpdir(),'lumi-character-'));
await mkdir(captures,{recursive:true});
const backend=spawn(process.env.LUMI_GRAPH_PYTHON || 'python3',['-u','-B','-W','ignore','-m','tests.chat_browser_fixture'],
 {env:{...process.env,PYTHONPATH:'src:.',LUMI_APP:'on',LUMI_STUDY_CONDITION:'',LUMI_BROWSER_FAKE_VISION:'1'},stdio:['pipe','pipe','pipe']});
let stderr='';backend.stderr.on('data',b=>stderr+=b);
let browser;
try {
 const lines=createInterface({input:backend.stdout})[Symbol.asyncIterator]();
 let fixtureTimeout;
 const first=await Promise.race([lines.next(),new Promise((_,r)=>{fixtureTimeout=setTimeout(()=>r(Error(stderr || 'fixture timeout')),30000);})]);
 clearTimeout(fixtureTimeout);
 if(first.done)throw Error(stderr || 'fixture exited');
 const {url}=JSON.parse(first.value);
 browser=await chromium.launch({headless:true});
 const page=await browser.newPage({viewport:{width:1440,height:1000},reducedMotion:'no-preference'});
 const errors=[];page.on('pageerror',e=>errors.push(e.message));
 const api=[];page.on('request',r=>{const path=new URL(r.url()).pathname;if(path.startsWith('/api/'))api.push(path);});
 let gate=null;
 await page.route('**/api/command',async route=>{
  const action=route.request().postDataJSON().action;
  if(gate?.match(action)){const g=gate;gate=null;g.arrived();await g.wait;}
  await route.continue();
 });
 const hold=match=>{
  let arrived,release;
  const received=new Promise(r=>arrived=r),wait=new Promise(r=>release=r);
  gate={match,wait,arrived};return {received,release};
 };
 const state=async()=>{
  const base=await (await page.request.get(url+'/api/state')).json();
  const id=base.requests.find(r=>r.status==='open')?.id;
  return id?(await (await page.request.get(url+'/api/state?request_id='+encodeURIComponent(id))).json()):base;
 };
 const settle=async()=>{
  await page.waitForTimeout(180);
  await page.locator('.c-thinking, .c-understanding[aria-busy="true"]').waitFor({state:'detached',timeout:20000});
 };
 const cue=mode=>page.locator(`.c-character[data-state="${mode}"]`);
 await page.goto(url);
 await cue('welcome').waitFor();
 const welcome=await cue('welcome').getAttribute('data-reaction');
 await page.click('[data-action="home-gender"][data-gender="women"]');
 assert.equal(await cue('welcome').getAttribute('data-reaction'),welcome,'gender redraw preserves the original welcome');
 await page.waitForTimeout(1600);
 assert.equal(await cue('welcome').count(),0,'welcome ends once');
 assert.equal(await page.locator('.c-character-neutral').evaluate(el=>el.complete && el.naturalWidth===512),true);
 await page.screenshot({path:join(captures,'home-desktop.png'),fullPage:true});
 await page.setViewportSize({width:390,height:667});
 assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),true);
 const homeBox=await page.locator('#home-text').boundingBox();assert.ok(homeBox.y+homeBox.height<=667);
 await page.screenshot({path:join(captures,'home-mobile.png'),fullPage:true});
 await page.setViewportSize({width:1440,height:1000});
 const start=hold(a=>a.op==='start_request');
 await page.fill('#home-text','니트 캐주얼하게 추천해줘');await page.press('#home-text','Enter');await start.received;
 await cue('thinking').waitFor();
 assert.equal(await page.locator('.c-character.is-current').count(),1);
 await page.screenshot({path:join(captures,'processing.png'),fullPage:true});
 start.release();await page.locator('.c-card').first().waitFor();await settle();
 await cue('recommend').waitFor();
 await page.waitForTimeout(650);
 await page.screenshot({path:join(captures,'recommendation.png'),fullPage:true});
 if(await page.locator('.c-ask.is-live').count()) {
  await cue('question').waitFor({timeout:4000});
  await page.screenshot({path:join(captures,'question.png'),fullPage:true});
 }
 for(let i=0;i<8 && await page.locator('.c-ask.is-live').count();i++){
  await page.locator('.c-ask.is-live [data-choice="skip"]').click();await settle();
 }
 const panel=page.locator('.c-understanding');
 const toggle=panel.locator('[data-action="tile-must"]').first();
 const before=await state();
 const save=hold(a=>a.op==='adjust_intent' && a.action==='panel_edit');
 await toggle.click();await save.received;
 assert.equal(await cue('thinking').count(),0,'panel save does not claim to search');
 assert.equal(await cue('saved').count(),0,'no success cue before acknowledgement');
 save.release();await cue('saved').waitFor();
 const savedReaction=await cue('saved').getAttribute('data-reaction');
 assert.equal((await state()).graph.set_id,before.graph.set_id);
 await page.click('[data-action="side-tab"][data-tab="t"]');
 assert.equal(await cue('saved').getAttribute('data-reaction'),savedReaction,'opening a panel does not replay a save');
 await page.waitForTimeout(1600);
 const store=hold(a=>a.op==='grid_feedback' && a.mode==='save');
 await page.locator('.c-card [data-action="card-save"]').first().click();await store.received;
 assert.equal(await cue('thinking').count(),0,'shortlist save is separate from search');
 assert.equal(await cue('saved').count(),0);
 store.release();await cue('saved').waitFor();
 assert.equal((await state()).graph.set_id,before.graph.set_id);
 await page.click('[data-action="side-tab"][data-tab="u"]');
 const search=hold(a=>a.op==='explore');
 await panel.locator('[data-action="panel-search"]').click();await search.received;
 await cue('thinking').waitFor();
 assert.equal(await page.locator('.c-character.is-current').count(),1,'only the current answer moves');
 const history=page.locator('.c-avatar-character .c-character:not(.is-current)');
 assert.ok(await history.count()>0);
 assert.ok((await history.evaluateAll(els=>els.map(el=>getComputedStyle(el).animationName))).every(n=>n==='none'));
 await page.evaluate(()=>{
  Object.defineProperty(document,'hidden',{value:true,configurable:true});document.dispatchEvent(new Event('visibilitychange'));
 });
 assert.equal(await cue('thinking').getAttribute('data-paused'),'true','hidden tab pauses animation');
 await page.evaluate(()=>{
  Object.defineProperty(document,'hidden',{value:false,configurable:true});document.dispatchEvent(new Event('visibilitychange'));
 });
 search.release();await settle();
 assert.notEqual((await state()).graph.set_id,before.graph.set_id);
 await page.setViewportSize({width:1440,height:360});
 await page.locator('.c-thread').evaluate(el=>{el.scrollTop=el.scrollHeight;});
 let offscreenPaused=false;  // a polling loop: waitForFunction needs eval, which the page CSP forbids
 for(let i=0;i<50 && !offscreenPaused;i++){offscreenPaused=await page.evaluate(()=>[...document.querySelectorAll('.c-avatar-character .c-character:not(.is-current)')].some(el=>el.dataset.paused==='true'));if(!offscreenPaused)await page.waitForTimeout(100);}
 assert.ok(offscreenPaused,'an answer scrolled out of view pauses');
 await page.setViewportSize({width:1440,height:1000});

 await page.emulateMedia({reducedMotion:'reduce'});
 await page.setViewportSize({width:390,height:844});
 assert.ok((await page.locator('.c-character').evaluateAll(els=>els.map(el=>getComputedStyle(el).animationName))).every(n=>n==='none'));
 assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),true);
 await page.waitForTimeout(300);  // let the mobile viewport resize finish composing
 await page.screenshot({path:join(captures,'conversation-mobile.png')});
 await page.waitForTimeout(1700);
 // A rejected edit never nods or leaves the request in a processing pose.
 await page.setViewportSize({width:1440,height:1000});
 const rejection=await state();
 await page.route('**/api/command',route=>route.fulfill({json:{outcome:'rejected',state:rejection,error:{code:'invalid_input'}}}),{times:1});
 await panel.locator('[data-action="tile-must"]').first().click();await settle();
 assert.equal(await cue('saved').count(),0);assert.equal(await cue('thinking').count(),0);
 assert.equal(api.filter(p=>p==='/api/talk').length,0,'character never calls a language model');
 await page.click('[data-action="end"]');await page.click('[data-action="wrap-end"]');
 await cue('finish').waitFor();
 assert.deepEqual(errors,[]);

 // A missing garment asks the existing scope question; no invented processing stage or model request.
 const question=await browser.newPage({viewport:{width:390,height:844},reducedMotion:'no-preference'});
 let questionCalls=0;question.on('request',r=>{if(new URL(r.url()).pathname==='/api/talk')questionCalls++;});
 await question.goto(url);await question.click('[data-action="home-gender"][data-gender="women"]');
 await question.fill('#home-text','주말 모임');await question.press('#home-text','Enter');
 await question.locator('.c-scope').waitFor();await question.locator('.c-character[data-state="question"]').waitFor();
 assert.equal(questionCalls,0);await question.screenshot({path:join(captures,'question.png')});
 // Display-only empty-result state uses the same markup/control seam as the real HTTP state.
 const empty=structuredClone(rejection);empty.operation='no_results';empty.error=null;empty.graph.ask=null;
 await question.evaluate(async data=>{
  const {mountConsumer}=await import('/consumer.js');const root=document.createElement('div');document.body.replaceChildren(root);
  const view=mountConsumer(root,{state:async()=>structuredClone(data),command:async()=>{throw Error('display-only');}});await view.ready;
 },empty);
 assert.equal(await question.locator('.c-character[data-state="thinking"], .c-character.is-smile').count(),0);
 await question.fill('#free-text','다른 조건으로 찾을게요');
 await question.close();

 // Slow/failed images cannot block the composer. Both PNG requests fail; the inline original still renders.
 const fallback=await browser.newPage({viewport:{width:390,height:667},reducedMotion:'reduce'});
 await fallback.route('**/brand/lumi-character-*.png',route=>route.abort());
 await fallback.goto(url);await fallback.waitForSelector('#home-text');
 await fallback.click('[data-action="home-gender"][data-gender="women"]');
 await fallback.fill('#home-text','다른 니트를 찾아줘');
 assert.equal(await fallback.locator('#home-text').inputValue(),'다른 니트를 찾아줘');
 await fallback.waitForFunction(()=>{
  const img=document.querySelector('.c-character-fallback');return img?.complete && img.naturalWidth===96 && !document.querySelector('.c-character-neutral');
 });
 assert.equal(await fallback.locator('.c-character').evaluate(el=>getComputedStyle(el).animationName),'none');
 assert.equal(await fallback.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),true);
 const inputBox=await fallback.locator('#home-text').boundingBox();assert.ok(inputBox.y+inputBox.height<=667);
 await fallback.screenshot({path:join(captures,'home-mobile-fallback.png'),fullPage:true});
 await fallback.press('#home-text','Enter');await fallback.locator('.c-card').first().waitFor();
 assert.equal(await fallback.locator('.c-character-neutral').count(),0);
 await fallback.close();
 for(const condition of ['B','L1']){
  const other=await browser.newPage();await other.goto(url+'/?condition='+condition);
  await other.waitForSelector('#home-text');assert.equal(await other.locator('.c-character').count(),0,condition+' remains outside this change');await other.close();
 }
 console.log(JSON.stringify({ok:true,captures,checks:['welcome-once','image-load','request-processing','cards-arrival','question','acknowledged-panel-save','shortlist-save','explicit-search','history-static','visibility','offscreen-paused','reduced-motion','mobile','failed-image-fallback','empty-result-static','conversation-finish','rejected-edit','no-extra-model-call','L2-only']}));
} finally {
 await browser?.close();backend.stdin.write('{"op":"close"}\n');backend.stdin.end();backend.kill();
}
