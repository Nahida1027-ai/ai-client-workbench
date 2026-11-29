'use strict';
Object.assign(titles,{faq:'标准问答',auto_eval:'客服影子评测',autocare:'自动客服准入'});
readOnly.add('auto_eval');
Object.assign(columns,{faq:[['question','标准问题'],['answer','标准答案'],['category','范围'],['status','状态']],
 auto_eval:[['name','客户'],['decision','处理建议'],['review','人工复核'],['mode','运行模式'],['source_note','来源核验']]});
Object.assign(aliases,{suggested_answer:'建议回复',decision:'处理建议',review_reason:'复核意见',official_source:'真实官方来源',
 source_note:'来源说明',faq_id:'标准问答记录',faq_version:'标准问答版本',automatic:'自动客服草稿',auto_config_version:'准入配置版本'});
const operationShell=shell;
shell=function(){operationShell();const anchor=document.querySelector('[data-nav=knowledge]');for(const key of ['faq','auto_eval','autocare']){const b=document.createElement('button');b.dataset.nav=key;b.textContent=titles[key];if(view===key)b.className='active';b.onclick=()=>{view=key;page=0;search='';shell();loadView();};anchor.after(b);}document.querySelector('.side-foot').innerHTML='本机模式 · v0.3.0<br>官方接入待验证<br>外发默认暂停';};
const operationSettings=settingsView;
settingsView=async function(epoch=loadEpoch){await operationSettings(epoch);if(epoch!==loadEpoch||view!=='settings')return;const panel=document.createElement('section');panel.className='panel';panel.innerHTML=`<h2>语义检索与恢复</h2><p class="subtle small">语义向量和重排是独立的外部服务，仅在明确启用后调用。知识建立语义索引前会再次要求选择账号。恢复备份会退出所有登录、暂停外发并清除平台密钥。</p><div class="toolbar">${button('配置语义向量服务','embedding_config')}${button('配置重排服务','reranker_config')}${button('从本机备份恢复','restore_backup')}</div>`;$('#content').append(panel);};
const operationCollection=renderCollection;
renderCollection=function(){operationCollection();if(view==='knowledge'){const b=document.createElement('button');b.textContent='建立语义索引';b.dataset.action='semantic_index';$('.toolbar').append(b);}};
const operationTop=topAction;
topAction=async function(action){
 if(action==='embedding_config'||action==='reranker_config'){
  const kind=action.startsWith('embedding')?'embedding':'reranker';const settings=await api('settings');const cfg=settings[kind]||{};
  const fields={url:['完整HTTPS接口URL','url',false],name:['模型名称','text',false],key:['API密钥（留空保留）','password',false],daily_limit:['每日请求预算（UTC自然日）','number',true],enabled:['是否启用此服务','select',true,['关闭','启用']]};
  if(kind==='embedding')fields.min_similarity=['语义召回门槛（需按业务评测调整）','number',true];
  formModal(kind==='embedding'?'配置语义向量服务':'配置重排服务',fields,{...cfg,enabled:cfg.enabled?'启用':'关闭'},async data=>{
   const enabled=data.enabled==='启用';if(enabled&&!confirm('启用后，本账号相关的咨询或知识片段会发送到你配置的模型服务。已确认服务商的数据处理与授权范围？'))throw Error('已取消启用');
   await api('settings',{[kind]:{url:data.url,name:data.name,daily_limit:Number(data.daily_limit),enabled,min_similarity:Number(data.min_similarity||.65)},[kind+'_key']:data.key});notify('模型配置已保存，已有向量不会与其他模型配置混用');
  });return;
 }
 if(action==='semantic_index'){
  formModal('为已发布知识建立语义索引',{account_id:['适用账号','account',true]}, {account_id:scope||accounts[0]?.id},async data=>{if(!confirm('将此账号已发布且有效的知识片段发送给配置的向量服务建立索引？会消耗请求预算。'))throw Error('已取消');const result=await api('knowledge/semantic-index',data);notify(`本次建立 ${result.indexed} 个语义片段索引`);},'确认并建立索引');return;
 }
 if(action==='restore_backup'){
  const backups=await api('backups');if(!backups.length)throw Error('尚无本机备份，请先创建备份');
  formModal('恢复本机备份',{name:['选择备份文件','select',true,backups.map(b=>b.name)],password:['再次验证当前所有者密码','password',true],confirmation:['输入“恢复”确认替换业务数据','text',true]}, {},async data=>{
   if(data.confirmation!=='恢复')throw Error('请输入“恢复”以确认');
   const result=await api('backups/restore',data);notify(result.message);setTimeout(()=>location.reload(),100);
  },'恢复并重新登录');return;
 }
 return operationTop(action);
};
const operationRecordActions=recordActions;
recordActions=function(r){let actions=operationRecordActions(r);
 if(r.kind==='faq')actions.push(['审核并发布','publish'],['归档','archive'],['版本历史与回滚','knowledge_history']);
 if(r.kind==='conversation')actions.push(['试跑标准问答','autocare_evaluate'],['允许此会话自动回复','autocare_enable_conversation']);
 if(r.kind==='auto_eval')actions.push(['人工复核影子结果','autocare_review']);return actions;
};
const operationDetail=detailAction;
detailAction=async function(action,r){
 if(action==='autocare_evaluate'){const result=await api('autocare/evaluate',{conversation_id:r.id});showDetail(result);return;}
 if(action==='autocare_enable_conversation'){const result=await api('autocare/enable-conversation',{id:r.id});showDetail(result);notify('此官方会话已允许自动回复，后续仍须逐条检查许可与额度');return;}
 if(action==='autocare_review'){formModal('人工复核影子评测',{verdict:['复核结论','select',true,['通过','不通过','严重问题']],reason:['核实依据与问题说明','textarea',true]}, {},async data=>{await api('autocare/review',{id:r.id,...data});notify('复核已保存；人工来源样本不会计入官方自动准入');});return;}
 return operationDetail(action,r);
};
const operationLoad=loadView;
loadView=async function(){
 if(view!=='autocare')return operationLoad();
 const epoch=++loadEpoch;const accountId=scope||accounts[0]?.id;
 $('#content').innerHTML='<div class="loading">正在核对自动客服条件…</div>';
 try{
  if(!accountId){$('#content').innerHTML=heading('请先登记一个经营账号。');wire();return;}
  const status=await api('autocare/status?account_id='+encodeURIComponent(accountId));if(epoch!==loadEpoch)return;
  const check=status.readiness;
  $('#content').innerHTML=heading('仅对已发布的低风险标准问答精确匹配。未匹配、报价、投诉、退款或敏感信息均转人工。')+`<section class="panel"><h2>${esc(getAccountName(accountId))}</h2><div class="cards"><div class="card"><div class="metric-label">当前账号模式</div><div class="metric-value">${esc(status.config.mode)}</div></div><div class="card"><div class="metric-label">已发布问答</div><div class="metric-value">${check.faq_count}</div></div><div class="card"><div class="metric-label">官方通过会话</div><div class="metric-value">${check.official_passed_conversations}</div></div><div class="card"><div class="metric-label">人工试跑样本</div><div class="metric-value">${check.manual_samples}</div></div></div><div class="toolbar"><button data-mode="辅助">保持辅助模式</button><button data-mode="影子">开启影子运行</button><button data-mode="自动">申请启用自动客服</button></div><p class="subtle small">全局选择账号可切换本页。影子模式只记录建议，不发送；自动模式还需在真实官方会话中单独允许回复。</p></section><section class="panel"><h2>准入检查</h2>${check.allowed?'<div class="notice">账号已满足当前程序的准入条件，实际消息仍需逐条检查。</div>':`<ul class="checklist">${check.reasons.map(r=>`<li>${esc(r)}</li>`).join('')}</ul>`}<p class="subtle small">至少7天影子运行、100个独立官方会话通过、每个当前问答至少3例，并且最近7天没有严重问题。人工记录不计入这些门槛。</p></section>`;
  document.querySelectorAll('[data-mode]').forEach(b=>b.onclick=()=>guard(async()=>{await api('autocare/mode',{account_id:accountId,mode:b.dataset.mode});notify('客服模式已更新');await loadView();},b));wire();
 }catch(e){if(epoch===loadEpoch){$('#content').innerHTML=heading()+`<div class="notice warn">${esc(e.message)}</div>`;wire();}}
};
