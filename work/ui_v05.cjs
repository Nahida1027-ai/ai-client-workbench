const {chromium}=require('C:/Users/legion/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const fs=require('fs'),path=require('path'),assert=require('assert');
(async()=>{
 const ready=JSON.parse(fs.readFileSync(path.join(__dirname,process.env.READY_FILE||'v05-ready.json'),'utf8'));
 const browser=await chromium.launch({headless:true,executablePath:'C:/Program Files/Google/Chrome/Application/chrome.exe'});
 const p=await browser.newPage({viewport:{width:1440,height:1100}}),errors=[];p.on('pageerror',e=>errors.push(e.message));p.on('dialog',d=>d.accept());
 await require('./ui_mfa.cjs').login(p,ready);await p.waitForSelector('.cards');
 await p.evaluate(async()=>{
  const account=(await api('records/account'))[0];
  await api('records/source',{record:{account_id:account.id,content_text:'早期目标V05唯一线索',source_type:'主动咨询记录',collection_basis:'合成界面测试',external_id:'v05-old'}});
 });await p.waitForTimeout(1100);
 await p.evaluate(async()=>{const account=(await api('records/account'))[0];for(let i=0;i<40;i++)await api('records/source',{record:{account_id:account.id,content_text:'新版分页合成来源'+i,source_type:'主动咨询记录',collection_basis:'合成界面测试',external_id:'v05-source-'+i}});
  for(let i=0;i<35;i++)await api('records/customer',{record:{account_id:account.id,name:'分页客户'+i,identity:'customer-v05-'+i,need:'分页客户关联测试',stage:'待跟进',owner:'ui-owner'}});
 });
 await p.locator('[data-nav=source]').click();await p.locator('tr[data-record]').first().waitFor();assert.equal(await p.locator('tr[data-record]').count(),30);
 const first=await p.locator('tr[data-record]').first().getAttribute('data-record');await p.locator('[data-action=next]').click();await p.waitForFunction(id=>document.querySelector('tr[data-record]')?.dataset.record!==id,first);assert((await p.locator('.pagination').textContent()).includes('第 2 页'));
 await p.locator('[data-action=prev]').click();await p.waitForFunction(()=>document.querySelector('.pagination')?.textContent.includes('第 1 页'));
 await p.locator('#search').fill('早期目标V05');await p.waitForFunction(()=>document.querySelectorAll('tr[data-record]').length===1&&document.querySelector('tbody')?.textContent.includes('早期目标V05'));
 await p.screenshot({path:path.join(__dirname,'ui-v05-search.png')});
 await p.evaluate(()=>{window.showSaveFilePicker=undefined;});const downloaded=p.waitForEvent('download');await p.locator('[data-action=export]').click();await p.locator('[name=password]').fill('ui-testing-password-2026');await p.locator('#edit-form button[type=submit]').click();const file=await downloaded;const location=await file.path();const text=fs.readFileSync(location,'utf8');assert(text.includes('早期目标V05唯一线索'));assert(!text.includes('新版分页合成来源'));await p.locator('#dialog').waitFor({state:'hidden'});
 await p.locator('[data-nav=task]').click();await p.locator('[data-action=new]').click();await p.locator('[data-customer-picker] option').nth(1).waitFor({state:'attached'});
 if(await p.locator('[data-customer-more]').isVisible())await p.locator('[data-customer-more]').click();await p.locator('[data-customer-query]').fill('customer-v05-34');await p.waitForFunction(()=>document.querySelector('[data-customer-picker]')?.textContent.includes('分页客户34'));
 const option=await p.locator('[data-customer-picker] option').filter({hasText:'分页客户34'}).getAttribute('value');await p.locator('[data-customer-picker]').selectOption(option);await p.locator('[name=title]').fill('关联全部客户范围的跟进');await p.locator('#edit-form button[type=submit]').click();await p.locator('#dialog').waitFor({state:'hidden'});
 await p.screenshot({path:path.join(__dirname,'ui-v05-task.png')});
 assert.deepEqual(errors,[]);console.log(JSON.stringify({paging:'30 rows, next/previous server cursor',search:'old record beyond first page',export:'real filtered CSV download',customer:'query and select beyond initial choices',errors}));await browser.close();
})().catch(e=>{console.error(e);process.exit(1)});
