"""Update release documentation only; never changes evidence or application code."""
from pathlib import Path
root=Path(__file__).resolve().parent.parent
for name in ('USER_GUIDE.md','API_GUIDE.md','MFA_SECURITY.md','ASSIGNMENTS.md','LEAD_OPERATIONS.md','SEARCH_PERFORMANCE.md','BACKUP_RECOVERY.md'):
    file=root/'docs'/name;text=file.read_text(encoding='utf8')
    text=text.replace('0.13.0','0.14.0',1)
    if name=='USER_GUIDE.md':
        text=text.replace('异机迁移、每日自动备份和实际断电仍未验收。','每日同机备份已加入设置，见“自动备份说明.md”；异机迁移、长期24小时RPO和实际断电仍未验收。')
        if '## 0.14 每日自动备份' not in text:
            text+='\n\n## 0.14 每日自动备份\n\n在系统设置开启每日计划，选择“仅程序运行时”或“Windows 每日任务”，填写时间与保留天数并验证密码。默认关闭；第一次启用安排一次备份，此后按本机时间执行。Windows 任务需要电脑运行且当前用户已登录，程序移动后需重新保存计划。可查看最近成功、失败原因及最近执行记录，或立即创建备份。至少保留最新三份及最近成功的副本；这仍是同机备份。详细条件与24小时恢复点目标的验证边界见“自动备份说明.md”。\n'
    if name=='API_GUIDE.md':
        text=text.replace('这70个路径','这72个路径')
        if '## 每日备份计划' not in text:
            text+='\n\n## 每日备份计划（schema v12）\n\nGET /api/backup-plan 仅所有者可读，返回 plan/runtime/runs/health/local_time_zone；状态和最近20条记录取自同一数据库快照。POST /api/backup-plan 接收 revision、enabled（布尔）、mode（runtime/windows）、at（HH:MM）、retention_days（7至365的整数）、password。需要完整MFA、近期因素证明、Origin/CSRF、本人密码和当前版本；先保存期望开关，再操作本用户Windows任务。task_code非空表示计划已保存但系统任务有问题，不能声称关闭主程序后会执行。POST /api/backup-plan/check 以password重新核对任务定义与最近系统结果；同样需要敏感操作验证。\n\nPOST /api/backup 仍接受password，现通过持久执行记录完成校验后返回name/directory/run_id。只有SUCCEEDED才更新最近成功时间；Windows入口--backup-once不启动HTTP和业务worker，读取最新计划且只执行到期Windows模式任务。真实平台没有新增入口。详见AUTO_BACKUP.md。\n'
    if name=='BACKUP_RECOVERY.md':
        text=text.replace('每日自动备份与 24 小时 RPO、异机密钥与删除日志转移','每日同机备份已实现，见 AUTO_BACKUP.md；长期 24 小时 RPO、异机密钥与删除日志转移')
    file.write_text(text,encoding='utf8')
file=root/'docs/IMPLEMENTATION_STATUS.md';text=file.read_text(encoding='utf8')
text=text.replace('当前0.13.0','当前0.14.0').replace('70个本机路径','72个本机路径').replace('SQLite加密记录、schema v11','SQLite加密记录、schema v12')
text=text.replace('实际物理断电、每日自动备份、长期RPO及异机容灾仍需验证','已有每日同机计划及Windows任务演练；实际物理断电、长期RPO及异机容灾仍需验证')
if '## 0.14.0 每日自动备份增量' not in text:
    text+='\n\n## 0.14.0 每日自动备份增量\n\n新增默认关闭的所有者备份计划、本机每日时间和保留策略、独立运行时调度器、当前用户Windows任务及关闭主程序后的专用入口。领取和成功历史持久化，失败退避、启动补做、任务定义改变或缺失、备份缺失及逾期提示已有验证。恢复保留当前计划和开关，失败复制不计成功，也不因清理历史重新列出。Windows任务采用当前用户普通权限且不保存系统密码；关闭电脑、未登录或系统任务失败时不能保证24小时目标。详见AUTO_BACKUP.md与最终测试报告。异机容灾、连续多日RPO、实际断电及完整PRD其余工作继续保留。\n'
file.write_text(text,encoding='utf8')
file=root/'README.md';text=file.read_text(encoding='utf8')
text=text.replace('当前版本 0.13.0 新增分阶段大容量恢复','当前版本 0.14.0 新增每日自动备份、当前用户Windows任务、失败重试与执行历史，默认关闭，条件见 docs/AUTO_BACKUP.md。已有分阶段大容量恢复',1)
file.write_text(text,encoding='utf8')
