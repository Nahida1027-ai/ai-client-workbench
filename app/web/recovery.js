'use strict';
let recoveryRunning=false;
const recoveryTopAction=topAction;
topAction=async function(action){
 if(action!=='restore_backup')return recoveryTopAction(action);
 if(recoveryRunning)throw Error('恢复已开始，请等待完成；不要重复提交');
 const backups=await api('backups');if(!backups.length)throw Error('尚无本机备份，请先创建备份');
 const choices=backups.map(b=>({name:b.name,label:b.name+'（'+(b.bytes/1024/1024).toFixed(1)+' MiB）'}));
 const d=formModal('恢复本机备份',{
  backup_label:['选择本机备份','select',true,choices.map(c=>c.label)],password:['再次验证当前所有者密码','password',true],
  confirmation:['输入“恢复”确认替换业务数据','text',true]
 },{},async data=>{
  if(data.confirmation!=='恢复')throw Error('请输入“恢复”以确认');
  recoveryRunning=true;d.querySelectorAll('[data-restore-progress]').forEach(node=>node.remove());const status=document.createElement('div');status.className='notice';status.dataset.restoreProgress='';status.textContent='正在验证并准备恢复…';d.querySelector('#edit-form').append(status);
  const labels={waiting:'等待当前任务结束',rollback:'保存恢复前的回滚备份',integrity:'检查备份完整性',stage_copy:'建立隔离校验副本',
    validate:'核验业务记录与删除依赖',validate_aux:'核验其他加密资料',deletions:'重放删除记录',safety:'保留最新禁止联系和身份撤销',sanitize:'保留现行权限并清理旧授权',install:'应用恢复结果',complete:'恢复完成'};
  let received=false;
  try{
   const response=await fetch('/api/backups/restore-stream',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF':csrf},
     body:JSON.stringify({name:choices.find(c=>c.label===data.backup_label).name,password:data.password})});
   if(!response.ok)throw Error((await response.json()).error||'恢复请求未获允许');
   received=true;const reader=response.body.getReader(),decoder=new TextDecoder();let buffer='',result=null;
   const consume=line=>{if(!line.trim())return;const item=JSON.parse(line);if(item.type==='error')throw Error(item.error);
    if(item.type==='result'){result=item.result;return;}
    if(item.type==='progress'&&status.isConnected){const detail=item.total?(['rollback','stage_copy','install'].includes(item.phase)?' · '+Math.floor(item.done/item.total*100)+'%':' · '+item.done+' / '+item.total+'条记录'):'';status.textContent=(labels[item.phase]||'正在恢复')+detail;}
   };
   while(true){const item=await reader.read();buffer+=decoder.decode(item.value||new Uint8Array(),{stream:!item.done});let boundary;
    while((boundary=buffer.indexOf('\n'))>=0){consume(buffer.slice(0,boundary));buffer=buffer.slice(boundary+1);}
    if(buffer.length>65536)throw Error('恢复进度格式异常');if(item.done)break;
   }
   consume(buffer);if(!result)throw Error('未收到完整恢复结果，当前状态未知；请等待程序完成后重新登录核对，不要立即重复恢复');
   notify(result.message);setTimeout(()=>location.reload(),100);
  }catch(error){
   if(status.isConnected)status.textContent=received?'恢复未获得完整成功确认。'+error.message:error.message;
   throw error;
  }finally{recoveryRunning=false;}
 },'恢复并重新登录');
 const note=document.createElement('p');note.className='notice warn';note.textContent='恢复期间暂停业务操作，保留当前成员、撤权和已用额度，并清除旧平台密钥及待发许可。请保持本机程序运行；关闭页面不会撤销已开始的恢复。';d.querySelector('#edit-form').prepend(note);
};
