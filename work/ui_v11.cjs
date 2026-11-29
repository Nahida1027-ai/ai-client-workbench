const {chromium}=require('C:/Users/legion/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const fs=require('fs'),path=require('path'),assert=require('assert'),factor=require('./ui_mfa.cjs');
(async()=>{
 const ready=JSON.parse(fs.readFileSync(path.join(__dirname,process.env.READY_FILE),'utf8'));
 const browser=await chromium.launch({headless:true,executablePath:'C:/Program Files/Google/Chrome/Application/chrome.exe'}),errors=[];
 const p=await browser.newPage({viewport:{width:1550,height:1080}});p.on('pageerror',error=>errors.push(error.message));
 await factor.login(p,ready);await p.evaluate(()=>api('logout',{}));await factor.login(p,ready);
 const stamp=Date.now(),prefix='批量验收-'+stamp,password='ui-lead-care-password-2026';
 const seed=await p.evaluate(async({prefix,password})=>{
  const account=await api('records/account',{record:{name:prefix,platform:'抖音',business_line:'软件'}});
  const tasks=await api('system-tasks?account_id='+account.id),task=tasks.find(t=>t.task==='source.analyze');
  await api('system-tasks',{account_id:account.id,task:task.task,enabled:false,version:task.version,password:'ui-testing-password-2026'});
  const member=await api('users',{name:prefix+'客服',password,role:'客服',accounts:[account.id],owner_password:'ui-testing-password-2026'}),leads=[];
  for(let i=0;i<34;i++){
   const source=await api('records/source',{record:{account_id:account.id,author_name:prefix+'-'+i,source_type:'主动咨询记录',content_text:'此为合成测试，咨询软件交付方式，编号'+i,collection_basis:'纯合成界面验证资料'}});
   leads.push(await api('action',{name:'analyze',id:source.id}));
  }accounts=await api('records/account');return {account,member,leads};
 },{prefix,password});
 const search=async value=>{await p.locator('#search').fill(value);await p.waitForFunction(value=>view==='lead'&&search===value&&JSON.parse(pageKey)[2]===value&&!document.querySelector('#content[aria-busy]')&&pageResult?.items.every(r=>r.name.includes(value)),value);};
 const submit=async()=>{await p.locator('[name=reason]').fill('已核对选中合成需求，仅作内部处理记录');await p.locator('[name=reauth_password]').fill('ui-testing-password-2026');await p.locator('#edit-form button[type=submit]').click();};
 const closed=async()=>{for(let i=0;i<150;i++){const state=await p.evaluate(()=>({open:document.querySelector('#dialog').open,error:document.querySelector('#form-error')?.textContent,busy:document.querySelector('#edit-form button[type=submit]')?.disabled}));if(!state.open)return;if(state.error&&!state.busy)throw Error('Batch form: '+state.error);await p.waitForTimeout(100);}throw Error('Batch form did not finish');};
 const selectAll=async()=>{await p.locator('#lead-select-page').check();};
 await p.locator('[data-nav=lead]').click();await p.locator('#lead-select-page').waitFor();await search(prefix);await p.waitForFunction(()=>rows.length===30);
 await p.locator('[data-lead-select]').first().check();const first=await p.locator('[data-lead-select]').first().getAttribute('data-lead-select');
 await p.locator('[data-action=next]').click();await p.waitForFunction(()=>page===1&&rows.length===4);console.log('Cross-page selection ready');
 await p.locator('[data-lead-select]').first().check();const second=await p.locator('[data-lead-select]').first().getAttribute('data-lead-select');assert.equal(await p.evaluate(()=>leadSelection.size),2);
 await p.locator('[data-action=lead_bulk_assign]').click();await p.locator('[name=owner_label]').selectOption({label:prefix+'客服（客服）'});
 await p.locator('[name=reason]').fill('核对需求后安排当前客服跟进合成线索');await p.locator('[name=reauth_password]').fill('wrong-password');await p.locator('#edit-form button[type=submit]').click();await p.waitForFunction(()=>document.querySelector('#form-error')?.textContent.includes('密码'));
 assert.equal(await p.evaluate(async id=>(await api('record?id='+id)).owner_id||'',first),'');
 await submit();await closed();await p.waitForFunction(()=>page===0&&!document.querySelector('#content[aria-busy]'));
 for(const id of [first,second])assert.equal(await p.evaluate(async id=>(await api('record?id='+id)).owner_id,id),seed.member.id);
 await selectAll();await p.locator('[data-action=next]').click();await p.waitForFunction(()=>page===1&&rows.length===4);await selectAll();assert.equal(await p.evaluate(()=>leadSelection.size),34);
 await p.locator('[data-action=lead_bulk_tags]').click();await p.locator('[name=tag_mode]').selectOption('增加标签');await p.locator('[name=tag_text]').fill('本周批量验收，ＡＢＣ');await submit();await closed();await p.waitForFunction(()=>!document.querySelector('#content[aria-busy]'));console.log('Assignment and 34-row tag batch ready');
 const all=await p.evaluate(async account=>(await api('records-page/lead?limit=100&account_id='+account)).items,seed.account.id);assert.equal(all.length,34);assert(all.every(r=>r.tags.includes('ABC')&&r.tags.includes('本周批量验收')));
 // Lost success response: an unchanged retry must retain command ID and one business effect.
 await p.locator('[data-lead-select]').first().check();const retryId=await p.locator('[data-lead-select]').first().getAttribute('data-lead-select');
 await p.locator('[data-action=lead_bulk_tags]').click();await p.locator('[name=tag_text]').fill('网络重试验收');let sent;
 const intercept=async route=>{sent=route.request().postDataJSON();const response=await route.fetch();assert.equal(response.status(),200);await response.body();await route.abort('failed');};
 await p.route('**/api/leads/bulk',intercept);await submit();await p.waitForFunction(()=>Boolean(document.querySelector('#form-error')?.textContent));await p.unroute('**/api/leads/bulk',intercept);
 const afterLost=await p.evaluate(id=>api('record?id='+id),retryId);await p.locator('#edit-form button[type=submit]').click();await closed();await p.waitForFunction(()=>!document.querySelector('#content[aria-busy]'));
 assert(sent.command_id);assert.equal((await p.evaluate(id=>api('record?id='+id),retryId)).version,afterLost.version);
 await p.waitForFunction(()=>document.querySelector('#toast')?.textContent.includes('原成功回执'));
 // Any stale row rejects the complete batch.
 await p.locator('[data-lead-select]').nth(0).check();await p.locator('[data-lead-select]').nth(1).check();const selected=await p.evaluate(()=>[...leadSelection.values()]);
 await p.evaluate(id=>api('action',{name:'review',id,data:{status:'待复核',reason:'合成并发修改，必须导致旧批次拒绝'}}),selected[0].id);
 const untouched=await p.evaluate(id=>api('record?id='+id),selected[1].id);
 await p.locator('[data-action=lead_bulk_tags]').click();await p.locator('[name=tag_text]').fill('不得写入');await submit();await p.waitForFunction(()=>document.querySelector('#form-error')?.textContent.includes('整批未执行'));
 assert.equal((await p.evaluate(id=>api('record?id='+id),selected[1].id)).version,untouched.version);await p.locator('#dialog [data-close]').click();
 await p.locator('.page-head [data-action=refresh]').click();await p.waitForFunction(()=>leadSelection.size===0&&!document.querySelector('#content[aria-busy]'));
 await p.locator('[data-lead-select]').first().check();await p.locator('[data-action=lead_bulk_review]').click();await p.locator('[name=status]').selectOption('已确认');await submit();await closed();
 await p.locator('tbody tr[data-record]').first().click();await p.getByText('内部处理历史',{exact:true}).waitFor();assert.equal(await p.locator('#dialog dt').filter({hasText:/^owner_(id|revision)$/}).count(),0);await p.getByText('内部处理历史',{exact:true}).scrollIntoViewIfNeeded();await p.screenshot({path:path.join(__dirname,'ui-v11-bulk-history.png')});await p.locator('#dialog [data-close]').click();await p.screenshot({path:path.join(__dirname,'ui-v11-bulk-leads.png')});
 await p.locator('[data-lead-select]').first().check();await search(prefix+'-0');assert.equal(await p.evaluate(()=>leadSelection.size),0);
 await p.locator('[data-lead-select]').first().check();await p.locator('[data-nav=customer]').click();await p.locator('[data-nav=lead]').click();await p.locator('#lead-select-page').waitFor();assert.equal(await p.evaluate(()=>leadSelection.size),0);
 const care=await browser.newPage();care.on('pageerror',error=>errors.push(error.message));await factor.login(care,ready,prefix+'客服',password);await care.locator('[data-nav=lead]').click();await care.locator('#search').waitFor();assert.equal(await care.locator('[data-lead-select],[data-action^=lead_bulk_]').count(),0);
 assert.equal(await care.evaluate(async()=>{const r=await fetch('/api/leads/assignees?account_id='+accounts[0].id);return r.status;}),403);
 assert.deepEqual(errors,[]);console.log(JSON.stringify({selection:'34 rows across pages; changes of search and page clear selection',assign:'wrong password rejected, current member saved',tags:'NFKC and batch add',retry:'committed response lost; identical retry single effect',conflict:'one stale row rejects all',review:'bulk confirmation with readable history',roles:'care has no bulk entry and endpoint denies',errors}));await browser.close();
})().catch(error=>{console.error(error);process.exit(1)});
