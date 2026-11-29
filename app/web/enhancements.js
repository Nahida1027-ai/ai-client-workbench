'use strict';
Object.assign(titles,{identity_link:'客户身份关联',permission:'联系许可',delivery:'发送队列'});
['identity_link','permission','delivery'].forEach(k=>readOnly.add(k));
Object.assign(columns,{
 identity_link:[['name','关联记录'],['status','状态'],['reviewed_by','核实人'],['verified_at','核实时间']],
 permission:[['identity','平台用户'],['purpose','用途'],['status','核验状态'],['expires_at','有效期']],
 delivery:[['name','执行任务'],['status','状态'],['purpose','用途'],['requested_by','发起人']]
});
Object.assign(aliases,{left_customer_id:'客户记录一',right_customer_id:'客户记录二',secondary_account_id:'关联账号',
 verified_at:'核实时间',reviewed_by:'核实人',revocation_reason:'撤销原因',application_id:'应用标识域',
 purpose:'用途',verified:'官方许可已核验',approval_reason:'人工审核意见',approved_by:'审核人',reasons:'阻断或取消原因',
 permission_id:'许可记录',grant_version:'授权版本',content_hash:'内容指纹',part:'知识段落',quote:'引用原文'});
const baseShell=shell;
shell=function(){baseShell();const anchor=document.querySelector('[data-nav=rule]');if(!anchor)return;for(const key of ['identity_link','permission','delivery']){const b=document.createElement('button');b.dataset.nav=key;b.textContent=titles[key];if(view===key)b.className='active';b.onclick=()=>{view=key;page=0;search='';shell();loadView();};anchor.after(b);}document.querySelector('.side-foot').innerHTML='本机模式 · v0.2.0<br>官方收发接入待验证<br>外发默认暂停';};
const baseCollection=renderCollection;
renderCollection=function(){baseCollection();const toolbar=$('.toolbar');if(!toolbar)return;const extra=view==='knowledge'?[['导入知识文件','knowledge_file'],['试用混合检索','knowledge_search']]:view==='permission'?[['登记授权证据','permission_record']]:[];for(const [label,action]of extra){const b=document.createElement('button');b.textContent=label;b.dataset.action=action;toolbar.append(b);}};
const baseTopAction=topAction;
topAction=async function(action){
 if(action==='knowledge_file'){knowledgeFileModal();return;}
 if(action==='knowledge_search'){formModal('知识检索',{account_id:['适用经营账号','account',true],question:['咨询内容','textarea',true]}, {account_id:scope||accounts[0]?.id},async data=>{const results=await api('knowledge/search',data);setTimeout(()=>modal('检索结果',results.length?results.map(r=>`<section class="panel"><h3>${esc(r.title)} · 第${r.part}段</h3><p class="subtle small">${esc(r.retrieval)} · 排名分 ${r.rank}</p><p>${esc(r.content)}</p></section>`).join(''):'<p class="subtle">当前账号及业务线下没有相关的已发布有效知识。</p>'),0);},'检索');return;}
 if(action==='permission_record'){formModal('登记联系授权证据',{account_id:['经营账号','account',true],identity:['接收方平台用户ID','text',true],purpose:['用途','select',true,['service_reply','opt_in_service']],evidence:['客户意愿与授权依据','textarea',true],expires_at:['声明的到期时间（带时区）','text',true]}, {account_id:scope||accounts[0]?.id,expires_at:new Date(Date.now()+864e5).toISOString()},async data=>{await api('permissions',data);notify('已登记待核验证据；手工记录不会直接放开发送权限');});return;}
 return baseTopAction(action);
};
const baseRecordActions=recordActions;
recordActions=function(r){let a=baseRecordActions(r);if(r.kind==='delivery')a=a.filter(([,action])=>action!=='delete');
 if(['knowledge','fact'].includes(r.kind))a.push(['版本历史与回滚','knowledge_history']);
 if(r.kind==='customer')a.push(['核实并关联平台身份','link_identity'],['查看已核实身份','related_identities']);
 if(r.kind==='identity_link')a.push(['撤销身份关联','unlink_identity']);
 if(r.kind==='draft'){a=a.map(([label,key])=>[key==='send'?'请求平台发送':label,key]);a.push(['检查联系条件','check_delivery'],['编辑并人工审核','approve_draft']);}
 if(r.kind==='permission')a.push(['撤回此许可','revoke_permission']);
 if(r.kind==='delivery'&&r.status==='UNKNOWN')a.push(['核对未知发送结果','reconcile_delivery']);
 return a;
};
const baseDetailAction=detailAction;
detailAction=async function(action,r){
 if(action==='check_delivery'){const result=await api('delivery/check',{draft_id:r.id});modal('当前发送条件',result.reasons.length?`<ul class="checklist">${result.reasons.map(v=>`<li>${esc(v)}</li>`).join('')}</ul>`:'<p class="subtle">检查已通过。此操作不会创建发送任务；正式提交后仍需出队复核。</p>');return;}
 if(action==='knowledge_history'){const versions=await api('knowledge/history?id='+encodeURIComponent(r.id));const d=modal('知识版本历史',`<p class="subtle small">恢复旧内容会创建新的草稿版本，必须重新审核发布。</p>${versions.map(v=>`<section class="panel"><h3>版本 ${v.version} · ${esc(v.status)}</h3><p class="subtle small">${esc(formatTime(v.updated_at))}</p><pre class="json">${esc((v.content||v.value||v.answer||'').slice(0,3000))}</pre>${me.role==='所有者'?`<button data-restore="${v.version}">恢复此版本为草稿</button>`:''}</section>`).join('')}`);d.querySelectorAll('[data-restore]').forEach(b=>b.onclick=()=>guard(async()=>{if(!confirm('将历史内容恢复为新的待审核草稿？'))return;await api('knowledge/restore',{id:r.id,version:Number(b.dataset.restore)});d.close();notify('已恢复为草稿，需重新审核发布');await loadView();},b));return;}
 if(action==='link_identity'){customerCache=(await api('records/customer')).filter(c=>c.id!==r.id);formModal('核实并关联平台身份',{other_id:['另一个客户记录','customer',true],evidence:['身份核实依据（至少8字）','textarea',true]}, {},async data=>{await api('customers/link',{left_id:r.id,right_id:data.other_id,evidence:data.evidence});notify('身份已关联；各平台联系许可仍分别管理');});document.querySelector('[name=other_id]').dataset.exclude=r.id;return;}
 if(action==='related_identities'){const related=await api('customers/related?id='+encodeURIComponent(r.id));modal('已核实的客户身份',related.map(c=>`<section class="panel"><h3>${esc(c.name)} · ${esc(getAccountName(c.account_id))}</h3><p>${esc(c.identity||'平台标识未知')}</p><p class="subtle">${esc(c.need)}</p></section>`).join(''));return;}
 if(action==='unlink_identity'){formModal('撤销身份关联',{reason:['撤销原因','textarea',true]}, {},async data=>{await api('customers/unlink',{id:r.id,reason:data.reason});notify('已撤销身份关联，原始客户记录保留');});return;}
 if(action==='approve_draft'){formModal('编辑并人工审核客服草稿',{text:['对客回复正文','textarea',true],reason:['事实、对象与许可审核意见','textarea',true]}, {text:r.text},async data=>{await api('action',{name:'approve_draft',id:r.id,data});notify('已记录人工审核；发送前仍会检查平台能力、许可和额度');});return;}
 if(action==='revoke_permission'){formModal('撤回联系许可',{reason:['撤回原因','textarea',true]}, {},async data=>{await api('permissions/revoke',{id:r.id,reason:data.reason});notify('已撤回许可并取消相关未调用任务');});return;}
 if(action==='reconcile_delivery'){formModal('核对未知发送结果',{outcome:['实际核对结果','select',true,['ACCEPTED','CONFIRMED_NOT_SENT']],evidence:['官方界面或回执核对证据','textarea',true],password:['再次验证所有者密码','password',true]}, {},async data=>{await api('delivery/reconcile',{...data,id:r.id});notify('核对结果已记录，不会自动重发');});return;}
 return baseDetailAction(action,r);
};
const displayLabels={BLOCKED:'已阻断',QUEUED:'待发送',RESERVED:'已预占额度',CALLING:'调用中',ACCEPTED:'平台已接受',REJECTED:'平台未接受',UNKNOWN:'结果未知',CANCELLED:'已取消',CONFIRMED_NOT_SENT:'已核对未发送',service_reply:'服务咨询回复',opt_in_service:'主动授权服务'};
function cellText(key,value){return ['status','purpose'].includes(key)?displayLabels[value]||String(value??'—'):String(value??'—');}
const baseBadge=badge;
badge=function(value){return baseBadge(displayLabels[value]||value);};
const baseShowDetail=showDetail;
showDetail=async function(record){
 try{
  if(!record)return;
  baseShowDetail(record);
  const dl=$('#dialog .detail-grid');if(!dl)return;
  const technical=new Set(['记录ID','account_id','数据版本','授权版本','接管版本','许可记录','内容指纹','conversation_id','draft_version','permission_version','rule_version','文件哈希','kind']);
  const advanced=document.createElement('details');advanced.className='advanced-record';
  const summary=document.createElement('summary');summary.textContent='高级记录信息';advanced.append(summary);
  const extra=document.createElement('dl');extra.className='detail-grid';advanced.append(extra);
  const pairs=[...dl.children];
  for(let i=0;i<pairs.length;i+=2){const term=pairs[i],value=pairs[i+1];if(!value)continue;
   if(technical.has(term.textContent)||term.textContent.endsWith('_id')){extra.append(term,value);continue;}
   if(term.textContent==='关联账号')value.textContent=getAccountName(record.secondary_account_id);
   if(term.textContent==='用途'||term.textContent==='状态')value.textContent=displayLabels[value.textContent]||value.textContent;
   if(term.textContent==='知识引用'&&Array.isArray(record.knowledge_refs))value.textContent=record.knowledge_refs.map(r=>`${r.title} · 第${r.part||1}段\n${r.quote||''}`).join('\n\n');
  }
  if(extra.children.length)dl.after(advanced);
  if(record.kind==='identity_link'){
   const visible=(await Promise.all([record.left_customer_id,record.right_customer_id].map(id=>api('record?id='+encodeURIComponent(id)).catch(()=>null)))).filter(Boolean);
   if(!dl.isConnected)return;
   const names={客户记录一:record.left_customer_id,客户记录二:record.right_customer_id};
   const fields=[...dl.children];for(let i=0;i<fields.length;i+=2){const id=names[fields[i].textContent];if(id){const c=visible.find(v=>v.id===id);fields[i+1].textContent=c?`${c.name} · ${getAccountName(c.account_id)} · ${c.identity||'标识未知'}`:'客户记录已删除或不在当前权限范围';}}
  }
 }catch(e){notify(e.message,true);}
};
function knowledgeFileModal(){const defaults={account_id:scope||accounts[0]?.id,business_line:accounts.find(a=>a.id===(scope||accounts[0]?.id))?.business_line||'',valid_until:new Date(Date.now()+30*864e5).toISOString()};
 const fields={account_id:['经营账号','account',true],title:['知识标题','text',true],business_line:['适用业务线','text',true],valid_until:['有效至（带时区）','text',true],source:['文件来源与使用依据','textarea',true]};
 const d=modal('导入知识文件',`<form id="knowledge-upload"><div class="form-grid">${Object.entries(fields).map(([k,v])=>fieldHtml(k,v,defaults[k]||'')).join('')}</div><label class="field"><span>文字文件（TXT / MD / DOCX / PDF，最大5MB）</span><input type="file" name="file" required accept=".txt,.md,.docx,.pdf"></label><p class="subtle small">仅提取正文，不执行宏或读取外部链接。PDF限50页，扫描件需先做OCR。单次文件处理限时30秒，超限可转换为纯文本后重试。文件不作为公开附件保存。</p><p class="error" id="upload-error"></p><button class="primary" type="submit">提取并预览</button></form><div id="knowledge-preview"></div>`);
 const form=d.querySelector('#knowledge-upload'),preview=d.querySelector('#knowledge-preview'),error=d.querySelector('#upload-error');let revision=0;
 const invalidate=()=>{revision++;preview.replaceChildren();error.textContent='';};
 form.addEventListener('input',invalidate);form.addEventListener('change',invalidate);
 form.onsubmit=async e=>{
  e.preventDefault();invalidate();const current=revision,submit=e.submitter||form.querySelector('button[type=submit]');
  const active=()=>d.open&&form.isConnected&&revision===current;
  busy(submit,true);
  try{
   const file=form.file.files[0],data=readForm(form);if(!file)throw Error('请选择知识文件');if(file.size>5*1024*1024)throw Error('文件超过5MB');
   const buffer=new Uint8Array(await file.arrayBuffer());if(!active())return;
   let binary='';for(let i=0;i<buffer.length;i+=16384)binary+=String.fromCharCode(...buffer.subarray(i,i+16384));
   const result=await api('knowledge/preview',{account_id:data.account_id,filename:file.name,base64:btoa(binary)});if(!active())return;
   preview.innerHTML=`<div class="notice">已提取 ${result.characters} 字符，预计 ${result.chunks} 个段落。请核对正文后保存草稿。</div><label class="field"><span>正文预览与修正</span><textarea id="knowledge-import-content">${esc(result.text)}</textarea></label><button id="knowledge-commit" class="primary">保存为待审核知识</button>`;
   preview.querySelector('#knowledge-commit').onclick=ev=>guard(async()=>{
    if(!active())throw Error('文件或填写内容已改变，请重新提取');
    await api('records/knowledge',{record:{account_id:data.account_id,title:data.title,business_line:data.business_line,valid_until:data.valid_until,source:data.source+'；文件 '+result.filename+'；SHA256 '+result.sha256,keywords:'',content:preview.querySelector('#knowledge-import-content').value}});
    if(d.open)d.close();notify('知识已存为草稿，审核发布后才会参与检索');await loadView();
   },ev.target);
  }catch(err){if(active())error.textContent=err.message;}finally{busy(submit,false);}
 };
}
