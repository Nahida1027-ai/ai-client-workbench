// Synthetic browser workflow; no platform adapter or live business data.
const {chromium}=require('C:/Users/legion/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const fs=require('fs'),path=require('path'),assert=require('assert'),factor=require('./ui_mfa.cjs');
(async()=>{
 const ready=JSON.parse(fs.readFileSync(path.join(__dirname,process.env.READY_FILE),'utf8'));
 const browser=await chromium.launch({headless:true,executablePath:'C:/Program Files/Google/Chrome/Application/chrome.exe'}),errors=[];
 try{
  const p=await browser.newPage({viewport:{width:1500,height:1100}});p.on('pageerror',e=>errors.push(e.message));await factor.login(p,ready);
  const password='ui-testing-password-2026',stamp=Date.now();
  const fixture=await p.evaluate(async stamp=>{
   const a=await api('records/account',{record:{name:'评分甲-'+stamp,platform:'抖音',business_line:'游戏'}});
   const b=await api('records/account',{record:{name:'评分乙-'+stamp,platform:'B站',business_line:'其他'}});
   accounts=await api('records/account');scope='';shell();await loadView();return {a,b};
  },stamp);
  await p.locator('[data-nav=scoring]').click();await p.locator('#scoring-account').waitFor();
  assert.equal(await p.locator('#scoring-panel').count(),0);
  await p.locator('#scoring-account').selectOption(fixture.a.id);await p.locator('#scoring-config').waitFor();
  assert((await p.locator('#scoring-active').textContent()).includes('通用规则'));
  assert(await p.locator('[data-scoring-publish]').isDisabled());
  await p.locator('#scoring-preset').selectOption('delta_escort_draft');await p.locator('[data-scoring-preset]').click();
  const name='三角洲规则 <b>草稿</b> '+stamp;
  await p.locator('#scoring-config [name=name]').fill(name);
  const preview=p.locator('#scoring-preview');await preview.locator('[name=content_text]').fill('三角洲今晚找护航，怎么收费？13812345678');
  await preview.locator('[name=source_type]').selectOption('主动咨询记录');await preview.locator('[name=occurred_at]').fill(new Date(Date.now()-60000).toISOString());
  await preview.locator('button[type=submit]').click();await p.locator('[data-scoring-result]').waitFor();
  assert((await p.locator('[data-scoring-result]').textContent()).includes('86 分'));
  assert(!(await p.locator('[data-scoring-result]').textContent()).includes('13812345678'));
  await preview.locator('[name=content_text]').fill('有没有人周末一起玩？');assert.equal(await p.locator('[data-scoring-result]').count(),0);
  await preview.locator('button[type=submit]').click();await p.locator('[data-scoring-result]').waitFor();
  assert((await p.locator('[data-scoring-result]').textContent()).includes('普通组队'));
  const slow=async route=>{const response=await route.fetch();await p.waitForTimeout(650);await route.fulfill({response});};
  await p.route('**/api/scoring-policy/preview',slow);
  const delayed=p.waitForResponse(r=>r.url().endsWith('/api/scoring-policy/preview'));
  await preview.locator('button[type=submit]').click();await p.locator('#scoring-account').selectOption(fixture.b.id);await delayed;
  await p.waitForFunction(()=>document.querySelector('#scoring-config [name=name]')?.value==='');
  assert.equal(await p.locator('[data-scoring-result]').count(),0);await p.unroute('**/api/scoring-policy/preview',slow);
  await p.locator('#scoring-account').selectOption(fixture.a.id);await p.locator('#scoring-preset').selectOption('delta_escort_draft');await p.locator('[data-scoring-preset]').click();
  await p.locator('#scoring-config [name=name]').fill(name);
  const change=async(button,endpoint)=>{
   await p.locator(button).click();const form=p.locator('#edit-form');
   if(await form.locator('[name=reason]').count())await form.locator('[name=reason]').fill('已核对本账号规则及原文依据，供本次合成验收使用');
   await form.locator('[name=reauth_password]').fill(password);
   const response=p.waitForResponse(r=>new URL(r.url()).pathname==='/api/'+endpoint&&r.request().method()==='POST');
   await form.locator('button[type=submit]').click();assert.equal((await response).status(),200);
   await p.locator('#dialog').waitFor({state:'hidden'});await p.locator('#scoring-config').waitFor();
  };
  await change('[data-scoring-save]','scoring-policy');
  await p.waitForFunction(()=>!document.querySelector('[data-scoring-publish]')?.disabled);
  assert((await p.locator('#scoring-active').textContent()).includes('通用规则'));
  await change('[data-scoring-publish]','scoring-policy/publish');
  await p.waitForFunction(()=>document.querySelector('#scoring-active')?.textContent.includes('版本 1'));
  assert((await p.locator('#scoring-active').textContent()).includes(name));assert.equal(await p.locator('#scoring-active b').count(),0);
  await p.locator('#scoring-config [name=name]').fill('第二版 '+stamp);await change('[data-scoring-save]','scoring-policy');
  await p.waitForFunction(()=>!document.querySelector('[data-scoring-publish]')?.disabled);
  await change('[data-scoring-publish]','scoring-policy/publish');
  await p.waitForFunction(()=>document.querySelector('#scoring-active')?.textContent.includes('版本 2'));
  await p.locator('[data-scoring-history]').click();await p.locator('[data-scoring-revision]').nth(1).waitFor();
  await change('[data-scoring-revision]:last-child [data-scoring-restore]','scoring-policy/restore');
  await p.waitForFunction(name=>document.querySelector('#scoring-config [name=name]')?.value===name,name);
  assert((await p.locator('#scoring-active').textContent()).includes('版本 2'));
  // A concurrent draft edit must be rejected visibly instead of replacing it.
  await p.locator('#scoring-config [name=name]').fill('过期页面提交');await p.locator('[data-scoring-save]').click();
  await p.locator('#edit-form [name=reauth_password]').fill(password);
  await p.evaluate(async account=>{const state=await api('scoring-policy?account_id='+account);await api('scoring-policy',{account_id:account,version:state.version,config:{...state.draft,name:'另一个页面已保存'}});},fixture.a.id);
  await p.locator('#edit-form button[type=submit]').click();await p.waitForFunction(()=>document.querySelector('#form-error')?.textContent.includes('已改变'));
  await p.locator('#dialog [data-close]').click();p.once('dialog',d=>d.accept());await p.locator('#content [data-action=refresh]').click();
  await p.waitForFunction(()=>document.querySelector('#scoring-config [name=name]')?.value==='另一个页面已保存');
  await p.screenshot({path:path.join(__dirname,'ui-v16-scoring-owner.png'),fullPage:true});
  const lead=await p.evaluate(async account=>{
   const source=await api('records/source',{record:{account_id:account,source_type:'主动咨询记录',content_text:'三角洲今晚找护航，怎么收费？',occurred_at:new Date().toISOString(),collection_basis:'完全合成的界面验收样本'}});
   let lead;for(let i=0;i<12;i++)lead=await api('action',{name:'analyze',id:source.id});return lead;
  },fixture.a.id);
  await p.locator('[data-nav=lead]').click();await p.locator(`[data-record="${lead.id}"]`).click();await p.locator('[data-detail=score_history]').click();
  await p.waitForFunction(()=>document.querySelectorAll('[data-score-evaluation]').length===10);
  await p.locator('[data-score-history-more]').click();await p.waitForFunction(()=>document.querySelectorAll('[data-score-evaluation]').length>=12);
  assert((await p.locator('#scoring-lead-history').textContent()).includes('第二版'));await p.screenshot({path:path.join(__dirname,'ui-v16-score-history.png')});
  await p.locator('#dialog [data-close]').click();
  const opName='scoring-operator-'+stamp;await p.evaluate(async data=>api('users',data),{name:opName,password,role:'运营',accounts:[fixture.a.id],owner_password:password});
  const op=await browser.newPage({viewport:{width:1400,height:1000}});op.on('pageerror',e=>errors.push(e.message));await factor.login(op,ready,opName,password);
  await op.locator('[data-nav=scoring]').click();await op.locator('#scoring-account').selectOption(fixture.a.id);await op.locator('#scoring-config').waitFor();
  assert.equal(await op.locator('#scoring-account option').count(),2);assert(await op.locator('#scoring-config [name=name]').isDisabled());assert.equal(await op.locator('[data-scoring-save]').count(),0);
  await op.locator('#scoring-preview [name=content_text]').fill('三角洲护航多少钱');await op.locator('#scoring-preview button[type=submit]').click();await op.locator('[data-scoring-result]').waitFor();
  await op.screenshot({path:path.join(__dirname,'ui-v16-scoring-operator.png'),fullPage:true});
  assert.deepEqual(errors,[]);console.log(JSON.stringify({policy:'draft -> publish -> immutable v2 -> v1 restored only to draft; stale write rejected',preview:'masked output; input changes clear result; delayed response cannot cross accounts',history:'12 persisted evaluations paginated through the real UI',operator:'one authorized account; read-only config and working preview',errors}));
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exit(1)});
