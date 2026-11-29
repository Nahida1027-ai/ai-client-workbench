'use strict';
titles.scoring='评分规则';
const scoringTerms={keywords:'服务匹配词',exclude_words:'排除词',need_terms:'需求表达',price_terms:'询价表达',booking_terms:'预约或下单表达',context_terms:'具体场景表达',reject_terms:'拒绝需求表达',peer_terms:'同行推广表达',social_terms:'普通组队或社交表达',support_terms:'售后或投诉表达'};
const scoringParts={D:'需求明确度',I:'商业意向',F:'服务匹配',T:'新鲜度',B:'入站行为',N:'噪声扣分'};
let scoringContext=null;
const scoringAllowed=()=>['所有者','运营'].includes(me?.role);
const scoringCopy=value=>JSON.parse(JSON.stringify(value));
const scoringBlank=()=>({name:'',service_area:'',description:'',...Object.fromEntries(Object.keys(scoringTerms).map(k=>[k,[]]))});
function scoringCurrent(ctx){return scoringContext===ctx&&view==='scoring'&&scope===ctx.accountId&&me?.id===ctx.userId&&ctx.frame?.isConnected;}
function scoringInvalidate(ctx){ctx.serial++;ctx.frame.querySelector('[data-scoring-preview-result]').innerHTML='';ctx.frame.querySelector('[data-scoring-preview-error]').textContent='';}
function scoringRead(ctx){
 if(me.role!=='所有者')return scoringCopy(ctx.config);
 const form=ctx.frame.querySelector('#scoring-config'),raw=readForm(form);
 return {name:raw.name||'',service_area:raw.service_area||'',description:raw.description||'',...Object.fromEntries(Object.keys(scoringTerms).map(k=>[k,(raw[k]||'').split(/[,，\n;；]/).map(v=>v.trim()).filter(Boolean)]))};
}
function scoringDescribe(config){
 return `<dl class="detail-grid"><dt>规则名称</dt><dd>${esc(config.name)}</dd><dt>服务地区</dt><dd>${esc(config.service_area||'未限制')}</dd><dt>业务说明</dt><dd>${esc(config.description||'未填写')}</dd>${Object.entries(scoringTerms).map(([key,label])=>`<dt>${esc(label)}</dt><dd>${esc((config[key]||[]).join('、')||'未填写')}</dd>`).join('')}</dl>`;
}
function scoringResult(result){
 return `<section class="panel" data-scoring-result><h3>${esc(result.intent_label||'规则评分')} · ${esc(result.score)} 分 · ${esc(result.grade)}</h3><p class="subtle">${esc(result.confidence||'待人工复核')}。质量分不会授予联系许可。</p><div class="table-wrap"><table><thead><tr>${Object.values(scoringParts).map(label=>`<th>${label}</th>`).join('')}</tr></thead><tbody><tr>${Object.keys(scoringParts).map(key=>`<td>${esc(result.components?.[key]??0)}</td>`).join('')}</tr></tbody></table></div><p>${esc(result.summary||'')}</p><blockquote>${esc(result.evidence||'暂无原文节选')}</blockquote>${result.signals?.length?`<details><summary>查看命中的原文依据</summary><ul>${result.signals.map(item=>`<li>${esc(scoringTerms[item.category]||scoringParts[item.category]||'规则线索')}：${esc(item.quote)}</li>`).join('')}</ul></details>`:''}${result.missing_fields?.length?'<p class="subtle small">部分判断条件缺少证据，请结合来源记录人工核实。</p>':''}</section>`;
}
const scoringPriorShell=shell;
shell=function(){scoringPriorShell();if(!scoringAllowed())return;const anchor=document.querySelector('[data-nav=rule]')||document.querySelector('[data-nav=knowledge]');if(!anchor)return;
 const nav=document.createElement('button');nav.dataset.nav='scoring';nav.textContent='评分规则';if(view==='scoring')nav.className='active';nav.onclick=()=>{view='scoring';page=0;search='';shell();loadView();};anchor.before(nav);
};
const scoringPriorLoad=loadView;
loadView=async function(){
 if(view!=='scoring'){scoringContext=null;return scoringPriorLoad();}
 const epoch=++loadEpoch,accountId=scope,userId=me.id;scoringContext=null;
 if(!scoringAllowed()){$('#content').innerHTML=heading()+`<div class="notice warn">评分规则由所有者管理，运营可查看和试算。</div>`;wire();return;}
 $('#content').innerHTML=heading('按经营账号保存、试算和发布评分规则；未发布的草稿不影响线索。')+`<section class="panel"><label class="field"><span>经营账号</span><select id="scoring-account"><option value="">请选择一个经营账号</option>${accounts.map(a=>`<option value="${esc(a.id)}" ${a.id===accountId?'selected':''}>${esc(a.name)} · ${esc(a.platform)}</option>`).join('')}</select></label>${accountId?'<p class="subtle">正在读取规则…</p>':'<p class="subtle">评分规则按账号隔离，请先选择账号。</p>'}</section>`;
 $('#scoring-account').onchange=event=>{scope=event.target.value;$('#scope').value=scope;loadView();};wire();
 if(!accountId)return;
 try{const state=await api('scoring-policy?account_id='+encodeURIComponent(accountId));if(epoch!==loadEpoch||view!=='scoring'||scope!==accountId||me.id!==userId)return;scoringRender(state);}
 catch(error){if(epoch===loadEpoch&&view==='scoring'){$('#content .panel').insertAdjacentHTML('beforeend',`<p class="error">${esc(error.message)}</p>`);}}
};
function scoringRender(state){
 if(view!=='scoring'||scope!==state.account_id)return;
 const config=scoringCopy(state.draft||state.active?.config||scoringBlank()),owner=me.role==='所有者';
 const frame=document.createElement('div');frame.id='scoring-panel';
 const ctx={accountId:state.account_id,userId:me.id,state,config,frame,serial:0,dirty:false,busy:false};scoringContext=ctx;
 frame.innerHTML=`<section class="panel"><h2>当前生效规则</h2><p id="scoring-active">${state.active?`版本 ${state.active.number} · ${esc(state.active.config.name)} · ${esc(formatTime(state.active.published_at))}`:'通用规则：使用系统设置中的业务画像'}</p><p class="subtle">${state.active?'后续评分采用此版本。已有人工确认、负责人和客户关联会保留。':'本账号尚未发布独立规则。选择预置草案不会自动启用。'}</p>${state.active?`<details><summary>查看生效规则内容</summary>${scoringDescribe(state.active.config)}</details>`:''}<div class="toolbar"><button type="button" data-scoring-history>查看版本历史</button></div></section>
 <section class="panel" id="scoring-regrade" aria-live="polite"></section>
 <section class="panel"><h2>${state.draft?'已保存草稿':state.active?'从生效版本编辑草稿':'准备评分规则草稿'}</h2><p class="subtle">词组按原文匹配，每类最多50项、每项最多60字。用逗号或换行分隔。预置规则仅用于起步，仍需用真实业务样本校准。</p>${owner?`<div class="toolbar"><label>预置草案 <select id="scoring-preset"><option value="">请选择</option>${state.presets.map(item=>`<option value="${esc(item.id)}">${esc(item.name)}</option>`).join('')}</select></label><button type="button" data-scoring-preset>载入草案</button></div>`:'<p class="notice">运营可查看规则并使用下面的正文试算；保存和发布由所有者完成。</p>'}
 <form id="scoring-config"><fieldset ${owner?'':'disabled'}><div class="form-grid">${fieldHtml('name',['规则名称','text',true],config.name)}${fieldHtml('service_area',['服务地区（可空）','text',false],config.service_area)}${fieldHtml('description',['业务说明','textarea',false],config.description)}${Object.entries(scoringTerms).map(([key,label])=>fieldHtml(key,[label,'textarea',false],(config[key]||[]).join('\n'))).join('')}</div></fieldset></form>
 <p id="scoring-draft-status" class="subtle small">${state.draft?'已保存，尚未发布。':'尚未保存新的草稿。'}</p>${owner?'<div class="toolbar"><button type="button" class="primary" data-scoring-save>保存草稿</button><button type="button" data-scoring-publish>发布已保存草稿</button></div>':''}</section>
 <section class="panel"><h2>试算当前表单</h2><p class="subtle">试算不会创建来源或客户，也不会保存评分历史。输入仅用于查看当前规则的结果。</p><form id="scoring-preview"><div class="form-grid">${fieldHtml('content_text',['示例原文','textarea',true])}${fieldHtml('source_type',['来源类型','select',true,['公开内容人工记录','自有内容咨询','主动咨询记录','官方导出']],'公开内容人工记录')}${fieldHtml('occurred_at',['原文发生时间（未知留空，填写时须带时区）','text',false])}</div><p data-scoring-preview-error class="error"></p><button type="submit">试算评分</button></form><div data-scoring-preview-result aria-live="polite"></div></section>`;
 const panel=$('#content .panel');panel.querySelector('p')?.remove();$('#scoring-panel')?.remove();$('#content').append(frame);
 const form=frame.querySelector('#scoring-config');form.onsubmit=e=>e.preventDefault();form.querySelector('[name=name]').maxLength=80;form.querySelector('[name=service_area]').maxLength=80;form.querySelector('[name=description]').maxLength=2000;
 form.addEventListener('input',()=>{ctx.dirty=true;scoringInvalidate(ctx);scoringButtons(ctx);});
 frame.querySelector('#scoring-preview [name=content_text]').maxLength=30000;
 frame.querySelector('#scoring-preview').addEventListener('input',()=>scoringInvalidate(ctx));
 frame.querySelector('#scoring-preview').addEventListener('change',()=>scoringInvalidate(ctx));
 frame.querySelector('[data-scoring-history]').onclick=()=>scoringHistory(ctx);
 if(owner){
  frame.querySelector('[data-scoring-preset]').onclick=()=>{
   const chosen=state.presets.find(item=>item.id===frame.querySelector('#scoring-preset').value);if(!chosen)return;
   if(ctx.dirty&&!confirm('载入草案会替换当前未保存的编辑内容，继续吗？'))return;
   for(const [key,value] of Object.entries(chosen.config)){const input=form.querySelector(`[name="${key}"]`);if(input)input.value=Array.isArray(value)?value.join('\n'):value;}
   ctx.dirty=true;scoringInvalidate(ctx);scoringButtons(ctx);
  };
  frame.querySelector('[data-scoring-save]').onclick=()=>{if(form.reportValidity())scoringChange(ctx,'save');};
  frame.querySelector('[data-scoring-publish]').onclick=()=>scoringChange(ctx,'publish');
 }
 frame.querySelector('#scoring-preview').onsubmit=async event=>{
  event.preventDefault();const current=++ctx.serial,preview=event.target,button=event.submitter;
  frame.querySelector('[data-scoring-preview-result]').innerHTML='';frame.querySelector('[data-scoring-preview-error]').textContent='';busy(button,true);
  try{const result=await api('scoring-policy/preview',{account_id:ctx.accountId,config:scoringRead(ctx),source:readForm(preview)});
   if(scoringCurrent(ctx)&&current===ctx.serial)frame.querySelector('[data-scoring-preview-result]').innerHTML=scoringResult(result);
  }catch(error){if(scoringCurrent(ctx)&&current===ctx.serial)frame.querySelector('[data-scoring-preview-error]').textContent=error.message;}
  finally{busy(button,false);}
 };
 scoringRenderRegrade(ctx);scoringButtons(ctx);wire();
}
function scoringRenderRegrade(ctx){
 const panel=ctx.frame.querySelector('#scoring-regrade');
 const {active,regrade}=ctx.state;
 panel.hidden=!active;
 if(!active)return;
 const labels={queued:'等待后台处理',paused:'账号的来源规则评分已暂停',complete:'重评完成',failed:'重评中断，可从上次进度重试',superseded:'已由更新的规则版本替代'};
 const start=me.role==='所有者'&&(!regrade||regrade.revision!==active.revision||regrade.status==='failed');
 panel.innerHTML=`<h2>批量重评</h2><p>${regrade?`版本 ${esc(regrade.number)} · ${esc(labels[regrade.status]||'状态未知')} · 已核对 ${esc(regrade.examined)} 条，重评 ${esc(regrade.updated)} 条`:'当前账号可按生效规则重评已有线索。'}</p><div class="toolbar">${regrade?'<button type="button" data-regrade-refresh>刷新重评进度</button>':''}${start?`<button type="button" data-scoring-regrade>${regrade?.status==='failed'&&regrade.revision===active.revision?'重试批量重评':'重评已有线索'}</button>`:''}</div>`;
 const refresh=panel.querySelector('[data-regrade-refresh]');
 if(refresh)refresh.onclick=()=>guard(async()=>{
  const version=ctx.state.version;
  const state=await api('scoring-policy?account_id='+encodeURIComponent(ctx.accountId));
  if(!scoringCurrent(ctx)||ctx.state.version!==version)return;
  if(state.version!==version)throw Error('评分规则已改变，请刷新页面核对最新版本');
  ctx.state.regrade=state.regrade;
  scoringRenderRegrade(ctx);scoringButtons(ctx);
 },refresh);
 const regradeButton=panel.querySelector('[data-scoring-regrade]');
 if(regradeButton)regradeButton.onclick=()=>scoringChange(ctx,'regrade');
}
function scoringButtons(ctx){
 if(!scoringCurrent(ctx))return;const owner=me.role==='所有者';
 if(owner){ctx.frame.querySelector('[data-scoring-publish]').disabled=ctx.busy||ctx.dirty||!ctx.state.draft;ctx.frame.querySelector('[data-scoring-save]').disabled=ctx.busy;ctx.frame.querySelector('[data-scoring-preset]').disabled=ctx.busy;ctx.frame.querySelector('#scoring-config fieldset').disabled=ctx.busy;}
 const regrade=ctx.frame.querySelector('[data-scoring-regrade]');
 if(regrade)regrade.disabled=ctx.busy||ctx.dirty;
 ctx.frame.querySelector('#scoring-draft-status').textContent=ctx.dirty?'有未保存的编辑。请先保存，再发布。':ctx.state.draft?'已保存，尚未发布。':'尚未保存新的草稿。';
}
function scoringChange(ctx,operation,revision=null){
 if(!scoringCurrent(ctx)||me.role!=='所有者'||ctx.busy)return;
 if(operation==='publish'&&(ctx.dirty||!ctx.state.draft)){notify('请先保存当前草稿再发布',true);return;}
 if(operation==='regrade'&&ctx.dirty){notify('请先保存当前编辑内容',true);return;}
 if(operation==='restore'&&ctx.dirty&&!confirm('恢复历史版本会替换当前未保存的编辑，并成为新草稿，继续吗？'))return;
 const config=scoringRead(ctx),serial=ctx.serial,version=ctx.state.version;
 const titlesByOperation={save:'保存评分规则草稿',publish:'发布评分规则',restore:'恢复为评分规则草稿',regrade:'重评已有线索'};
 const fields={};if(['publish','restore'].includes(operation))fields.reason=['核对及变更理由（8至300字）','textarea',true];fields.reauth_password=['再次验证所有者登录密码','password',true];
 const dialog=formModal(titlesByOperation[operation],fields,{},async data=>{
  if(!scoringCurrent(ctx)||ctx.serial!==serial||ctx.state.version!==version)throw Error('页面或草稿内容已改变，请关闭后重新确认');
  ctx.busy=true;scoringButtons(ctx);
  try{
   const payload={account_id:ctx.accountId,version,...data,...(operation==='save'?{config}:{}),...(revision?{revision:revision.revision}:{})};
   if(operation==='publish')payload.regrade_existing=data.regrade_existing==='on';
   const result=await api('scoring-policy'+(operation==='save'?'':'/'+operation),payload);
   if(!scoringCurrent(ctx))return;
   // The form cannot be edited during submission; a changed page does not receive the result.
   ctx.state=result;ctx.dirty=false;ctx.serial++;
   if(operation==='publish')notify(payload.regrade_existing?'评分规则已发布，已有线索已加入重评队列':'评分规则已发布，后续评分采用新版本');
   else if(operation==='regrade')notify('批量重评已受理，可刷新进度');
   else notify(operation==='restore'?'历史规则已恢复为新草稿，发布后才生效':'评分规则草稿已保存，尚未发布');
  }finally{ctx.busy=false;scoringButtons(ctx);}
 },operation==='publish'?'确认发布':operation==='restore'?'恢复为草稿':operation==='regrade'?'确认重评':'保存草稿');
 const note=document.createElement('p');note.className='notice';note.textContent=operation==='publish'?`将为 ${getAccountName(ctx.accountId)} 发布已保存草稿，影响后续评分。`:
  operation==='restore'?`将版本 ${revision.number} 复制成新草稿，需另行发布。`:operation==='regrade'?`将按当前生效规则重评 ${getAccountName(ctx.accountId)} 的已有线索。`:'保存到当前经营账号的草稿。';dialog.querySelector('#edit-form').prepend(note);
 if(operation==='publish')note.insertAdjacentHTML('afterend','<p><label><input type="checkbox" name="regrade_existing"> 同时重评此账号的已有线索</label></p>');
 const reason=dialog.querySelector('[name=reason]');if(reason){reason.minLength=8;reason.maxLength=300;}
}
async function scoringHistory(ctx){
 if(!scoringCurrent(ctx))return;
 const dialog=modal('评分规则版本历史',`<p>${esc(getAccountName(ctx.accountId))}</p><p class="subtle">历史版本保留发布依据。恢复会复制成草稿，需重新发布才生效。</p><div id="scoring-rule-history"></div><p class="error" data-score-history-error></p><button type="button" data-score-history-more>读取版本</button>`);
 const box=dialog.querySelector('#scoring-rule-history'),more=dialog.querySelector('[data-score-history-more]');let before=0;
 const valid=()=>dialog.open&&box.isConnected&&scoringCurrent(ctx);
 const next=async()=>{busy(more,true);try{const result=await api('scoring-policy/history?'+new URLSearchParams({account_id:ctx.accountId,before:String(before),limit:'10'}));if(!valid())return;
  if(!result.items.length&&!box.children.length)box.innerHTML='<p class="subtle">尚无已发布版本。</p>';
  for(const item of result.items){const entry=document.createElement('section');entry.className='panel';entry.dataset.scoringRevision=item.revision;entry.innerHTML=`<h3>版本 ${item.number} · ${esc(item.config.name)}</h3><p class="subtle small">${esc(formatTime(item.published_at))} · ${esc(item.published_by||'')}</p><p>${esc(item.reason)}</p><details><summary>查看规则内容</summary>${scoringDescribe(item.config)}</details>${me.role==='所有者'?'<button type="button" data-scoring-restore>恢复为新草稿</button>':''}`;box.append(entry);entry.querySelector('[data-scoring-restore]')?.addEventListener('click',()=>scoringChange(ctx,'restore',item));}
  before=result.next_before;more.hidden=before===null;more.textContent='加载更早版本';
 }catch(error){if(valid())dialog.querySelector('[data-score-history-error]').textContent=error.message;}finally{busy(more,false);if(!more.hidden)more.textContent='加载更早版本';}};
 more.onclick=next;await next();
}
const scoringPriorTop=topAction;
topAction=async function(action){
 if(view==='scoring'&&action==='refresh'){
  if(scoringContext?.dirty&&!confirm('重新载入会放弃未保存的编辑，继续吗？'))return;
  accounts=await api('records/account');await loadView();return;
 }return scoringPriorTop(action);
};
const scoringPriorActions=recordActions;
recordActions=function(record){const result=scoringPriorActions(record);if(record.kind==='lead'&&scoringAllowed())result.push(['查看评分历史','score_history']);return result;};
const scoringPriorDetail=detailAction;
detailAction=async function(action,record){
 if(action!=='score_history')return scoringPriorDetail(action,record);
 const dialog=modal('线索评分历史',`<p>${esc(record.name||'身份未知')} · ${esc(getAccountName(record.account_id))}</p><p class="subtle">每次评分保留当时的规则、原文依据及人工状态。升级前缺失的历史不会补造。联系许可独立核对。</p><div id="scoring-lead-history"></div><p class="error" data-score-history-error></p><button type="button" data-score-history-more>读取历史</button>`);
 const box=dialog.querySelector('#scoring-lead-history'),more=dialog.querySelector('[data-score-history-more]');const userId=me.id;let before=0;
 const valid=()=>dialog.open&&box.isConnected&&me.id===userId;
 const next=async()=>{busy(more,true);try{const result=await api('leads/score-history?'+new URLSearchParams({lead_id:record.id,before:String(before),limit:'10'}));if(!valid())return;
  if(!result.items.length&&!box.children.length)box.innerHTML='<p class="subtle">尚无本版本保存的完整评分记录。</p>';
  for(const item of result.items){const entry=document.createElement('section');entry.className='panel';entry.dataset.scoreEvaluation=item.id;entry.innerHTML=`<h3>${esc(formatTime(item.evaluated_at))}</h3><p>评分规则：${esc(item.policy_snapshot?.name||'通用规则')} · 版本 ${esc(item.rule_version)} · 来源版本 ${esc(item.source_version)}</p><p class="subtle small">分析方式：${esc(item.analysis_mode)}${item.refresh_reason?' · '+esc(item.refresh_reason):''}${item.model_version?' · 模型 '+esc(item.model_version):''}</p>${scoringResult(item)}<p>当时人工状态：${esc(item.review_status||'待复核')} · ${esc(item.review_label||'尚未填写复核理由')}</p>${item.policy_snapshot?`<details><summary>查看当时的规则配置</summary>${scoringDescribe(item.policy_snapshot)}</details>`:''}`;box.append(entry);}
  before=result.next_before;more.hidden=before===null;
 }catch(error){if(valid())dialog.querySelector('[data-score-history-error]').textContent=error.message;}finally{busy(more,false);if(!more.hidden)more.textContent='加载更早评分';}};
 more.onclick=next;await next();
};
