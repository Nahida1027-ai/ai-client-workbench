const {chromium}=require('C:/Users/legion/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const fs=require('fs'),path=require('path'),factor=require('./ui_mfa.cjs');
(async()=>{const ready=JSON.parse(fs.readFileSync(path.join(__dirname,process.env.READY_FILE),'utf8'));
const browser=await chromium.launch({headless:true,executablePath:'C:/Program Files/Google/Chrome/Application/chrome.exe'}),p=await browser.newPage();await factor.login(p,ready);
console.log(JSON.stringify(await p.evaluate(async()=>{const convs=await api('records/conversation'),docs=await api('records/knowledge'),drafts=await api('records/draft');return {
conversations:convs.map(c=>({id:c.id,name:c.name,account:c.account_id})),knowledge:docs.map(k=>({title:k.title,account:k.account_id,status:k.status})),
drafts:drafts.map(d=>({conversation:convs.find(c=>c.id===d.conversation_id)?.name,account:d.account_id,references:d.knowledge_refs.length}))};})));await browser.close();})().catch(e=>{console.error(e);process.exit(1)});
