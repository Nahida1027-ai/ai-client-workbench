const {chromium}=require('C:/Users/legion/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const fs=require('fs'),path=require('path'),assert=require('assert'),factor=require('./ui_mfa.cjs');
(async()=>{
 const ready=JSON.parse(fs.readFileSync(path.join(__dirname,process.env.READY_FILE),'utf8'));
 const browser=await chromium.launch({headless:true,executablePath:'C:/Program Files/Google/Chrome/Application/chrome.exe'}),errors=[];
 const p=await browser.newPage({viewport:{width:1500,height:1100}});p.on('pageerror',error=>errors.push(error.message));await factor.login(p,ready);
 const stamp=Date.now(),account=await p.evaluate(async name=>{const a=await api('records/account',{record:{name,platform:'抖音',business_line:'软件'}});accounts=await api('records/account');return a;},'恢复进度验收-'+stamp);
 const customer=async name=>p.evaluate(async data=>api('records/customer',{record:data}),{account_id:account.id,name,need:'合成恢复验证资料',stage:'待跟进',owner:'ui-owner'});
 const kept=await customer('恢复保留客户-'+stamp);await p.locator('[data-nav=settings]').click();await p.locator('[data-action=backup]').click();await p.locator('[name=password]').fill('ui-testing-password-2026');await p.locator('#edit-form button[type=submit]').click();await p.locator('#dialog').waitFor({state:'hidden'});
 const backup=(await p.evaluate(()=>api('backups')))[0];const removed=await customer('备份之后资料-'+stamp);
 const refusal=await p.evaluate(data=>api('records/suppression',{record:data}),{account_id:account.id,identity:'recovery-ui-'+stamp,scope:'此账号所有用途',reason:'备份之后明确禁止联系'});
 await p.locator('[data-action=restore_backup]').click();const label=await p.locator('[name=backup_label] option').filter({hasText:backup.name}).getAttribute('value');await p.locator('[name=backup_label]').selectOption(label);
 await p.locator('[name=confirmation]').fill('错误');await p.locator('[name=password]').fill('ui-testing-password-2026');await p.locator('#edit-form button[type=submit]').click();await p.waitForFunction(()=>document.querySelector('#form-error')?.textContent.includes('请输入'));
 await p.locator('[name=confirmation]').fill('恢复');await p.locator('[name=password]').fill('wrong-password');await p.locator('#edit-form button[type=submit]').click();await p.waitForFunction(()=>document.querySelector('#form-error')?.textContent.includes('密码'));
 await p.screenshot({path:path.join(__dirname,'ui-v13-recovery-form.png')});
 // Copy only the test stream's metadata before the app's successful reload discards
 // the browser debugging response handle. The product adds no trace cache.
 await p.evaluate(()=>{sessionStorage.removeItem('recovery-test-trace');const original=window.fetch;window.fetch=async function(...args){const response=await original(...args);if(args[0]==='/api/backups/restore-stream'&&response.status===200)response.clone().text().then(text=>sessionStorage.setItem('recovery-test-trace',text));return response;};});
 await p.locator('[name=password]').fill('ui-testing-password-2026');await p.locator('#edit-form button[type=submit]').click();await p.locator('#auth-form').waitFor();
 const trace=await p.evaluate(()=>sessionStorage.getItem('recovery-test-trace'));assert(trace);const events=trace.trim().split('\n').map(line=>JSON.parse(line));
 assert.equal(events.at(-1).type,'result');const phases=events.filter(e=>e.type==='progress').map(e=>e.phase);for(const phase of ['waiting','rollback','integrity','stage_copy','validate','deletions','safety','sanitize','install','complete'])assert(phases.includes(phase),phase);
 assert(!JSON.stringify(events).includes(kept.name));await factor.login(p,ready);
 const current=await p.evaluate(()=>api('records/customer'));assert(current.some(c=>c.id===kept.id));assert(!current.some(c=>c.id===removed.id));
 assert.equal((await p.evaluate(id=>api('record?id='+id),refusal.id)).reason,'备份之后明确禁止联系');
 const restored=await p.evaluate(id=>api('record?id='+id),account.id);assert.equal(restored.status,'恢复后未授权');await p.locator('[data-nav=customer]').click();await p.getByRole('cell',{name:kept.name,exact:true}).waitFor();await p.screenshot({path:path.join(__dirname,'ui-v13-restored.png')});
 assert.deepEqual(errors,[]);console.log(JSON.stringify({confirmation:'explicit text and wrong password rejected',progress:'real authenticated NDJSON includes validation, deletion replay and installation',completion:'full stream result, sessions invalidated and real MFA login',records:'archived customer preserved; post-backup record removed; account unauthorised',errors}));await browser.close();
})().catch(error=>{console.error(error);process.exit(1)});
