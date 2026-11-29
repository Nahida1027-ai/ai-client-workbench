// Stand-in test authenticator and cookie cache; never shipped with the application.
const fs=require('fs'),path=require('path'),crypto=require('crypto'),{execFileSync}=require('child_process');
const root=path.resolve(__dirname,'..'),routed=new WeakMap();
function bindingCode(secret){
 let bits='';for(const letter of secret)bits+='ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'.indexOf(letter).toString(2).padStart(5,'0');
 const key=Buffer.from((bits.match(/.{8}/g)||[]).map(v=>parseInt(v,2))),counter=Buffer.alloc(8);counter.writeBigUInt64BE(BigInt(Math.floor(Date.now()/30000)));
 const digest=crypto.createHmac('sha1',key).update(counter).digest(),offset=digest[19]&15;return String((digest.readUInt32BE(offset)&0x7fffffff)%1000000).padStart(6,'0');
}
async function remember(page,ready,name){
 const origin=new URL(ready.url).origin,file=path.join(__dirname,(process.env.READY_FILE||'fixture')+'.mfa-cookie-cache.json');
 let cache={origin,users:{}};try{const prior=JSON.parse(fs.readFileSync(file,'utf8'));if(prior.origin===origin)cache=prior;}catch{}
 cache.users[name]=await page.context().cookies(origin);fs.writeFileSync(file,JSON.stringify(cache));
}
async function nextCode(page,name){
 for(let count=0;count<12;count++){
  const result=JSON.parse(execFileSync(path.join(root,'.venv/Scripts/python.exe'),[path.join(__dirname,'ui_test_totp.py'),path.join(__dirname,process.env.DATA_DIR),name],{encoding:'utf8'}));
  if(result.code)return result.code;await page.waitForTimeout(Math.min(5000,result.wait_ms));
 }throw Error('Test authenticator did not reach the next time window');
}
async function login(page,ready,name='ui-owner',password='ui-testing-password-2026'){
 let state=routed.get(page);
 if(!state){state={password};routed.set(page,state);await page.route('**/api/**',async route=>{
   const request=route.request();let data;try{data=request.postDataJSON();}catch{}
   if(request.method()==='POST'&&data&&typeof data==='object'&&!new URL(request.url()).pathname.startsWith('/api/mfa/')&&data.reauth_password===undefined){await route.continue({postData:JSON.stringify({...data,reauth_password:state.password})});}else await route.continue();
  });}
 state.password=password;
 const origin=new URL(ready.url).origin,cacheFile=path.join(__dirname,(process.env.READY_FILE||'fixture')+'.mfa-cookie-cache.json');
 let cache={origin,users:{}};try{const stored=JSON.parse(fs.readFileSync(cacheFile,'utf8'));if(stored.origin===origin)cache=stored;}catch{}
 await page.context().clearCookies();if(cache.users[name])await page.context().addCookies(cache.users[name]);
 await page.goto('about:blank');await page.goto(ready.url);
 let status=await page.evaluate(()=>api('mfa/status').catch(()=>null));
 if(!status){
  await page.locator('#auth-form').waitFor();await page.locator('[name=name]').fill(name);await page.locator('[name=password]').fill(password);
  if(await page.locator('[name=confirm]').count())await page.locator('[name=confirm]').fill(password);
  await page.locator('#auth-form button[type=submit]').click();
  for(let i=0;i<80;i++){status=await page.evaluate(()=>api('mfa/status').catch(()=>null));if(status)break;await page.waitForTimeout(100);}
 }
 for(let turn=0;turn<8&&status?.phase!=='full';turn++){
  if(['enroll','recover_enroll','replace_enroll'].includes(status.phase)){
   await page.locator('[data-mfa-secret]').waitFor();const secret=await page.locator('[data-mfa-secret]').textContent();await page.locator('#mfa-form [name=code]').fill(bindingCode(secret));await page.locator('#mfa-form button[type=submit]').click();
  }else if(status.phase==='verify'){
   await page.locator('#mfa-form [name=code]').waitFor();await page.locator('#mfa-form [name=method]').selectOption('totp');await page.locator('#mfa-form [name=code]').fill(await nextCode(page,name));await page.locator('#mfa-form button[type=submit]').click();
  }else if(status.phase==='codes_ack'){
   await page.locator('[data-mfa-codes]').waitFor();await page.locator('#mfa-form [name=saved]').check();await page.locator('#mfa-form button[type=submit]').click();
  }else throw Error('Unexpected fixture MFA phase '+status.phase);
  const prior=status.phase;
  for(let i=0;i<100;i++){
   status=await page.evaluate(()=>api('mfa/status').catch(()=>null));if(status&&status.phase!==prior)break;
   const error=await page.locator('#mfa-error').textContent().catch(()=>'');if(error?.trim())throw Error('Fixture MFA: '+error);await page.waitForTimeout(100);
  }
 }
 if(status?.phase!=='full')throw Error('Fixture did not complete mandatory MFA');
 await page.locator('.topbar').waitFor();cache.users[name]=await page.context().cookies(origin);fs.writeFileSync(cacheFile,JSON.stringify(cache));
}
module.exports={login,nextCode,bindingCode,remember};
