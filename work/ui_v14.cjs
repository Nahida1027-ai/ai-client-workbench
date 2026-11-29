// Uses an isolated test directory and real password/MFA sessions; no Windows task is installed.
const {chromium}=require('C:/Users/legion/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const fs=require('fs'),path=require('path'),assert=require('assert'),factor=require('./ui_mfa.cjs');
(async()=>{
 const ready=JSON.parse(fs.readFileSync(path.join(__dirname,process.env.READY_FILE),'utf8'));
 const browser=await chromium.launch({headless:true,executablePath:'C:/Program Files/Google/Chrome/Application/chrome.exe'}),errors=[];
 try{
  const p=await browser.newPage({viewport:{width:1500,height:1100}});p.on('pageerror',error=>errors.push(error.message));await factor.login(p,ready);
  await p.evaluate(()=>api('logout',{}));await factor.login(p,ready);
  const untilPlan=async(predicate,timeout=15000)=>{const deadline=Date.now()+timeout;while(Date.now()<deadline){const s=await p.evaluate(()=>api('backup-plan'));if(predicate(s))return s;await p.waitForTimeout(500);}throw Error('Backup plan did not reach expected state');};
  await p.locator('[data-nav=settings]').click();await p.locator('#backup-plan-panel').waitFor();
  const initial=await p.evaluate(()=>api('backup-plan'));assert.equal(initial.plan.enabled,false);
  await p.locator('[data-backup-config]').click();await p.locator('#edit-form [name=enabled]').selectOption('启用');await p.locator('#edit-form [name=mode]').selectOption('仅程序运行时');
  await p.locator('#edit-form [name=at]').fill('03:00');await p.locator('#edit-form [name=retention_days]').fill('14');await p.locator('#edit-form [name=password]').fill('wrong-password');await p.locator('#edit-form button[type=submit]').click();
  await p.waitForFunction(()=>document.querySelector('#form-error')?.textContent.includes('密码'));assert.equal((await p.evaluate(()=>api('backup-plan'))).plan.enabled,false);
  await p.locator('#edit-form [name=password]').fill('ui-testing-password-2026');await p.locator('#edit-form button[type=submit]').click();await p.locator('#dialog').waitFor({state:'hidden'});
  await untilPlan(s=>s.plan.enabled&&s.plan.mode==='runtime'&&s.plan.retention_days===14);
  // The independent runtime scheduler, rather than a test calling run_due(), must execute the first backup.
  await untilPlan(s=>s.runtime.last_bytes>0&&s.runs.some(r=>r.plan_revision===s.plan.revision&&r.trigger==='scheduled'&&r.status==='SUCCEEDED'),45000);
  await p.locator('[data-nav=settings]').click();await p.locator('#backup-plan-panel').waitFor();
  const before=await p.evaluate(()=>api('backup-plan'));assert(before.runtime.last_bytes>0);assert.equal(before.plan.task_state,'NOT_CONFIGURED');
  await p.locator('[data-backup-now]').click();await p.locator('#edit-form [name=password]').fill('ui-testing-password-2026');await p.locator('#edit-form button[type=submit]').click();await p.locator('#dialog').waitFor({state:'hidden'});
  await untilPlan(s=>s.runs.length>before.runs.length&&s.runs.some(r=>r.trigger==='manual'&&r.status==='SUCCEEDED'));
  await p.locator('#backup-plan-panel').getByRole('cell',{name:'成功',exact:true}).first().waitFor();await p.screenshot({path:path.join(__dirname,'ui-v14-backup-history.png'),fullPage:true});
  await p.locator('[data-backup-config]').click();await p.locator('#edit-form [name=enabled]').selectOption('关闭');await p.locator('#edit-form [name=password]').fill('ui-testing-password-2026');await p.locator('#edit-form button[type=submit]').click();await p.locator('#dialog').waitFor({state:'hidden'});
  const disabled=await p.evaluate(()=>api('backup-plan'));assert.equal(disabled.plan.enabled,false);assert.equal(disabled.runtime.next_due_at,'');assert.equal(disabled.plan.task_name,'');
  const name='ui-backup-reader-'+Date.now(),password='ui-backup-reader-password';
  await p.evaluate(async({name,password})=>api('users',{name,password,role:'审计只读',accounts:[],owner_password:'ui-testing-password-2026'}),{name,password});
  const reader=await browser.newPage();reader.on('pageerror',error=>errors.push(error.message));await factor.login(reader,ready,name,password);
  assert.equal(await reader.evaluate(async()=>(await fetch('/api/backup-plan')).status),403);assert.equal(await reader.locator('[data-backup-health]').count(),0);
  assert.equal(await reader.locator('[data-nav=settings]').count(),0);assert.equal(await reader.locator('#backup-plan-panel').count(),0);
  assert.deepEqual(errors,[]);console.log(JSON.stringify({plan:'wrong password rejected; owner enabled runtime schedule and retention; disabled after verification',scheduled:'independent runtime scheduler created verified backup',manual:'password-protected immediate backup and persisted success history',roles:'reader cannot read plan or see owner controls',windows:'no scheduled task installed by UI test',errors}));
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exit(1)});
