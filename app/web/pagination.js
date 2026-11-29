'use strict';
let pageResult=null,pageKey='',pageCursors=[''],searchTimer=null,searchCaret=null,lastListedView='';
const isPaged=()=>Boolean(schemas[view]);
const originalFilteredRows=filteredRows;
filteredRows=function(){return isPaged()?rows:originalFilteredRows();};
const pagedLoad=loadView;
loadView=async function(){
 clearTimeout(searchTimer);clearTimeout(importTimer);
 if(!isPaged()){pageResult=null;return pagedLoad();}
 const current=view,query=search,accountId=scope,key=JSON.stringify([me.id,current,query,accountId]);
 if(key!==pageKey){pageKey=key;page=0;pageCursors=[''];}
 if(page===0)pageCursors=[''];
 const epoch=++loadEpoch;
 if(lastListedView!==view)$('#content').innerHTML='<div class="loading">正在读取数据…</div>';
 else $('#content').setAttribute('aria-busy','true');
 try{
  const params=new URLSearchParams({limit:'30',account_id:accountId,q:query,cursor:pageCursors[page]||''});
  const result=await api('records-page/'+current+'?'+params);
  if(epoch!==loadEpoch||current!==view||query!==search||accountId!==scope)return;
  rows=result.items;pageResult=result;lastListedView=view;if(result.next_cursor)pageCursors[page+1]=result.next_cursor;
  renderCollection();wire();$('#content').removeAttribute('aria-busy');
  if(searchCaret!==null){const input=$('#search');input?.focus();input?.setSelectionRange(searchCaret,searchCaret);searchCaret=null;}
  if(current==='import_job'&&rows.some(r=>['QUEUED','RUNNING'].includes(r.status)))importTimer=setTimeout(()=>{if(view===current)loadView();},2000);
 }catch(error){if(epoch===loadEpoch){$('#content').innerHTML=heading()+`<div class="notice warn">${esc(error.message)}</div>`;$('#content').removeAttribute('aria-busy');}}
};
const pagedCollection=renderCollection;
renderCollection=function(){
 if(!isPaged()||!pageResult)return pagedCollection();
 const currentPage=page;page=0;
 try{if(view==='import_job')renderImportPage();else pagedCollection();}finally{page=currentPage;}
 const result=pageResult;
 if(view==='customer'&&kanban){const notice=document.createElement('p');notice.className='statusline';notice.textContent='阶段看板显示当前页客户。可搜索或翻页查看其他客户。';$('.toolbar').after(notice);}
 if(!result.search_ready){const notice=document.createElement('div');notice.className='notice';notice.textContent=result.relation_pending?'正在准备会话关联索引，结果暂不可用。请稍后刷新；请所有者确认本地索引回填任务已启用。':`正在准备本机检索及权限索引，尚余 ${result.index_pending} 条。后台会继续处理，请稍后刷新；普通列表仍可使用。`;$('.table-wrap')?.replaceWith(notice);}
 else if(!rows.length&&result.has_more){const empty=$('.empty');if(empty)empty.innerHTML='<h3>仍有待核对的搜索候选</h3><p>本次尚未找到符合全部关键词的记录，点击下一页继续检索。</p>';}
 const footer=$('#content .pagination');if(footer)footer.innerHTML=`<span>${!result.search_ready?'正在准备索引，结果暂不可用':result.total===null?'本页匹配 '+rows.length+' 条 · 搜索覆盖全部数据':'共 '+result.total+' 条 · 每页30条'} · 第 ${page+1} 页</span><button data-action="prev" ${page?'':'disabled'}>上一页</button><button data-action="next" ${result.has_more?'':'disabled'}>下一页</button>`;
 const input=$('#search');if(input)input.oninput=e=>{search=e.target.value;searchCaret=e.target.selectionStart;page=0;++loadEpoch;const current=view;clearTimeout(searchTimer);searchTimer=setTimeout(()=>{if(view===current)loadView();},300);};
 const bulk=document.querySelector('[data-action=bulk_analyze]');if(bulk)bulk.textContent='分析当前页';
};
function renderImportPage(){
 $('#content').innerHTML=heading('全部授权批次按服务端分页。关闭网页不影响处理；退出EXE后，重启从检查点继续。')+`<div class="toolbar"><input id="search" placeholder="搜索全部批次…" value="${esc(search)}"><span class="grow"></span>${button('刷新','refresh')}${button('导入新文件','import',true)}${me.role==='所有者'?button('导出 CSV','export'):''}</div><div class="notice">每批最多10000行、10MB。完成或取消即删除暂存原文；预览和暂停文件7天后清理。删除业务证据会取消该账号未完成批次。</div><div class="table-wrap"><table><thead><tr><th>创建时间 / 账号</th><th>状态</th><th>进度</th><th>新增 / 重复 / 错误</th><th>操作</th></tr></thead><tbody>${rows.map(r=>`<tr><td>${esc(formatTime(r.created_at))}<br><span class="subtle">${esc(getAccountName(r.account_id))}</span></td><td>${esc(importStates[r.status]||r.status)}<p class="subtle small">${esc(r.reason)}</p></td><td>${r.progress} / ${r.total}</td><td>${r.created} / ${r.duplicates} / ${r.errors_count}</td><td>${r.status==='PREVIEW'?`<button data-import="preview" data-id="${r.id}">查看并确认</button>`:''}${r.status==='PAUSED'?`<button data-import="resume" data-id="${r.id}">以当前权限继续</button>`:''}${!['COMPLETED','CANCELLED'].includes(r.status)?`<button data-import="cancel" data-id="${r.id}">取消导入</button>`:''}${r.errors_count?`<button data-import="errors" data-id="${r.id}">导出错误行号</button>`:''}</td></tr>`).join('')||'<tr><td colspan="5">暂无匹配批次</td></tr>'}</tbody></table></div><div class="pagination"></div>`;
 document.querySelectorAll('[data-import]').forEach(b=>b.onclick=()=>guard(async()=>{
  const action=b.dataset.import,id=b.dataset.id;
  if(action==='preview'){showImportPreview(await api('imports/job?id='+encodeURIComponent(id)+'&preview=1'));return;}
  if(action==='errors'){download('导入错误行号.csv',(await api('imports/errors?id='+encodeURIComponent(id))).csv,'text/csv');return;}
  if(action==='cancel'&&!confirm('取消剩余导入并删除暂存文件？已经录入的来源保留。'))return;
  await api('imports/control',{id,action});await loadView();
 },b));
}
const pagedTop=topAction;
topAction=async function(action){
 if(isPaged()&&['prev','next'].includes(action)){
  if(action==='prev'&&page>0)page--;
  else if(action==='next'&&pageResult?.has_more)page++;
  else return;
  await loadView();return;
 }
 if(action==='refresh'&&isPaged()){page=0;pageCursors=[''];accounts=await api('records/account');await loadView();return;}
 if(action==='export'){
  const kind=view,account_id=scope,q=search;
  formModal('导出当前账号与搜索范围',{password:['再次验证登录密码','password',true]}, {},async data=>{
   let handle,writable;
   try{
    if(window.showSaveFilePicker)handle=await window.showSaveFilePicker({suggestedName:kind+'.csv',types:[{description:'CSV文件',accept:{'text/csv':['.csv']}}]});
    const response=await fetch('/api/export/stream',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF':csrf},body:JSON.stringify({kind,account_id,q,password:data.password})});
    if(!response.ok)throw Error((await response.json()).error||'导出失败');
    if(handle){writable=await handle.createWritable();const reader=response.body.getReader();while(true){const item=await reader.read();if(item.done)break;await writable.write(item.value);}await writable.close();writable=null;}
    else{const blob=await response.blob();const link=document.createElement('a');link.href=URL.createObjectURL(blob);link.download=kind+'.csv';link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);}
    notify('已导出 '+response.headers.get('X-Export-Rows')+' 条，请按留存政策保管');
   }catch(error){if(writable)await writable.abort().catch(()=>{});if(error.name==='AbortError')throw Error('已取消保存');throw error;}
  },'验证并导出全部匹配记录');return;
 }
 return pagedTop(action);
};
const pagedField=fieldHtml;
fieldHtml=function(key,def,value=''){
 if(def[1]!=='customer')return pagedField(key,def,value);
 const selected=customerCache.find(c=>c.id===value);
 return `<label class="field"><span>${esc(def[0])}${def[2]?' *':''}</span><input type="search" data-customer-query="${esc(key)}" placeholder="搜索全部可选客户" aria-label="搜索关联客户"><select name="${esc(key)}" data-customer-picker ${def[2]?'required':''}><option value="">请选择客户</option>${selected?`<option value="${esc(selected.id)}" selected>${esc(selected.name)}</option>`:''}</select><button type="button" data-customer-more hidden>加载更多客户</button><small class="hint" data-customer-hint>可按姓名、需求或平台身份搜索，也可加载更多客户。</small></label>`;
};
const pagedModal=modal;
modal=function(...args){const dialog=pagedModal(...args);wireCustomerPickers(dialog);return dialog;};
function wireCustomerPickers(dialog){
 for(const select of dialog.querySelectorAll('[data-customer-picker]')){
  const form=select.closest('form'),input=form?.querySelector(`[data-customer-query="${select.name}"]`),hint=select.parentElement.querySelector('[data-customer-hint]');if(!input)continue;
  let timer,epoch=0,nextCursor='';const visible=new Map(),more=select.parentElement.querySelector('[data-customer-more]');
  const load=async(append=false)=>{const serial=++epoch,selected=select.value,oldLabel=select.selectedOptions[0]?.textContent||'';
   try{const accountId=select.name==='other_id'?'':form.querySelector('[name=account_id]')?.value||scope||'';const result=await api('records-page/customer?'+new URLSearchParams({limit:'30',account_id:accountId,q:input.value,cursor:append?nextCursor:''}));if(serial!==epoch||!select.isConnected)return;
    if(!append)visible.clear();result.items.filter(c=>c.id!==select.dataset.exclude).forEach(c=>visible.set(c.id,c));const options=[...visible.values()];nextCursor=result.next_cursor||'';more.hidden=!result.has_more;
    select.innerHTML='<option value="">请选择客户</option>'+options.map(c=>`<option value="${c.id}" ${c.id===selected?'selected':''}>${esc(c.name)} · ${esc(getAccountName(c.account_id))} · ${esc(c.identity||'标识未知')} · ${esc(String(c.need||'').slice(0,35))}</option>`).join('');
    if(selected&&!options.some(c=>c.id===selected)){select.add(new Option(oldLabel,selected,true,true));}
    hint.textContent=!result.search_ready?'客户检索索引准备中，请稍后重试':result.has_more?'还有更多客户，可加载下一批或增加关键词':'已显示当前匹配客户';
   }catch(error){if(serial===epoch&&hint.isConnected)hint.textContent=error.message;}
  };
  input.oninput=()=>{++epoch;clearTimeout(timer);timer=setTimeout(()=>load(),300);};more.onclick=()=>guard(()=>load(true),more);form.querySelector('[name=account_id]')?.addEventListener('change',()=>{select.innerHTML='<option value="">请选择客户</option>';load();});load();
 }
}
editRecord=async function(record){
 const kind=record?.kind||view,values={...record};customerCache=[];
 if(record?.customer_id){try{customerCache=[await api('record?id='+encodeURIComponent(record.customer_id))];}catch{}}
 if(!record){values.account_id=scope||accounts[0]?.id||'';values.owner=me.name;values.business_line=accounts.find(a=>a.id===values.account_id)?.business_line||'默认业务';values.currency='CNY';values.valid_until=new Date(Date.now()+30*864e5).toISOString();values.due_at=new Date(Date.now()+864e5).toISOString();values.occurred_at=new Date().toISOString();}
 formModal((record?'编辑':'新增')+' · '+titles[kind],schemas[kind].fields,values,async data=>{await api('records/'+kind,{record:data,id:record?.id,version:record?.version});accounts=await api('records/account');notify('已保存');});
};
const pagedShell=shell;
shell=function(){pagedShell();document.querySelector('.side-foot').innerHTML='本机模式 · v0.5.0<br>官方接入待验证<br>外发默认暂停';};
