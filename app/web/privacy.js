'use strict';
let access={read_kinds:[],write_kinds:[]};
Object.assign(aliases,{contact_present:'已保存联系方式'});
const canRead=kind=>access.read_kinds?.includes(kind),canWrite=kind=>access.write_kinds?.includes(kind);
start=async function(){
 const result=await api('me');me=result.user;csrf=result.csrf;schemas=result.schemas;access=result.capabilities;
 rows=[];customerCache=[];pageResult=null;pageKey='';pageCursors=[''];lastListedView='';search='';page=0;
 const dialog=$('#dialog');if(dialog.open)dialog.close();dialog.innerHTML='';
 accounts=await api('records/account');if(scope&&!accounts.some(a=>a.id===scope))scope='';
 if(me.role==='知识管理员')view='knowledge';else if(['users','settings'].includes(view)&&!access.manage_members)view='dashboard';
 shell();await loadView();
};
const privateShell=shell;
shell=function(){privateShell();document.querySelectorAll('[data-nav]').forEach(b=>{
 const kind=b.dataset.nav;
 if(schemas[kind]&&!canRead(kind)||['users','settings','autocare'].includes(kind)&&!access.manage_members||kind==='audit'&&!access.audit||['metrics','dashboard'].includes(kind)&&me.role==='知识管理员')b.remove();
});document.querySelector('.side-foot').innerHTML='本机模式 · v0.18.0<br>官方接入待验证<br>外发默认暂停';};
const privateCollection=renderCollection;
renderCollection=function(){privateCollection();if(!canWrite(view))document.querySelectorAll('[data-action=new]').forEach(b=>b.remove());
 if(!canWrite('source'))document.querySelectorAll('[data-action=import],[data-action=bulk_analyze]').forEach(b=>b.remove());
 if(!canWrite('knowledge'))document.querySelectorAll('[data-action=knowledge_file],[data-action=semantic_index]').forEach(b=>b.remove());
 if(!canWrite('conversation'))document.querySelectorAll('[data-action=permission_record]').forEach(b=>b.remove());
 if(!access.export)document.querySelectorAll('[data-action=export]').forEach(b=>b.remove());
 if(!canWrite('source'))document.querySelectorAll('[data-import]').forEach(b=>b.remove());
};
const privateShowDetail=showDetail;
showDetail=function(record){if(!record)return;const visible={...record};Object.defineProperty(visible,'private_fields',{value:record.private_fields,enumerable:false});return privateShowDetail(visible);};
const privateActions=recordActions;
recordActions=function(r){
 if(me.role==='审计只读')return [];
 let actions=privateActions(r);const owner=me.role==='所有者',ops=owner||me.role==='运营',care=canWrite('conversation');
 actions=actions.filter(([,a])=>{
  if(['delete','oauth','oauth_finish','revoke','publish','archive','toggle_rule','reconcile_delivery','autocare_enable_conversation'].includes(a))return owner;
  if(['analyze','analyze_ai','confirm','reject'].includes(a))return ops;
  if(a==='edit')return canWrite(r.kind);
  if(a==='to_customer'||['link_identity','unlink_identity'].includes(a))return canWrite('customer');
  if(['draft','draft_ai','takeover','release','suppress','approve_draft','send','check_delivery','autocare_evaluate','autocare_review','add_activity','copy'].includes(a))return care;
  if(a==='complete')return canWrite('task');
  if(a==='revoke_permission')return care;
  if(a==='related_identities'||a==='timeline')return me.role!=='审计只读';
  return true;
 });
 if(owner&&r.kind==='account'&&r.platform==='抖音'&&r.status==='已授权')actions.push(['刷新抖音授权','oauth_refresh']);
 if(owner&&r.kind==='account'&&r.platform==='抖音')actions.push(['抖音撤权回调','oauth_webhook']);
 if(access.reveal_contact&&(r.private_fields?.length||r.contact_present))actions.push(['按用途查看完整联系信息','sensitive_view']);
 return actions;
};
const privateDetail=detailAction;
detailAction=async function(action,r){
 if(action==='oauth_webhook'){
  const state=r.application_id?await api('oauth/webhook-config?application_id='+encodeURIComponent(r.application_id)):null;
  const fields={application_id:['抖音应用 Client Key','text',true],action:['操作','select',true,['设置验签密钥','移除验签密钥']],
    client_secret:['应用 Client Secret（设置时填写）','password',false],reauth_password:['再次验证所有者登录密码','password',true]};
  const dialog=formModal('抖音撤权回调',fields,{application_id:r.application_id||'',action:'设置验签密钥'},async data=>{
   const result=await api('oauth/webhook-config',{...data,action:data.action==='移除验签密钥'?'remove':'set'});
   notify(result.configured?'验签密钥已配置':'验签密钥已移除');
  },'保存回调配置');
  const info=document.createElement('p');info.className='notice';
  info.textContent=state?`${state.configured?'已配置验签密钥':'待配置验签密钥'}。${state.listener_port?`本机回调端口 ${state.listener_port}，路径 ${state.callback_path}。`:'可通过启动参数启用独立回调端口。'} 已撤权 ${state.receipts.revoked||0} 条，待核对账号归属 ${state.receipts.unmapped||0} 条。`:'配置应用验签密钥后，可在独立回调端口接收平台撤权通知。';
  dialog.querySelector('#edit-form').prepend(info);
  return;
 }
 if(action==='oauth_refresh'){
  formModal('刷新抖音授权',{reauth_password:['再次验证所有者登录密码','password',true]}, {},async data=>{
   const result=await api('oauth/refresh',{account_id:r.id,...data});
   accounts=await api('records/account');
   notify(result.status==='已授权'?`授权已刷新，有效至 ${formatTime(result.expires_at)}`:'当前应用权限已变更，请重新发起官方授权');
  },'确认刷新');
  return;
 }
 if(action!=='sensitive_view')return privateDetail(action,r);
 formModal('查看被隐藏的联系信息',{reason:['本次查看用途（8至300字，不要重复联系方式）','textarea',true],password:['再次验证当前成员的登录密码','password',true]}, {},async data=>{
  const result=await api('sensitive/view',{id:r.id,...data});
  {
   const labels=Object.fromEntries(Object.entries(schemas[r.kind]?.fields||{}).map(([k,v])=>[k,v[0]]));
   const dialog=modal('本次用途下查看 · 60秒后收起',`<p class="subtle small">已记录查看人、账号、用途及时间。本次查看不授予平台联系许可。</p><dl class="detail-grid" data-sensitive-body>${Object.entries(result.fields).map(([key,value])=>`<dt>${esc(labels[key]||aliases[key]||key)}</dt><dd>${esc(typeof value==='object'?JSON.stringify(value,null,2):value)}</dd>`).join('')}</dl>`);
   const body=dialog.querySelector('[data-sensitive-body]');
   const clear=()=>{result.fields={};if(body.isConnected)body.textContent='本次展示已结束，请按用途重新验证后查看。';};
   const timer=setTimeout(clear,result.display_seconds*1000);dialog.addEventListener('close',()=>{clearTimeout(timer);clear();},{once:true});
  }
 },'验证用途并查看');
};
const privateEdit=editRecord;
editRecord=async function(record){
 const kind=record?.kind||view;
 if(!canWrite(kind))throw Error('当前角色不能编辑此类记录');
 if(kind!=='customer')return privateEdit(record);
 const values={...record};
 if(!record){values.account_id=scope||accounts[0]?.id||'';values.owner=me.name;values.stage='待跟进';}
 const fields={...schemas.customer.fields};
 if(record){fields.contact_action=['联系方式处理方式','select',true,['保持不变','更新联系方式','清除联系方式']];values.contact_action='保持不变';values.contact='';values.contact_basis='';fields.contact=['新的完整联系方式（仅更新时填写）','text',false];fields.contact_basis=['新的处理依据（仅更新时填写）','textarea',false];}
 const dialog=formModal((record?'编辑':'新增')+' · 客户 CRM',fields,values,async data=>{
  if(record)data.contact_action={'保持不变':'keep','更新联系方式':'set','清除联系方式':'clear'}[data.contact_action];
  if(data.contact_action==='clear'&&!confirm('清除此客户当前联系方式？历史导出和备份仍需按政策管理。'))throw Error('已取消清除');
  await api('records/customer',{record:data,id:record?.id,version:record?.version});notify('客户已保存，默认展示脱敏联系信息');
 });
 if(record){const select=dialog.querySelector('[name=contact_action]'),contact=dialog.querySelector('[name=contact]'),basis=dialog.querySelector('[name=contact_basis]');const change=()=>{contact.disabled=basis.disabled=select.value!=='更新联系方式';contact.required=basis.required=select.value==='更新联系方式';};select.onchange=change;change();}
};
const privateTop=topAction;
topAction=async function(action){
 if(action!=='export')return privateTop(action);
 const kind=view,account_id=scope,q=search;
 formModal('导出当前范围',{password:['再次验证所有者登录密码','password',true],include_sensitive:['联系信息','select',true,['默认脱敏','包含完整联系信息']],reason:['完整导出的用途（仅选择完整时必填，8至300字）','textarea',false]}, {},async data=>{
  let writable;
  try{
   const handle=window.showSaveFilePicker?await window.showSaveFilePicker({suggestedName:kind+'.csv',types:[{description:'CSV文件',accept:{'text/csv':['.csv']}}]}):null;
   const response=await fetch('/api/export/stream',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF':csrf},body:JSON.stringify({...data,include_sensitive:data.include_sensitive==='包含完整联系信息',kind,account_id,q})});
   if(!response.ok)throw Error((await response.json()).error||'导出失败');
   if(handle){writable=await handle.createWritable();const reader=response.body.getReader();while(true){const item=await reader.read();if(item.done)break;await writable.write(item.value);}await writable.close();writable=null;}
   else{const blob=await response.blob(),link=document.createElement('a');link.href=URL.createObjectURL(blob);link.download=kind+'.csv';link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);}
   notify('已完整导出 '+response.headers.get('X-Export-Rows')+' 条');
  }catch(error){if(writable)await writable.abort().catch(()=>{});if(error.name==='AbortError')throw Error('已取消保存');throw error;}
 },'验证并导出');
};
const privateUsers=usersView;
usersView=async function(epoch=loadEpoch){await privateUsers(epoch);if(epoch!==loadEpoch)return;document.querySelectorAll('[data-user]').forEach(b=>b.textContent='角色、账号与联系信息权限');};
memberModal=function(user){
 const edit=!!user,roles=['运营','客服','知识管理员','审计只读'];
 const dialog=modal(edit?'修改成员权限':'新增成员',`<form id="user-form">${edit?`<p>${esc(user.name)}</p>${fieldHtml('role',['角色','select',true,roles],user.role)}${fieldHtml('password',['再次验证当前所有者密码','password',true])}`:fieldHtml('name',['用户名','text',true])+fieldHtml('password',['新成员密码（至少10位）','password',true])+fieldHtml('role',['角色','select',true,roles],'客服')}<label class="field"><span>获准经营账号（按Ctrl多选）</span><select name="accounts" multiple size="5">${accounts.map(a=>`<option value="${a.id}" ${user&&JSON.parse(user.accounts).includes(a.id)?'selected':''}>${esc(a.name)} · ${esc(a.platform)}</option>`).join('')}</select></label>${edit?`<label class="split"><input type="checkbox" name="active" ${user.active?'checked':''}>允许登录</label><label class="split"><input type="checkbox" name="contact_access" ${user.permissions?.includes('contact.view')?'checked':''}>允许按用途验证后查看完整联系信息</label>`:'<p class="subtle small">新成员默认无完整联系信息查看权限。创建后可再单独分配。</p>'}<p class="error" id="member-error"></p><button type="submit" class="primary">保存</button></form>`);
 const form=dialog.querySelector('form');
 if(edit){const role=form.querySelector('[name=role]'),check=form.querySelector('[name=contact_access]');role.onchange=()=>{check.disabled=!['运营','客服'].includes(role.value);if(check.disabled)check.checked=false;};role.onchange();}
 if(!edit){const field=document.createElement('div');field.innerHTML=fieldHtml('owner_password',['再次验证当前所有者密码','password',true]);form.querySelector('.error').before(field);}
 form.onsubmit=async e=>{e.preventDefault();busy(e.submitter,true);try{const data=readForm(form);data.accounts=[...form.querySelector('[name=accounts]').selectedOptions].map(o=>o.value);if(edit){data.id=user.id;data.active=form.querySelector('[name=active]').checked;data.contact_access=form.querySelector('[name=contact_access]').checked;}await api(edit?'user-access':'users',data);dialog.close();notify('成员权限已保存，受影响成员需重新登录');await loadView();}catch(error){form.querySelector('.error').textContent=error.message;}finally{busy(e.submitter,false);}};
};
const taskSettings=settingsView;
settingsView=async function(epoch=loadEpoch){await taskSettings(epoch);if(epoch!==loadEpoch||view!=='settings')return;
 const panel=document.createElement('section');panel.className='panel';panel.innerHTML='<h2>后台任务权限</h2><p class="subtle small">按经营账号暂停或恢复评分、导入、客服评估、队列执行、到期清理和索引回填。系统任务无登录账号，不具备所有者权限。恢复任务不会开放官方平台能力。</p><button data-action="system_tasks">管理后台任务</button>';$('#content').append(panel);
 panel.querySelector('button').onclick=()=>guard(()=>systemTasksModal());
};
async function systemTasksModal(){
 if(!accounts.length)throw Error('请先登记经营账号');
 const dialog=modal('经营账号的后台任务',fieldHtml('task_account',['经营账号','account',true],scope||accounts[0].id)+'<div data-task-list></div><p class="subtle small">到期清理暂停期间，过期来源会继续保留。索引回填暂停不影响新记录正常维护索引。已暂停的导入需在导入页面人工继续。已取消待发消息须重新审核提交；未知结果不会重发。</p>');
 const accountSelect=dialog.querySelector('[name=task_account]');
 const render=async()=>{
  const account_id=accountSelect.value,items=await api('system-tasks?account_id='+encodeURIComponent(account_id));
  if(!dialog.open||accountSelect.value!==account_id)return;
  const area=dialog.querySelector('[data-task-list]');area.innerHTML='<table><thead><tr><th>任务</th><th>当前状态</th><th>操作</th></tr></thead><tbody>'+items.map(t=>`<tr><td>${esc(t.name)}</td><td>${t.enabled?'已启用':'已暂停'}</td><td><button data-task="${esc(t.task)}">${t.enabled?'暂停':'恢复'}</button></td></tr>`).join('')+'</tbody></table>';
  area.querySelectorAll('[data-task]').forEach(b=>b.onclick=()=>{const task=items.find(t=>t.task===b.dataset.task);formModal((task.enabled?'暂停':'恢复')+' · '+task.name,{password:['再次验证当前所有者密码','password',true]}, {},async data=>{
   await api('system-tasks',{...data,account_id,task:task.task,version:task.version,enabled:!task.enabled});notify('后台任务权限已更新');
  },'验证并更新');});
 };
 accountSelect.onchange=()=>guard(render);await render();
}
const taskTop=topAction;
topAction=async function(action){if(action==='system_tasks')return systemTasksModal();return taskTop(action);};
