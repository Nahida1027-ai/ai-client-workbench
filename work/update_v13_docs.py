"""Apply the reviewed 0.13 documentation delta; no product data is read."""
from pathlib import Path
root=Path(__file__).resolve().parent.parent
for name in ('README.md','docs/USER_GUIDE.md','docs/API_GUIDE.md','docs/MFA_SECURITY.md','docs/ASSIGNMENTS.md','docs/LEAD_OPERATIONS.md','docs/SEARCH_PERFORMANCE.md'):
    path=root/name;text=path.read_text(encoding='utf8')
    text=text.replace('0.12.0','0.13.0')
    if name=='README.md':
        text=text.replace('当前版本 0.13.0 优化','当前版本 0.13.0 新增分阶段大容量恢复，保留最新禁止联系及身份撤销、原子发布完整备份，并验证中途中断；恢复范围见 docs/BACKUP_RECOVERY.md。已有搜索优化，针对')
    if name=='docs/API_GUIDE.md':
        text=text.replace('这69个路径','这70个路径').replace('POST的HTTP200仅表示本次操作成功','普通JSON响应的HTTP200表示本次操作成功；恢复进度流的200仅表示请求已接受，必须继续读取最终结果。其他')
        text+='\n\n## 大容量恢复阶段流\n\nPOST /api/backups/restore-stream 接收 name/password；仍须所有者、CSRF及近期MFA。认证失败保持普通JSON错误；开始后返回 application/x-ndjson，以HTTP分块编码持续发送 type=progress 的 phase/done/total。只有 type=result 的完整最终记录确认成功，type=error 或中断均不能视为成功；不要自动重试。流不含客户正文。成功后全部会话失效。GET /api/status 在维护中只返回 initialized/version/maintenance；业务及重复恢复返回503。旧同步 POST /api/backups/restore 保留兼容，使用同一恢复实现。详见 BACKUP_RECOVERY.md。\n'
    if name=='docs/USER_GUIDE.md':
        text+='\n\n## 0.13 大容量备份恢复\n\n恢复窗口显示备份大小及真实阶段进度，并保留备份后最新的禁止联系记录和已撤销身份关联。复制未完成的文件不会显示为可用备份。恢复需要当前所有者密码及近期双重验证；期间保持程序运行，成功后重新登录。关闭页面不会取消已开始操作；未收到完整成功结果时先核对当前状态，不要立即重复恢复。超过512MiB的同机备份已有合成测试，磁盘需预留回滚与隔离副本空间。异机迁移、每日自动备份和实际断电仍未验收。详见“备份恢复说明.md”。\n'
    if name=='docs/ASSIGNMENTS.md':
        text=text.replace('线索批量分配、标签与复核、更多内部规则动作和完整字段分级仍在完整PRD的后续实现范围内','线索批量分配、标签与复核已实现；更多内部规则动作和完整字段分级仍在完整PRD的后续实现范围内')
    path.write_text(text,encoding='utf8')
path=root/'docs/IMPLEMENTATION_STATUS.md';text=path.read_text(encoding='utf8')
text=text.replace('当前0.12.0','当前0.13.0').replace('69个本机路径','70个本机路径')
text=text.replace('验证接近及超过512MB备份的处理方案、删除重放、断电失败回滚与明确RPO/RTO','已验证超过512MiB合成备份的分阶段恢复、删除重放、最新拒绝联系与身份撤销、事务异常和进程中断回滚；实际物理断电、每日自动备份、长期RPO及异机容灾仍需验证')
text+='\n\n## 0.13.0 大容量恢复增量\n\n实现基于磁盘临时依赖图和分批解密的恢复，提供有鉴权的NDJSON阶段流；保留当前拒绝联系和已撤销身份关联、当前成员/任务权限/MFA/安排/已用额度/预算。最终安装使用SQLite目标事务，恢复审计一起提交；备份仅在完整复制后发布，碰撞拒绝覆盖。新增恢复专项覆盖中途异常、独立进程终止、WAL空间估算及角色/MFA/CSRF/维护并发。超过512MiB大库的最终结果与源码绑定，见测试报告及BACKUP_RECOVERY.md。单机恢复样本不是每日自动备份、实际物理断电、跨机恢复或长期RPO验收，完整PRD仍未完成。\n'
path.write_text(text,encoding='utf8')
