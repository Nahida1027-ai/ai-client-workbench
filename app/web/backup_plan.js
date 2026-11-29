'use strict';
let backupHealthTimer=null;
const backupDate=value=>value?new Date(value).toLocaleString('zh-CN'):'尚无记录';
const backupModes={runtime:'仅程序运行时',windows:'Windows 每日任务'};
const backupStates={SUCCEEDED:'成功',FAILED:'失败',RUNNING:'执行中',INTERRUPTED:'已中断'};
const backupTaskStates={NOT_CONFIGURED:'未设置',REGISTERED:'已核对',REMOVED:'已移除',MISSING:'任务缺失',STALE:'任务定义已改变',UNCONFIRMED:'未确认'};
const backupPriorSettings=settingsView;
settingsView=async function(epoch=loadEpoch){
 await backupPriorSettings(epoch);if(epoch!==loadEpoch||view!=='settings'||me.role!=='所有者')return;
 const state=await api('backup-plan');if(epoch!==loadEpoch||view!=='settings')return;
 const plan=state.plan,runtime=state.runtime,panel=document.createElement('section');panel.className='panel';panel.id='backup-plan-panel';
 panel.innerHTML=`<h2>每日自动备份</h2><p class="subtle">备份当前数据目录中的全部账号。启用后先执行一次，此后每日按本机时间执行。运行时计划需要保持程序开启；Windows 任务需要电脑运行且当前 Windows 用户已登录。</p>
 <div class="form-grid"><p>计划：<strong>${plan.enabled?'已启用':'已关闭'}</strong> · ${esc(backupModes[plan.mode]||plan.mode)} · ${esc(plan.at)}</p><p>Windows 任务：${esc(backupTaskStates[plan.task_state]||plan.task_state)}</p><p>最近成功：${esc(backupDate(runtime.last_success_at))}</p><p>下次计划：${plan.enabled?esc(backupDate(runtime.retry_at||runtime.next_due_at)):'未启用'}</p></div>
 ${state.health.issues.map(issue=>`<div class="notice warn">${esc(issue.message)}</div>`).join('')}
 <p class="subtle small">保留 ${esc(plan.retention_days)} 天，同时至少保留最新三份及最近成功的备份。这里是同机备份；24 小时为恢复点目标，关机、未登录、磁盘不足或任务失败会造成逾期。</p>
 <div class="toolbar"><button data-backup-config>设置每日计划</button><button data-backup-now>立即备份</button><button data-backup-check>核对 Windows 任务</button></div>
 <h3>最近执行记录</h3>${state.runs.length?`<div class="table-wrap"><table><thead><tr><th>开始时间</th><th>方式</th><th>结果</th><th>文件 / 说明</th></tr></thead><tbody>${state.runs.map(run=>`<tr><td>${esc(backupDate(run.started_at))}</td><td>${esc({manual:'人工',scheduled:'运行时计划',windows:'Windows 任务'}[run.trigger]||run.trigger)}</td><td>${esc(backupStates[run.status]||run.status)}</td><td>${esc(run.message||run.filename||'等待完成')}${run.status==='SUCCEEDED'?' · '+(run.bytes/1024/1024).toFixed(1)+' MiB':''}</td></tr>`).join('')}</tbody></table></div>`:'<p class="subtle">尚无已记录的备份执行。</p>'}`;
 $('#content').append(panel);
 panel.querySelector('[data-backup-config]').onclick=()=>formModal('设置每日备份计划',{
  enabled:['自动备份','select',true,['关闭','启用']],mode:['执行方式','select',true,['仅程序运行时','Windows 每日任务']],
  at:['每日时间（本机时间，HH:MM）','text',true],retention_days:['保留天数（7至365）','number',true],password:['再次验证所有者密码','password',true]
 },{enabled:plan.enabled?'启用':'关闭',mode:backupModes[plan.mode],at:plan.at,retention_days:plan.retention_days},async data=>{
  const result=await api('backup-plan',{revision:plan.revision,enabled:data.enabled==='启用',mode:data.mode==='Windows 每日任务'?'windows':'runtime',at:data.at,retention_days:Number(data.retention_days),password:data.password});
  notify(result.plan.task_code?'计划已保存，但 Windows 任务未确认，请查看状态':'备份计划已保存');await loadView();
 },'保存备份计划');
 panel.querySelector('[data-backup-now]').onclick=()=>formModal('立即创建备份',{password:['再次验证所有者密码','password',true]}, {},async data=>{
  const result=await api('backup',data);notify('备份已完成：'+result.name);await loadView();
 });
 panel.querySelector('[data-backup-check]').onclick=()=>formModal('核对 Windows 任务',{password:['再次验证所有者密码','password',true]}, {},async data=>{
  const result=await api('backup-plan/check',data);notify(result.plan.task_code?'任务核对发现问题，请查看计划状态':'任务状态已核对');await loadView();
 });
};
async function refreshBackupHealth(frame){
 if(me?.role!=='所有者'||!frame?.isConnected)return;
 try{const state=await api('backup-plan');if(!frame.isConnected)return;
  frame.querySelector('[data-backup-health]')?.remove();if(!state.health.issues.length)return;
  const notice=document.createElement('div');notice.className='notice warn';notice.dataset.backupHealth='';notice.setAttribute('role','status');
  notice.textContent='备份提醒：'+state.health.issues.map(issue=>issue.message).join('；');
  const open=document.createElement('button');open.textContent='查看备份计划';open.onclick=()=>{view='settings';shell();loadView();};notice.append(' ',open);frame.querySelector('.topbar').after(notice);
 }catch{}
}
const backupPriorShell=shell;
shell=function(){backupPriorShell();if(backupHealthTimer)clearInterval(backupHealthTimer);backupHealthTimer=null;
 if(me?.role==='所有者'){const frame=document.querySelector('.main');refreshBackupHealth(frame);backupHealthTimer=setInterval(()=>refreshBackupHealth(frame),60000);}
};
