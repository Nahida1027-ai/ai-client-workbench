const {chromium}=require('C:/Users/legion/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const fs=require('fs'),path=require('path'),assert=require('assert'),{execFileSync}=require('child_process');
(async()=>{
 const root=path.resolve(__dirname,'..'),ready=JSON.parse(fs.readFileSync(path.join(__dirname,process.env.READY_FILE),'utf8'));
 const seed=()=>JSON.parse(execFileSync(path.join(root,'.venv/Scripts/python.exe'),[path.join(__dirname,'seed_failed_event.py'),path.join(__dirname,process.env.DATA_DIR)],{encoding:'utf8'}));
 const fixture=seed(),browser=await chromium.launch({headless:true,executablePath:'C:/Program Files/Google/Chrome/Application/chrome.exe'});
 const p=await browser.newPage({viewport:{width:1440,height:1050}}),errors=[];p.on('pageerror',e=>errors.push(e.message));
 const login=async(name,password)=>{await require('./ui_mfa.cjs').login(p,ready,name,password);await p.waitForSelector('.cards');};
 await login('ui-owner','ui-testing-password-2026');await p.locator('[data-nav=events]').click();
 const row=p.locator(`[data-event-row="${fixture.id}"]`);await row.waitFor();assert(!(await p.locator('#content').innerText()).includes('PRIVATE_EVENT_BODY'));
 const original=await p.evaluate(id=>api('events/history?id='+id),fixture.id);
 await row.locator('[data-event-history]').click();await p.locator('#dialog h2').filter({hasText:'后台事件处理历史'}).waitFor();assert((await p.locator('#dialog').innerText()).includes('PROCESSING_ERROR'));await p.locator('#dialog [data-close]').click();
 await row.locator('[data-event-retry]').click();await p.locator('[name=reason]').fill('已核对合成测试原记录和本机处理状态，重新排队');await p.locator('[name=password]').fill('wrong-password');await p.locator('#edit-form button[type=submit]').click();await p.locator('#form-error').waitFor({state:'visible'});
 await p.locator('[name=password]').fill('ui-testing-password-2026');await p.locator('#edit-form button[type=submit]').click();await p.locator('#dialog').waitFor({state:'hidden'});
 for(let attempt=0;attempt<150;attempt++){const state=await p.evaluate(id=>api('events/history?id='+id),fixture.id);if(state.event.status==='DONE')break;await p.waitForTimeout(100);}
 const completed=await p.evaluate(id=>api('events/history?id='+id),fixture.id);assert.equal(completed.runs.length,2);assert.equal(completed.retries.length,1);
 assert.equal(await p.evaluate(async id=>(await api('records/lead')).filter(l=>l.source_id===id).length,fixture.source_id),1);
 const duplicate=await p.evaluate(async ({id,version})=>{try{await api('events/retry',{id,version,password:'ui-testing-password-2026',reason:'测试旧版本重复提交应被拒绝'});return false;}catch{return true;}},{id:fixture.id,version:original.event.version});assert(duplicate);
 await p.locator('#event-status').selectOption('DONE');await row.waitFor();await p.screenshot({path:path.join(__dirname,'ui-v08-events.png')});await row.locator('[data-event-history]').click();await p.locator('#dialog h2').filter({hasText:'后台事件处理历史'}).waitFor();await p.screenshot({path:path.join(__dirname,'ui-v08-event-history.png')});await p.locator('#dialog [data-close]').click();
 const other=seed(),name='event-auditor-'+Date.now();await p.evaluate(async ({name,account_id})=>api('users',{name,password:'event-auditor-password',role:'审计只读',accounts:[account_id],owner_password:'ui-testing-password-2026'}),{name,account_id:other.account_id});
 await p.locator('#logout').click();await p.waitForSelector('#auth-form');await login(name,'event-auditor-password');await p.locator('[data-nav=events]').click();const auditRow=p.locator(`[data-event-row="${other.id}"]`);await auditRow.waitFor();assert.equal(await auditRow.locator('[data-event-retry]').count(),0);await auditRow.locator('[data-event-history]').click();await p.locator('#dialog h2').filter({hasText:'后台事件处理历史'}).waitFor();
 assert.deepEqual(errors,[]);console.log(JSON.stringify({events:'failed list, safe history, wrong-password rejection, explicit retry and completed effect',idempotency:'old version rejected, exactly one lead',audit:'account-scoped read-only viewer has history and no retry',errors}));await browser.close();
})().catch(error=>{console.error(error);process.exit(1)});
