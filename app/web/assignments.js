'use strict';
const assignmentConversationTitle=titles.conversation;
const assignmentShell=shell;
shell=function(){titles.conversation=me.role==='客服'?'我的分派会话':assignmentConversationTitle;assignmentShell();};
columns.conversation=[...(columns.conversation||[]),['assignment','处理成员']];
const assignmentCellText=cellText;
cellText=function(key,value){return key==='assignment'?(value?.assignee_name||'待分派'):assignmentCellText(key,value);};
aliases.assignment='会话分派';
const assignmentCollection=renderCollection;
renderCollection=function(){assignmentCollection();if(view==='conversation'){
 const line=document.createElement('p');line.className='statusline';line.textContent=me.role==='客服'?
  '这里只显示当前分派给你的会话。本人新增的人工咨询会自动归入自己；转派后请由新处理人重新生成草稿。':
  '新接入和历史未分派会话由所有者或运营安排处理人。转派会取消尚未发出的消息，并切换为人工接管。';
 document.querySelector('.toolbar')?.after(line);
}};
const assignmentActions=recordActions;
recordActions=function(r){const actions=assignmentActions(r);if(r.kind==='conversation'){
 if(['所有者','运营'].includes(me.role))actions.push(['分派 / 转派','assign_conversation']);
 if(['所有者','运营','客服'].includes(me.role))actions.push(['查看分派历史','assignment_history']);
}return actions;};
const assignmentShowDetail=showDetail;
showDetail=function(r){assignmentShowDetail(r);if(r?.kind!=='conversation')return;
 const dialog=$('#dialog');for(const dt of dialog.querySelectorAll('dt'))if(dt.textContent===aliases.assignment){
  dt.nextElementSibling.textContent=r.assignment?.assignee_name||'待分派';break;
 }
};
const assignmentDetailAction=detailAction;
detailAction=async function(action,r){
 if(action==='assign_conversation'){
  const fresh=await api('record?id='+encodeURIComponent(r.id));
  const members=await api('conversations/assignees?account_id='+encodeURIComponent(fresh.account_id));
  const choices=[{id:'',label:'退回待分派'},...members.map(m=>({id:m.id,label:m.name+'（'+m.role+'）'}))];
  formModal('分派 / 转派会话',{
   assignee_label:['处理成员','select',true,choices.map(c=>c.label)],
   reason:['分派理由（8至300字，请勿重复客户私密内容）','textarea',true],
   reauth_password:['再次验证当前成员的登录密码','password',true]
  },{assignee_label:choices.find(c=>c.id===fresh.assignment.assignee_id)?.label||choices[0].label},async data=>{
   await api('conversations/assign',{conversation_id:fresh.id,conversation_version:fresh.version,
    assignment_version:fresh.assignment.version,assignee_id:choices.find(c=>c.label===data.assignee_label).id,
    reason:data.reason,reauth_password:data.reauth_password});
   page=0;pageCursors=[''];await loadView();notify('分派已保存。由当前处理人重新生成并审核草稿后再处理发送。');
  },'确认分派');return;
 }
 if(action==='assignment_history'){
  const history=await api('conversations/assignment-history?conversation_id='+encodeURIComponent(r.id));
  modal('会话分派历史',`<p class="subtle small">最多显示最近100次变更。成员停用、撤销账号权限和转派都会撤销原处理人的访问权。</p>${history.map(h=>`<section class="panel"><h3>${esc(h.from_name)} → ${esc(h.to_name)}</h3><p class="subtle small">${esc(h.actor)} · ${esc(formatTime(h.created_at))}</p><p>${esc(h.reason)}</p></section>`).join('')||'<p>此会话尚未发生分派变更。</p>'}`);return;
 }
 return assignmentDetailAction(action,r);
};
