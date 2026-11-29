'use strict';
Object.assign(titles,{cost:'成本登记',import_job:'后台导入任务',activity:'客服时间线'});
['import_job','activity'].forEach(k=>readOnly.add(k));
Object.assign(columns,{cost:[['category','类别'],['amount','实际金额'],['currency','币种'],['occurred_at','发生时间'],['evidence','依据']]});
Object.assign(aliases,{inbound_at:'咨询实际发生时间',confirmed_at:'首次确认时间',review_history:'人工复核历史',direction:'方向',origin:'来源',recorded_by:'记录人'});
const reportingShell=shell;
shell=function(){reportingShell();const anchor=document.querySelector('[data-nav=import_batch]')||document.querySelector('[data-nav=source]');for(const key of ['import_job','cost']){const b=document.createElement('button');b.dataset.nav=key;b.textContent=titles[key];if(view===key)b.className='active';b.onclick=()=>{view=key;page=0;search='';shell();loadView();};anchor.after(b);}document.querySelector('.side-foot').innerHTML='本机模式 · v0.4.0<br>官方接入待验证<br>外发默认暂停';};
const importStates={PREVIEW:'待确认预览',QUEUED:'等待导入',RUNNING:'正在导入',PAUSED:'权限变化已暂停',COMPLETED:'已完成',CANCELLED:'已取消'};
let reportDays=30,importTimer;
const reportingLoad=loadView;
loadView=async function(){
 clearTimeout(importTimer);
 if(!['metrics','import_job'].includes(view))return reportingLoad();
 const current=view,epoch=++loadEpoch;$('#content').innerHTML='<div class="loading">正在核对数据…</div>';
 try{
  if(current==='metrics'){
   const result=await api('analytics?days='+reportDays+(scope?'&account_id='+encodeURIComponent(scope):''));if(epoch!==loadEpoch||view!==current)return;renderAnalytics(result);return;
  }
  const data=await api('records/import_job');if(epoch!==loadEpoch||view!==current)return;
  rows=scope?data.filter(r=>r.account_id===scope):data;
  $('#content').innerHTML=heading('最近1000个授权范围内的批次。关闭网页仍会继续处理；退出本机程序会中断，重启后从检查点继续。')+`<div class="toolbar">${button('刷新','refresh')}${button('导入新文件','import',true)}</div><div class="notice">每批最多10000行、10MB。待确认或暂停文件7天后清理；完成或取消即删除暂存原文。删除业务证据会取消该账号未完成导入，避免旧文件再次写回。</div><div class="table-wrap"><table><thead><tr><th>创建时间 / 账号</th><th>状态</th><th>进度</th><th>新增 / 重复 / 错误</th><th>操作</th></tr></thead><tbody>${rows.slice(0,1000).map(r=>`<tr><td>${esc(formatTime(r.created_at))}<br><span class="subtle">${esc(getAccountName(r.account_id))}</span></td><td>${esc(importStates[r.status]||r.status)}<p class="small subtle">${esc(r.reason)}</p></td><td>${r.progress} / ${r.total}</td><td>${r.created} / ${r.duplicates} / ${r.errors_count}</td><td>${r.status==='PREVIEW'?`<button data-import="preview" data-id="${r.id}">查看并确认</button>`:''}${r.status==='PAUSED'?`<button data-import="resume" data-id="${r.id}">以当前权限继续</button>`:''}${!['COMPLETED','CANCELLED'].includes(r.status)?`<button data-import="cancel" data-id="${r.id}">取消导入</button>`:''}${r.errors_count?`<button data-import="errors" data-id="${r.id}">导出错误行号</button>`:''}</td></tr>`).join('')||'<tr><td colspan="5">暂无导入任务</td></tr>'}</tbody></table></div>`;
  wire();document.querySelectorAll('[data-import]').forEach(b=>b.onclick=()=>guard(async()=>{
   const action=b.dataset.import,id=b.dataset.id;
   if(action==='preview'){showImportPreview(await api('imports/job?id='+encodeURIComponent(id)+'&preview=1'));return;}
   if(action==='errors'){download('导入错误行号.csv',(await api('imports/errors?id='+encodeURIComponent(id))).csv,'text/csv');return;}
   if(action==='cancel'&&!confirm('取消剩余导入并删除暂存文件？已经成功录入的来源将保留。'))return;
   await api('imports/control',{id,action});await loadView();
  },b));if(rows.some(r=>['QUEUED','RUNNING'].includes(r.status)))importTimer=setTimeout(()=>{if(view==='import_job')loadView();},2000);
 }catch(error){if(epoch===loadEpoch)$('#content').innerHTML=heading()+`<div class="notice warn">${esc(error.message)}</div>`;}
};
function showImportPreview(result){
 const d=modal('导入校验结果',`<div class="notice">共 ${result.total} 行，${result.valid} 行通过校验，${result.errors_count} 行有误。重复行会复用已有来源，错误行会跳过。</div><div class="table-wrap"><table><thead><tr><th>行号</th><th>原文节选</th><th>校验结果</th></tr></thead><tbody>${(result.preview||[]).map(p=>`<tr><td>${p.line}</td><td>${esc(p.content)}</td><td>${esc(p.errors.join('；')||'可导入')}</td></tr>`).join('')}</tbody></table></div><p class="subtle small">只展示前20行；所有错误行号可在后台导入任务中导出。账号、映射和处理依据已锁定为本次预览。</p><p id="import-error" class="error"></p><button id="commit-import" class="primary" ${result.valid?'':'disabled'}>确认并开始后台导入</button>`);
 $('#commit-import').onclick=e=>guard(async()=>{await api('imports/commit',{id:result.id,version:result.version});d.close();view='import_job';shell();await loadView();notify('已进入后台导入队列');},e.target);
}
importModal=function(){
 const d=modal('选择合法CSV文件',`<form id="import-file-form">${fieldHtml('account_id',['经营账号','account',true],scope||accounts[0]?.id)}${fieldHtml('basis',['合法来源与处理依据','textarea',true])}<label class="field"><span>UTF-8 CSV（最多10000行、10MB）</span><input name="file" type="file" accept=".csv" required></label><p class="subtle small">下一步可把自定义列名映射到原文、作者和时间，不会访问文件中的链接。</p><p class="error" id="import-error"></p><button type="submit" class="primary">读取列名</button></form><div id="mapping-panel"></div>`);
 $('#import-file-form').onsubmit=async e=>{e.preventDefault();busy(e.submitter,true);try{
  const form=e.target,file=form.file.files[0];if(file.size>10*1024*1024)throw Error('文件超过10MB');
  const payload={account_id:form.account_id.value,basis:form.basis.value,text:await file.text()};
  const headers=await api('imports/columns',payload);const fields=schemas.source.fields;
  const aliasesMap={content_text:['原文','内容','评论内容'],author_name:['昵称','作者昵称'],author_id:['作者ID'],external_id:['编号','内容ID']};
  $('#mapping-panel').innerHTML=`<div class="notice">已读取 ${headers.rows} 行 · ${esc(getAccountName(payload.account_id))}</div><form id="mapping-form"><div class="form-grid">${Object.entries(fields).filter(([k])=>k!=='account_id').map(([key,field])=>{
   const selected=headers.columns.includes(key)?key:(aliasesMap[key]||[]).find(k=>headers.columns.includes(k))||'';
   return `<label class="field"><span>${esc(field[0])}${key==='content_text'?' *':''}</span><select data-map="${key}" ${key==='content_text'?'required':''}><option value="">不使用此列</option>${headers.columns.map(column=>`<option value="${esc(column)}" ${selected===column?'selected':''}>${esc(column)}</option>`).join('')}</select></label>`;
  }).join('')}</div>${fieldHtml('source_type',['未映射来源类型时使用','select',true,schemas.source.fields.source_type[3]],'官方导出')}<p class="subtle small">未映射处理依据时使用前一步填写的依据。原文发生时间必须带时区；未知请留空。</p><p class="error" id="mapping-error"></p><button class="primary" type="submit">按此映射校验全部行</button></form>`;
  const typeField=$('#mapping-form [name=source_type]');typeField.innerHTML=schemas.source.fields.source_type[3].map(v=>`<option ${v==='官方导出'?'selected':''}>${esc(v)}</option>`).join('');
  form.hidden=true;
  $('#mapping-form').onsubmit=async event=>{event.preventDefault();busy(event.submitter,true);try{const mapping=Object.fromEntries([...event.target.querySelectorAll('[data-map]')].map(el=>[el.dataset.map,el.value]));const result=await api('imports/preview',{...payload,mapping,source_type:typeField.value});d.close();showImportPreview(result);}catch(error){$('#mapping-error').textContent=error.message;}finally{busy(event.submitter,false);}};
 }catch(error){$('#import-error').textContent=error.message;}finally{busy(e.submitter,false);}};
};
function renderAnalytics(r){
 const percent=value=>value===null?'暂无样本':value+'%';const money=value=>Object.entries(value).map(([k,v])=>`${esc(k)} ${Number(v).toFixed(2)}`).join(' / ')||'未登记';
 const seconds=value=>value===null?'暂无样本':Math.round(value)+' 秒';
 $('#content').innerHTML=heading('只使用有证据的本机记录。统计区间按最近自然时长计算，趋势按北京时间分日。')+`<div class="toolbar"><label>统计窗口 <select id="report-days">${[7,30,90,365].map(d=>`<option value="${d}" ${d===reportDays?'selected':''}>最近${d}天</option>`).join('')}</select></label>${button('刷新','refresh')}</div><div class="cards"><div class="card"><div class="metric-label">新增线索</div><div class="metric-value">${r.new_leads}</div><p class="metric-note">${esc(r.source_coverage)}</p></div><div class="card"><div class="metric-label">本期首次确认且当前有效</div><div class="metric-value">${r.confirmed_in_period}</div><p class="metric-note">另有 ${r.missing_confirmation_time} 条历史确认缺少时间，未纳入队列</p></div><div class="card"><div class="metric-label">人工成交登记</div><div class="metric-value small">${money(r.revenue_by_currency)}</div><p class="metric-note">${esc(r.revenue_basis)}</p></div><div class="card"><div class="metric-label">AI答复解决评估</div><div class="metric-value">${percent(r.ai_resolution.rate)}</div><p class="metric-note">人工已评估 ${r.ai_resolution.evaluated} · 未知 ${r.ai_resolution.unknown}</p></div></div>
 <section class="panel"><h2>已成熟确认线索的转化</h2><p class="subtle small">分别选取在观察期结束前连续 ${r.days} 天首次确认、且当前仍有效的线索。每个线索最多计一次成交；刚确认的线索只显示为观察中。</p><table><thead><tr><th>观察期</th><th>确认日期区间</th><th>已成熟 / 期内成交</th><th>本期观察中</th><th>转化率</th></tr></thead><tbody>${r.cohorts.map(c=>`<tr><td>${c.window_days}天</td><td>${esc(formatTime(c.period_start))} — ${esc(formatTime(c.period_end))}</td><td>${c.mature} / ${c.converted}</td><td>${c.observing}</td><td>${percent(c.rate)}</td></tr>`).join('')}</tbody></table></section>
 <div class="grid2"><section class="panel"><h2>首条有效服务答复</h2><p>含人工记录：${seconds(r.first_response.manual.median_seconds)} · ${r.first_response.manual.samples} 个样本</p><p>纯官方接受回执：${seconds(r.first_response.official_accepted.median_seconds)} · ${r.first_response.official_accepted.samples} 个样本</p><p class="subtle small">${esc(r.response_basis)}。系统确认不计首答。缺少咨询时间 ${r.conversations_without_event_time} 个会话；本期未登记有效答复 ${r.missing_response} 个。</p></section><section class="panel"><h2>实际成本与有效线索成本</h2><p>已登记成本：${money(r.costs_by_currency)}</p><p>每条有效确认线索：${Object.keys(r.cost_per_confirmed).length?Object.entries(r.cost_per_confirmed).map(([c,n])=>esc(c)+' '+(n===null?'暂无有效线索':n.toFixed(2))).join(' / '):'暂无成本记录'}</p><p class="subtle small">${esc(r.cost_basis)}。${r.includes_labor?'已包含人工成本记录':'尚未登记人工成本'}。模型请求记录 ${r.model_requests} 条，未按假定价格换算费用。</p></section></div>
 <section class="panel"><h2>首次来源证据归因</h2><p class="subtle small">按“来源→线索→CRM→成交”实际关系归因。没有已验证的末次接触链时不生成末次归因。</p><table><thead><tr><th>来源类型</th><th>本期新增线索</th><th>本期确认</th><th>期内成交客户</th><th>登记金额</th></tr></thead><tbody>${r.attribution.map(a=>`<tr><td>${esc(a.source)}</td><td>${a.leads}</td><td>${a.confirmed}</td><td>${a.customers_with_deals}</td><td>${money(a.revenue_by_currency)}</td></tr>`).join('')||'<tr><td colspan="5">暂无可归因记录</td></tr>'}</tbody></table></section><section class="panel"><h2>平台回执</h2><p>平台接口接受率：${percent(r.platform_acceptance_rate)} · 送达：暂无平台证据 · 已读：暂无平台证据</p><p class="subtle small">未连接真实发送接口时没有调用样本，不能计算送达或已读率。</p></section>`;
 wire();$('#report-days').onchange=e=>{reportDays=Number(e.target.value);loadView();};
}
const reportingActions=recordActions;
recordActions=function(r){let actions=reportingActions(r);if(r.kind==='conversation')actions.push(['查看客服时间线','timeline'],['登记实际咨询或答复','add_activity']);if(r.kind==='activity')actions=actions.filter(a=>a[1]!=='delete');return actions;};
const reportingDetail=detailAction;
detailAction=async function(action,r){
 if(action==='timeline'){
  const timeline=(await api('records/activity')).filter(a=>a.conversation_id===r.id).sort((a,b)=>(a.occurred_at||a.created_at).localeCompare(b.occurred_at||b.created_at));
  modal('客服时间线 · '+r.name,`<p class="subtle small">人工登记不代表已通过平台接口发送。平台接口接受回执也不表示客户已读。</p>${timeline.map(a=>`<section class="panel"><h3>${esc(a.type)}</h3><p class="subtle small">${esc(a.origin)} · ${a.occurred_at?esc(formatTime(a.occurred_at)):'实际发生时间未知'}</p><p>${esc(a.content)}</p>${a.resolution?`<p>解决情况：${esc(a.resolution)}</p>`:''}</section>`).join('')||'<p>暂无时间线记录</p>'}`);return;
 }
 if(action==='add_activity'){
  const drafts=(await api('records/draft')).filter(a=>a.conversation_id===r.id);
  const fields={type:['记录类型','select',true,['入站咨询','人工服务答复','系统确认','解决情况评估']],content:['实际内容或核实依据','textarea',true],occurred_at:['实际发生时间（带时区ISO）','text',true],resolution:['仅解决评估时使用','select',false,['未知','已解决','未解决']]};
  const d=modal('登记实际服务记录',`<form id="activity-form">${Object.entries(fields).map(([k,v])=>fieldHtml(k,v,k==='occurred_at'?new Date().toISOString():'')).join('')}<label class="field"><span>人工服务答复使用的草稿（可空）</span><select name="draft_id"><option value="">未使用草稿 / 未确认</option>${drafts.map(a=>`<option value="${a.id}">${esc(a.mode)} · ${esc(a.text.slice(0,60))}</option>`).join('')}</select></label><p class="subtle small">请只登记已发生的服务。人工答复登记会接管会话，并取消尚未调用的自动回复。</p><p class="error" id="activity-error"></p><button type="submit" class="primary">保存服务记录</button></form>`);
  $('#activity-form').onsubmit=async e=>{e.preventDefault();busy(e.submitter,true);try{await api('conversations/activity',{conversation_id:r.id,...readForm(e.target)});d.close();notify('已登记服务记录');await loadView();}catch(error){$('#activity-error').textContent=error.message;}finally{busy(e.submitter,false);}};return;
 }
 return reportingDetail(action,r);
};
