'use strict';
const leadSelection=new Map();let leadSelectionKey='';
const leadOperator=()=>['所有者','运营'].includes(me?.role);
function leadSelectionContext(){
 const key=JSON.stringify([me?.id,me?.role,view,scope,search]);
 if(key!==leadSelectionKey){leadSelection.clear();leadSelectionKey=key;}
}
function leadSelectionDisplay(){
 const count=$('#lead-selected-count');if(count)count.textContent=`已选择 ${leadSelection.size} / 100 条（可跨页）`;
 document.querySelectorAll('[data-lead-select]').forEach(box=>box.checked=leadSelection.has(box.dataset.leadSelect));
 const all=$('#lead-select-page'),visible=rows.filter(r=>r.kind==='lead');
 if(all){const selected=visible.filter(r=>leadSelection.has(r.id)).length;all.checked=visible.length>0&&selected===visible.length;all.indeterminate=selected>0&&selected<visible.length;}
 document.querySelectorAll('[data-action^="lead_bulk_"]').forEach(b=>b.disabled=!leadSelection.size);
}
const leadLoadView=loadView;
loadView=async function(){leadSelectionContext();return leadLoadView();};
const leadShell=shell;
shell=function(){leadSelectionContext();return leadShell();};
columns.lead=[...columns.lead,['owner','负责人'],['tags','业务标签']];
aliases.tags='业务标签';aliases.work_history='内部处理历史';
const leadCellText=cellText;
cellText=function(key,value){return key==='tags'?(Array.isArray(value)?value.join('、')||'—':'—'):leadCellText(key,value);};
const leadRenderCollection=renderCollection;
renderCollection=function(){
 leadSelectionContext();leadRenderCollection();
 if(view!=='lead'||!leadOperator())return;
 const bar=document.createElement('div');bar.className='toolbar lead-bulk-toolbar';
 bar.innerHTML=`<span id="lead-selected-count"></span><span class="grow"></span>${button('清空选择','lead_clear')}${button('批量分配','lead_bulk_assign')}${button('批量标签','lead_bulk_tags')}${button('批量复核','lead_bulk_review')}`;
 $('#content .toolbar')?.after(bar);
 const hint=document.createElement('p');hint.className='statusline';hint.textContent='每批最多100条。任一记录已改变或权限不足，整批不执行。分配、标签和复核均为内部处理；不授予联系许可或会话权限。';bar.after(hint);
 const table=$('#content .table-wrap table');
 if(table){
  const th=document.createElement('th');th.className='lead-check-cell';th.innerHTML='<input id="lead-select-page" type="checkbox" aria-label="选择本页线索">';table.tHead?.rows[0]?.prepend(th);
  table.querySelectorAll('tbody tr[data-record]').forEach(tr=>{
   const record=rows.find(r=>r.id===tr.dataset.record);if(!record)return;
   const td=document.createElement('td');td.className='lead-check-cell';const box=document.createElement('input');box.type='checkbox';box.dataset.leadSelect=record.id;box.setAttribute('aria-label','选择线索 '+(record.name||'身份未知'));
   td.onclick=event=>event.stopPropagation();box.onchange=()=>{
    if($('#content')?.hasAttribute('aria-busy')){leadSelectionDisplay();return;}
    leadSelectionContext();if(box.checked){if(leadSelection.size>=100){box.checked=false;notify('每批最多选择100条，请先处理或清空已有选择',true);return;}leadSelection.set(record.id,{id:record.id,version:record.version,account_id:record.account_id});}
    else leadSelection.delete(record.id);leadSelectionDisplay();
   };td.append(box);tr.prepend(td);
  });
  const all=$('#lead-select-page');if(all)all.onchange=()=>{
   if($('#content')?.hasAttribute('aria-busy')){leadSelectionDisplay();return;}
   leadSelectionContext();const visible=rows.filter(r=>r.kind==='lead');
   if(all.checked){if(leadSelection.size+visible.filter(r=>!leadSelection.has(r.id)).length>100){all.checked=false;notify('累计选择将超过100条；本页未加入，请逐条选择',true);}else for(const r of visible)if(!leadSelection.has(r.id))leadSelection.set(r.id,{id:r.id,version:r.version,account_id:r.account_id});}
   else for(const r of visible)leadSelection.delete(r.id);leadSelectionDisplay();
  };
 }
 const input=$('#search');if(input){const previous=input.oninput;input.oninput=event=>{previous?.(event);leadSelectionContext();leadSelectionDisplay();};}
 leadSelectionDisplay();
};
const leadTopAction=topAction;
topAction=async function(action){
 if(action==='lead_clear'){leadSelection.clear();leadSelectionDisplay();return;}
 if(action==='refresh'&&view==='lead'){
  leadSelection.clear();leadSelectionDisplay();const content=$('#content'),epoch=loadEpoch;content?.setAttribute('aria-busy','true');
  document.querySelectorAll('[data-lead-select],#lead-select-page').forEach(box=>box.disabled=true);
  try{return await leadTopAction(action);}finally{if(loadEpoch===epoch&&content===$('#content')){content?.removeAttribute('aria-busy');document.querySelectorAll('[data-lead-select],#lead-select-page').forEach(box=>box.disabled=false);}}
 }
 if(!action.startsWith('lead_bulk_'))return leadTopAction(action);
 leadSelectionContext();if(view!=='lead'||!leadOperator()||!leadSelection.size)throw Error('请先选择当前范围内的线索');
 const operation=action.slice('lead_bulk_'.length),selection=[...leadSelection.values()],command=crypto.randomUUID(),fields={};let choices=[];
 if(operation==='assign'){
  const params=new URLSearchParams();for(const account of new Set(selection.map(r=>r.account_id)))params.append('account_id',account);
  const members=await api('leads/assignees?'+params);leadSelectionContext();
  if(selection.some(r=>!leadSelection.has(r.id)))throw Error('选择范围已经改变，请重新选择');
  choices=[{id:'',label:'退回待分配'},...members.map(m=>({id:m.id,label:m.name+'（'+m.role+'）'}))];
  fields.owner_label=['处理成员（须有全部所选账号权限）','select',true,choices.map(c=>c.label)];
 }else if(operation==='tags'){
  fields.tag_mode=['操作','select',true,['增加标签','移除标签']];fields.tag_text=['业务标签（逗号或换行分隔，最多20个，每个1至24字）','textarea',true];
 }else if(operation==='review')fields.status=['复核结论','select',true,['已确认','已排除','待复核']];
 else throw Error('不支持的线索操作');
 fields.reason=['操作理由（8至300字）','textarea',true];fields.reauth_password=['再次验证当前成员的登录密码','password',true];
 const d=formModal(`批量${{assign:'分配',tags:'标签',review:'复核'}[operation]} · ${selection.length}条`,fields,{},async data=>{
  leadSelectionContext();if(selection.some(r=>!leadSelection.has(r.id)))throw Error('选择范围已经改变，请关闭后重新选择');
  const payload={command_id:command,items:selection.map(({id,version})=>({id,version})),operation,reason:data.reason,reauth_password:data.reauth_password};
  if(operation==='assign')payload.owner_id=choices.find(c=>c.label===data.owner_label)?.id??'';
  if(operation==='tags'){payload.tag_mode=data.tag_mode==='增加标签'?'add':'remove';payload.tags=data.tag_text.split(/[,，\n]/).map(t=>t.trim()).filter(Boolean);}
  if(operation==='review')payload.status=data.status;
  const result=await api('leads/bulk',payload);leadSelection.clear();page=0;pageCursors=[''];notify(`${result.replayed?'已核对原成功回执':'批量处理完成'}：${result.count}条，变更${result.changed}条。`);
 },'确认整批处理');
 const note=document.createElement('p');note.className='notice';note.textContent='整批共同提交，确认会保留当前选择时的版本。若提示记录已改变，请关闭后刷新并重新选择；网络中断可原样重试。';d.querySelector('#edit-form').prepend(note);
 d.querySelector('[name=reason]').minLength=8;d.querySelector('[name=reason]').maxLength=300;
};
const leadShowDetail=showDetail;
showDetail=function(record){
 const result=leadShowDetail(record);if(record?.kind!=='lead')return result;
 const dialog=$('#dialog');for(const term of [...dialog.querySelectorAll('dt')]){
  const value=term.nextElementSibling;
  if(['owner_id','owner_revision'].includes(term.textContent)){value?.remove();term.remove();}
  else if(term.textContent===aliases.tags&&value)value.textContent=Array.isArray(record.tags)?record.tags.join('、')||'暂无标签':'暂无标签';
  else if(term.textContent===aliases.work_history&&value){
   const labels={assign:'分配',tags:'标签',review:'复核'};
   value.innerHTML=(record.work_history||[]).slice(-100).reverse().map(h=>`<section class="lead-history"><strong>${esc(labels[h.operation]||'内部处理')} · ${esc(h.detail)}</strong><p class="subtle small">${esc(h.actor)} · ${esc(formatTime(h.at))}</p><p>${esc(h.reason)}</p></section>`).join('')||'暂无处理历史';
  }
 }return result;
};
