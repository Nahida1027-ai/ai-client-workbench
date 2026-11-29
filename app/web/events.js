'use strict';
titles.events='后台事件';
const eventStates={PENDING:'等待处理',PROCESSING:'处理中',DONE:'已完成',FAILED:'处理失败',PAUSED:'权限暂停',CANCELLED:'已取消'};
let eventStatus='FAILED',eventPage=0,eventCursors=[''],eventPageKey='';
const eventShell=shell;
shell=function(){eventShell();if(!['所有者','运营','客服','审计只读'].includes(me.role))return;
 const anchor=document.querySelector('[data-nav=audit]')||document.querySelector('[data-nav=help]');
 if(!anchor)return;const button=document.createElement('button');button.dataset.nav='events';button.textContent='后台事件';if(view==='events')button.className='active';
 button.onclick=()=>{view='events';shell();loadView();};anchor.before(button);
};
const eventLoad=loadView;
loadView=async function(){
 if(view!=='events')return eventLoad();
 const epoch=++loadEpoch,accountId=scope,status=eventStatus,key=JSON.stringify([me.id,accountId,status]);
 if(key!==eventPageKey){eventPageKey=key;eventPage=0;eventCursors=[''];}
 $('#content').innerHTML='<div class="loading">正在读取后台事件…</div>';
 try{
  const params=new URLSearchParams({account_id:accountId,status,cursor:eventCursors[eventPage]||'',limit:'30'});
  const result=await api('events?'+params);if(epoch!==loadEpoch||view!=='events'||scope!==accountId||eventStatus!==status)return;
  if(result.next_cursor)eventCursors[eventPage+1]=result.next_cursor;
  $('#content').innerHTML=heading('查看本账号的内部处理记录；重新排队前请核对原因及原记录。')+`<section class="panel"><div class="toolbar"><label>事件状态 <select id="event-status"><option value="">全部状态</option>${Object.entries(eventStates).map(([value,label])=>`<option value="${value}" ${value===status?'selected':''}>${label}</option>`).join('')}</select></label><span class="grow"></span><span class="subtle small">每页30条 · 第 ${eventPage+1} 页</span></div><div class="notice">只重放本机评分和客服处理。原记录、客服模式或权限改变时须人工重新处理；权限暂停请到后台任务权限恢复。发送结果未知的消息请到发送队列核对，不能从这里重发。</div><div class="table-wrap event-table"><table><thead><tr><th>创建时间 / 账号</th><th>处理事项</th><th>状态 / 次数</th><th>处理说明</th><th>操作</th></tr></thead><tbody>${result.items.map(event=>`<tr data-event-row="${esc(event.id)}"><td>${esc(formatTime(event.created_at))}<div class="subtle small">${esc(getAccountName(event.account_id))}</div></td><td>${esc(event.name)}</td><td>${esc(eventStates[event.status]||event.status)}<div class="subtle small">已处理 ${event.attempts} 次</div></td><td>${esc(event.message)}${event.status==='FAILED'&&!event.retry_allowed?`<div class="subtle small">${esc(event.retry_blocked_reason)}</div>`:''}</td><td><button data-event-history="${esc(event.id)}">处理历史</button>${event.retry_allowed?`<button data-event-retry="${esc(event.id)}">重新排队</button>`:''}</td></tr>`).join('')||'<tr><td colspan="5">没有符合当前账号和状态的事件。</td></tr>'}</tbody></table></div><div class="pagination"><button data-event-prev ${eventPage?'':'disabled'}>上一页</button><button data-event-next ${result.has_more?'':'disabled'}>下一页</button></div></section>`;
  $('#event-status').value=status;$('#event-status').onchange=e=>{eventStatus=e.target.value;loadView();};
  document.querySelector('[data-event-prev]').onclick=()=>{eventPage--;loadView();};document.querySelector('[data-event-next]').onclick=()=>{eventPage++;loadView();};
  document.querySelectorAll('[data-event-history]').forEach(button=>button.onclick=()=>guard(()=>eventHistory(button.dataset.eventHistory)));
  document.querySelectorAll('[data-event-retry]').forEach(button=>button.onclick=()=>{const event=result.items.find(item=>item.id===button.dataset.eventRetry);
   formModal('核对后重新排队',{reason:['已核对的问题与重新处理理由（8至300字）','textarea',true],password:['再次验证本人登录密码','password',true]}, {},async data=>{await api('events/retry',{id:event.id,version:event.version,...data});notify('已重新排队，后台将复核当前权限后处理');},'验证并重新排队');
  });wire();
 }catch(error){if(epoch===loadEpoch){$('#content').innerHTML=heading()+`<div class="notice warn">${esc(error.message)}</div>`;wire();}}
};
async function eventHistory(id){
 const result=await api('events/history?id='+encodeURIComponent(id)),event=result.event;
 modal('后台事件处理历史',`<p>${esc(event.name)} · ${esc(eventStates[event.status])} · ${esc(getAccountName(event.account_id))}</p><p class="subtle small">${esc(event.message)}。最多展示最近${result.history_limit}次处理和重试记录。</p><h3>处理记录</h3><div class="table-wrap"><table><thead><tr><th>次数</th><th>状态</th><th>开始 / 结束</th><th>原因编号</th></tr></thead><tbody>${result.runs.map(run=>`<tr><td>${run.attempt}</td><td>${esc(eventStates[run.status]|| (run.status==='INTERRUPTED'?'中断':run.status))}</td><td>${esc(formatTime(run.started_at))}<br>${esc(run.finished_at?formatTime(run.finished_at):'尚未结束')}</td><td>${esc(run.code||'无')}</td></tr>`).join('')||'<tr><td colspan="4">旧事件尚无处理历史</td></tr>'}</tbody></table></div><h3>重新排队记录</h3>${result.retries.map(request=>`<p>${esc(formatTime(request.created_at))} · 成员 ${esc(request.requested_by)}<br>${esc(request.reason)}</p>`).join('')||'<p class="subtle">尚无人工重新排队记录</p>'}<p class="subtle small">事件编号：${esc(event.id)}<br>关联记录：${esc(event.aggregate_id)}</p>`);
}
