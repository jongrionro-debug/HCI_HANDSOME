/** Category continuation over real HTTP/SQLite and two synthetic categories; no external model. */
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {createInterface} from 'node:readline';
import {chromium} from 'playwright';

const backend=spawn(process.env.LUMI_GRAPH_PYTHON || 'python3',['-u','-B','-W','ignore','-m','tests.chat_browser_fixture'],
  {env:{...process.env,PYTHONPATH:'src:.',LUMI_APP:'on',LUMI_STUDY_CONDITION:'L2',LUMI_BROWSER_FAKE_VISION:'1',
    LUMI_BROWSER_LAN:process.env.LUMI_BROWSER_LAN_HOST?'1':'0'},stdio:['pipe','pipe','pipe']});
let stderr='',browser;backend.stderr.on('data',b=>stderr+=b);
try {
  const lines=createInterface({input:backend.stdout})[Symbol.asyncIterator]();
  const first=await Promise.race([lines.next(),new Promise((_,reject)=>setTimeout(()=>reject(Error(stderr||'fixture timeout')),30000))]);
  const address=new URL(JSON.parse(first.value).url);
  if(process.env.LUMI_BROWSER_LAN_HOST)address.hostname=process.env.LUMI_BROWSER_LAN_HOST;
  const url=address.origin;
  browser=await chromium.launch({headless:true});
  const page=await browser.newPage({viewport:{width:390,height:844},reducedMotion:'reduce'});
  const errors=[];page.on('pageerror',e=>errors.push(e.message));
  const commandIds=[];
  page.on('request',r=>{if(new URL(r.url()).pathname==='/api/command')commandIds.push(r.postDataJSON().command_id);});
  const state=async()=>await (await page.request.get(url+'/api/state')).json();
  const settle=async()=>{
    await page.waitForTimeout(150);
    await page.locator('.c-thinking').waitFor({state:'detached',timeout:20000});
  };
  await page.goto(url);
  if(process.env.LUMI_BROWSER_LAN_HOST) {
    assert.equal(await page.evaluate(()=>isSecureContext),false);
    assert.equal(await page.evaluate(()=>typeof crypto.randomUUID),'undefined');
  }
  await page.click('[data-action="home-gender"][data-gender="women"]');
  await page.fill('#home-text','네이비 재킷 추천해줘');await page.press('#home-text','Enter');await settle();
  const original=await state();
  assert.equal(original.request.targets[0].garment_type,'Outer');
  await page.locator('.c-save').first().click();await settle();
  const saved=(await state()).graph.shortlist;
  assert.equal(saved.length,1);
  await page.fill('#free-text','재킷 말고 니트로 보여줘');await page.press('#free-text','Enter');
  await page.waitForFunction(()=>document.querySelector('.c-scope-return'));
  await settle();
  const changed=await state();
  assert.notEqual(changed.request.id,original.request.id);
  assert.equal(changed.request.targets[0].garment_type,'Top');
  assert.ok(changed.cards.length);
  assert.ok(changed.graph.chat.at(-1).cards.every(c=>c.facts.Type.some(t=>['Sweater','Cardigan'].includes(t))));
  assert.ok(changed.graph.understanding.items.some(i=>i.axis==='Color'&&i.values.includes('Navy')&&i.group==='stated'));
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),true);
  await page.fill('#free-text','과하지 않게 귀여우면서 좀 어른스러운 느낌');await page.press('#free-text','Enter');await settle();
  await page.fill('#free-text','비치는 건 절대 싫어');await page.press('#free-text','Enter');await settle();
  await page.click('[data-action="drawer"]');
  const panel=page.locator('.c-understanding');
  assert.ok((await panel.innerText()).includes('과하지 않게 귀여우면서 좀 어른스러운 느낌'));
  assert.ok((await panel.innerText()).includes('비침'));
  assert.ok((await panel.innerText()).includes('상품 확인 필요'));
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),true);
  const capture=process.env.LUMI_SWITCH_CAPTURE;
  if(capture)await page.screenshot({path:capture,fullPage:true});
  await page.keyboard.press('Escape');
  await panel.waitFor({state:'hidden'});
  await page.locator('.c-scope-return [data-action="resume"]').click();await settle();
  const returned=await state();
  assert.equal(returned.request.id,original.request.id);
  assert.deepEqual(returned.graph.shortlist,saved);
  assert.equal(returned.request.targets[0].garment_type,'Outer');
  const continued=[];
  page.on('request',r=>{if(new URL(r.url()).pathname==='/api/command'&&r.postDataJSON().action.continue_from)continued.push(1);});
  await page.route('**/api/talk',async route=>{await new Promise(r=>setTimeout(r,600));await route.continue();});
  await page.fill('#free-text','재킷 말고 니트로 보여줘');await page.press('#free-text','Enter');
  await page.locator('.c-writing').waitFor();
  await page.click('[data-action="home"]');
  await page.waitForTimeout(1200);
  assert.equal(await page.locator('#home-text').count(),1,'a late classification cannot leave the new-conversation screen');
  assert.equal(continued.length,0,'no request starts after the user has left the conversation');
  assert.deepEqual(errors,[]);
  assert.ok(commandIds.length>=5);
  assert.ok(commandIds.every(id=>/^[\da-f]{8}-[\da-f]{4}-4[\da-f]{3}-[89ab][\da-f]{3}-[\da-f]{12}$/i.test(id)));
  assert.equal(new Set(commandIds).size,commandIds.length);
  console.log(JSON.stringify({ok:true,lan:Boolean(process.env.LUMI_BROWSER_LAN_HOST),checks:['category-switch','shared-color','correct-card-types','previous-shortlist','compound-label','physical-unverified','late-response','mobile-layout','command-ids']}));
} finally {
  if(browser)await browser.close();
  backend.stdin.write(JSON.stringify({op:'close'})+'\n');backend.stdin.end();
  await Promise.race([new Promise(r=>backend.once('exit',r)),new Promise(r=>setTimeout(r,5000))]);
  if(backend.exitCode===null)backend.kill('SIGTERM');
}
