'use strict';
let mfaRenderEpoch=0,mfaPromptPending=null;
const mfaFetch=window.fetch.bind(window);
function mfaStepUpPrompt(challenge){
 if(mfaPromptPending)return Promise.reject(Error('请先完成当前身份验证'));
 mfaPromptPending=new Promise((resolve,reject)=>{
  const dialog=document.createElement('dialog');dialog.id='mfa-stepup';
  dialog.innerHTML=`<div class="dialog-head"><h2>再次验证身份</h2><button data-mfa-cancel aria-label="取消">×</button></div><div class="dialog-body"><p class="subtle">${esc(challenge.error)}。同一组验证码不能重复使用。</p><form id="mfa-stepup-form">${challenge.need_password?fieldHtml('reauth_password',['当前成员的登录密码','password',true]):''}${challenge.need_code?fieldHtml('mfa_code',['验证器中的新6位验证码','text',true]):''}<button type="submit" class="primary">验证并继续</button></form></div>`;
  const cancel=()=>{dialog.close();dialog.remove();reject(Error('已取消身份验证'));};
  dialog.querySelector('[data-mfa-cancel]').onclick=cancel;dialog.addEventListener('cancel',event=>{event.preventDefault();cancel();});
  dialog.querySelector('form').onsubmit=event=>{event.preventDefault();const fields=readForm(event.target);dialog.close();dialog.remove();resolve(fields);};
  const code=dialog.querySelector('[name=mfa_code]');if(code){code.inputMode='numeric';code.autocomplete='one-time-code';code.pattern='[0-9]{6}';code.maxLength=6;}
  document.body.append(dialog);dialog.showModal();
 });return mfaPromptPending.finally(()=>{mfaPromptPending=null;});
}
window.fetch=async function(input,options){
 const response=await mfaFetch(input,options);
 if(response.status!==428||typeof input!=='string'||!input.startsWith('/api/')||options?.method!=='POST')return response;
 const challenge=await response.clone().json();if(challenge.code!=='MFA_STEP_UP')return response;
 const proof=await mfaStepUpPrompt(challenge),body={...JSON.parse(options.body),...proof};
 return mfaFetch(input,{...options,body:JSON.stringify(body)});
};
const originalMfaStart=start,originalMfaAuth=authScreen;
start=async function(){const status=await api('mfa/status');csrf=status.csrf;me=status.user;if(status.phase!=='full')return mfaScreen(status);++mfaRenderEpoch;return originalMfaStart();};
authScreen=async function(initialized){
 try{const status=await api('mfa/status');csrf=status.csrf;me=status.user;if(status.phase!=='full')return mfaScreen(status);return start();}catch{}
 ++mfaRenderEpoch;return originalMfaAuth(initialized);
};
async function mfaScreen(status){
 const epoch=++mfaRenderEpoch,old=$('#dialog');if(old.open)old.close();old.innerHTML='';
 const phase=status.phase;let info=null;
 if(['enroll','recover_enroll','replace_enroll'].includes(phase))info=await api('mfa/enroll/start',{});
 if(epoch!==mfaRenderEpoch)return;
 const title=phase==='verify'?'完成双重验证':phase==='codes_ack'?'保存一次性恢复码':phase==='recover_enroll'?'恢复后重新绑定验证器':phase==='replace_enroll'?'更换验证器':'绑定登录验证器';
 const content=phase==='verify'?`<p class="subtle">${status.recovery_required?'旧验证器已停用，请使用未用过的恢复码重新绑定。':'输入验证器当前显示的6位数字。验证器丢失时，可用一次性恢复码重新绑定。'}</p><form id="mfa-form"><label class="field"><span>验证方式</span><select name="method">${status.recovery_required?'':'<option value="totp">验证器验证码</option>'}<option value="recovery">一次性恢复码</option></select></label>${fieldHtml('code',['验证码或恢复码','text',true])}<p class="error" id="mfa-error"></p><button type="submit" class="primary">验证并继续</button></form>`:
 phase==='codes_ack'?`<p>每条恢复码只能使用一次。验证器丢失时，需要登录密码和其中一条恢复码重新绑定。</p><p class="subtle">请离线安全保存。确认完成后不再回显；重新生成或重新绑定会使旧恢复码全部失效。</p><textarea data-mfa-codes readonly rows="10" class="mono">${esc(status.codes.join('\n'))}</textarea><div class="toolbar"><button id="mfa-download">下载恢复码</button></div><form id="mfa-form"><label class="split"><input name="saved" type="checkbox" required>我已安全保存这些恢复码</label><p class="error" id="mfa-error"></p><button type="submit" class="primary">确认保存并进入工作台</button></form>`:
 info?`<p>在你使用的验证器中扫描下方二维码，或选择手动输入密钥。二维码在本机生成。</p><img class="mfa-qr" alt="绑定验证器二维码" src="${esc(info.qr)}"><p class="subtle small">手动密钥：<span class="mono" data-mfa-secret>${esc(info.secret)}</span></p><p class="subtle small">账号类型设为“基于时间”，输入6位数字完成绑定。绑定前不能访问业务数据。</p><form id="mfa-form">${fieldHtml('code',['验证器当前6位验证码','text',true])}<p class="error" id="mfa-error"></p><button type="submit" class="primary">确认绑定</button></form>`:'<p class="error">验证状态已改变，请重新登录。</p>';
 $('#app').innerHTML=`<div class="auth-page"><div class="auth-story"><div class="eyebrow">AI CLIENT WORKBENCH</div><h1>保护账号<br>按权限开展工作</h1><p>登录密码与验证器共同保护本机成员账号。请确保手机和电脑时间正确，同一组验证码只能使用一次。</p><div class="auth-lines">01　完成双重验证后进入业务<br>02　恢复码仅作重新绑定凭据<br>03　所有者需保存自己的恢复码</div></div><div class="auth-form"><div class="auth-box"><h2>${title}</h2><p class="subtle">${esc(status.user.name)}</p>${content}<p class="subtle small">验证会话5分钟内有效；过期后请重新登录。</p><button id="mfa-logout">退出并重新登录</button></div></div></div>`;
 $('#mfa-logout').onclick=()=>guard(async()=>{try{await api('logout',{});}finally{location.reload();}});
 if(phase==='codes_ack')$('#mfa-download').onclick=()=>download('获客工作台-一次性恢复码.txt',status.codes.join('\n'),'text/plain');
 const input=document.querySelector('#mfa-form [name=code]');
 const setCode=()=>{if(!input)return;const recovery=document.querySelector('[name=method]')?.value==='recovery';input.value='';input.type=recovery?'password':'text';input.maxLength=recovery?128:6;input.inputMode=recovery?'text':'numeric';if(recovery)input.removeAttribute('pattern');else input.pattern='[0-9]{6}';input.autocomplete=recovery?'off':'one-time-code';};
 const select=document.querySelector('#mfa-form [name=method]');if(select)select.onchange=setCode;setCode();
 const form=$('#mfa-form');if(form)form.onsubmit=async event=>{
  event.preventDefault();busy(event.submitter,true);try{
   let result;if(phase==='codes_ack')result=await api('mfa/ack',{saved:form.saved.checked});
   else if(phase==='verify')result=await api('mfa/verify',form.method.value==='recovery'?{recovery_code:form.code.value}:{code:form.code.value});
   else result=await api('mfa/enroll/confirm',{code:form.code.value});
   csrf=result.csrf;me=result.user;await start();
  }catch(error){if(form.isConnected)$('#mfa-error').textContent=error.message;else notify(error.message,true);}finally{busy(event.submitter,false);}
 };
}
const mfaShell=shell;
shell=function(){mfaShell();const button=document.createElement('button');button.id='mfa-manage';button.textContent='双重验证';button.onclick=()=>guard(mfaManage);document.querySelector('.session').prepend(button);};
async function mfaManage(){
 const info=await api('mfa/status');
 const dialog=modal('管理双重验证',`<p>尚有 ${info.recovery_codes_remaining} 条未使用的恢复码。</p><p class="subtle small">更换验证器或重新生成恢复码，需要登录密码及验证器中的新验证码；成功后其他登录失效。验证器和恢复码都丢失的成员，请联系所有者同时重置登录密码与验证器。所有者需使用自己保存的恢复码。</p><div class="toolbar"><button data-mfa-action="mfa/recovery-codes">重新生成恢复码</button><button data-mfa-action="mfa/replace">更换验证器</button></div>`);
 dialog.querySelectorAll('[data-mfa-action]').forEach(button=>button.onclick=()=>guard(async()=>{const result=await api(button.dataset.mfaAction,{});csrf=result.csrf;me=result.user;await start();},button));
}
const mfaUsersView=usersView;
usersView=async function(epoch=loadEpoch){await mfaUsersView(epoch);if(epoch!==loadEpoch)return;
 document.querySelectorAll('[data-user]').forEach(button=>{const id=button.dataset.user,reset=document.createElement('button');reset.dataset.mfaReset=id;reset.textContent='重置成员登录凭据';reset.onclick=()=>formModal('同时重置成员密码与验证器',{new_password:['给此成员设置的新密码（至少10位）','password',true],reason:['已核对成员身份的依据（8至300字）','textarea',true]}, {},async data=>{const result=await api('mfa/member-reset',{id,...data});notify(result.message);});button.after(reset);});
};
api('mfa/status').then(status=>{if(status.phase!=='full'){csrf=status.csrf;me=status.user;return mfaScreen(status);}}).catch(()=>{});
