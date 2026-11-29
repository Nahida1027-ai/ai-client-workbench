// Real frozen-parent -> frozen-worker extraction. Only owned synthetic files.
const {chromium}=require('C:/Users/legion/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const fs=require('fs'),path=require('path'),assert=require('assert'),factor=require('./ui_mfa.cjs');
(async()=>{
 const ready=JSON.parse(fs.readFileSync(path.join(__dirname,process.env.READY_FILE),'utf8'));
 const browser=await chromium.launch({headless:true,executablePath:'C:/Program Files/Google/Chrome/Application/chrome.exe'}),errors=[];
 try{
  const p=await browser.newPage({viewport:{width:1500,height:1100}});p.on('pageerror',error=>errors.push(error.message));await factor.login(p,ready);
  const stamp=Date.now();const account=await p.evaluate(async name=>{const record=await api('records/account',{record:{name,platform:'B站',business_line:'软件'}});accounts=await api('records/account');scope=record.id;shell();await loadView();return record;},'解析进程验收-'+stamp);
  const fixtures=path.join(__dirname,'v15-parser-fixtures');
  await p.locator('[data-nav=knowledge]').click();await p.locator('[data-action=knowledge_file]').click();
  await p.locator('[name=title]').fill('进程解析手册-'+stamp);await p.locator('[name=business_line]').fill('软件');await p.locator('[name=source]').fill('纯合成隔离验证文件');
  await p.locator('[name=file]').setInputFiles(path.join(fixtures,'worker.txt'));await p.locator('#knowledge-upload button[type=submit]').click();await p.locator('#knowledge-commit').waitFor();
  await p.locator('[name=file]').setInputFiles(path.join(fixtures,'blank.pdf'));assert.equal(await p.locator('#knowledge-commit').count(),0);await p.locator('#knowledge-upload button[type=submit]').click();
  await p.waitForFunction(()=>document.querySelector('#upload-error')?.textContent.includes('OCR'));
  assert.equal(await p.locator('#knowledge-commit').count(),0);
  await p.locator('[name=file]').setInputFiles(path.join(fixtures,'worker.txt'));await p.locator('#knowledge-upload button[type=submit]').click();
  await p.locator('#knowledge-commit').waitFor();assert((await p.locator('#knowledge-import-content').inputValue()).includes('独立进程提取'));
  assert.equal((await p.locator('#upload-error').textContent()).trim(),'');
  let releasePreview;
  const held=new Promise(resolve=>{releasePreview=resolve;});
  const slow=async route=>{await held;await route.continue();};await p.route('**/api/knowledge/preview',slow);
  const oldRequest=p.waitForRequest(request=>request.url().endsWith('/api/knowledge/preview'));
  const oldResponse=p.waitForResponse(response=>response.url().endsWith('/api/knowledge/preview'));
  await p.locator('#knowledge-upload button[type=submit]').click();await oldRequest;
  await p.locator('[name=source]').fill('解析期间修改的合成使用依据');releasePreview();
  assert.equal((await oldResponse).status(),200);
  await p.waitForFunction(()=>!document.querySelector('#knowledge-upload button[type=submit]').disabled);
  assert.equal(await p.locator('#knowledge-commit').count(),0);await p.unroute('**/api/knowledge/preview',slow);
  await p.locator('#knowledge-upload button[type=submit]').click();await p.locator('#knowledge-commit').waitFor();
  await p.screenshot({path:path.join(__dirname,'ui-v15-file-preview.png'),fullPage:true});await p.locator('#knowledge-commit').click();
  await p.getByRole('cell',{name:'进程解析手册-'+stamp,exact:true}).waitFor();
  const formats=[];
  for(const name of ['worker.md','worker.docx','worker.pdf']){
   const result=await p.evaluate(data=>api('knowledge/preview',data),{account_id:account.id,filename:name,base64:fs.readFileSync(path.join(fixtures,name)).toString('base64')});
   assert(result.characters>0&&result.chunks>0);formats.push(name.split('.').at(-1));
  }
  const large='软件说明😀\n'.repeat(30000),data={account_id:account.id,filename:'中文 $() ` 文件.txt',base64:Buffer.from(large).toString('base64')};
  const result=await p.evaluate(data=>api('knowledge/preview',data),data);assert.equal(result.text,large.trim());assert.equal(result.characters,[...large.trim()].length);
  const concurrent=await p.evaluate(async data=>{const jobs=[api('knowledge/preview',data),api('knowledge/preview',data)];const me=await api('me');return {me,results:await Promise.all(jobs)};},data);
  assert.equal(concurrent.results.length,2);assert(concurrent.results.every(r=>r.text===large.trim()));
  assert.deepEqual(errors,[]);console.log(JSON.stringify({upload:'new file clears stale preview; blank PDF rejected; retry clears error; in-flight form changes discard old response; draft persisted',formats:['txt',...formats],large_roundtrip_characters:result.characters,concurrent:'two frozen workers returned complete text; authenticated API remains available',errors}));
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exit(1)});
