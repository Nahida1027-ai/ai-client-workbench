from pathlib import Path
root=Path(__file__).resolve().parent.parent
for relative in ('app/web/privacy.js','README.md','docs/USER_GUIDE.md','docs/API_GUIDE.md','docs/MFA_SECURITY.md','docs/ASSIGNMENTS.md','docs/IMPLEMENTATION_STATUS.md'):
    path=root/relative;text=path.read_text(encoding='utf8').replace('0.10.0','0.11.0')
    if relative=='README.md':
        text=text.replace('加入按成员分派会话','加入线索批量分配、业务标签和复核、整批事务与重试去重、撤权及恢复保留现行负责人；已有按成员分派会话',1)
    if relative=='docs/API_GUIDE.md':text=text.replace('这67个路径','这69个路径')
    if relative=='docs/IMPLEMENTATION_STATUS.md':
        text=text.replace('67个本机路径','69个本机路径').replace('schema v9','schema v10')
        text=text.replace('| 线索评分和原文证据 | score_source、ai_extract、复核与历史、相应测试 |','| 线索评分和原文证据 | score_source、ai_extract、复核与历史；批量分配、业务标签和原子复核、版本冲突整批拒绝、回执重试去重 |')
        text=text.replace('继续实现PRD要求的线索批量分配、标签、复核与完整业务字段分级','已实现线索批量分配、标签和复核；继续完善完整业务字段分级')
        text=text.replace('## 0.11.0 会话分派增量','## 0.10.0 会话分派增量')
        text=text.replace('后续仍需PRD要求的线索批量分配、标签与复核、完整字段分级和与真实平台消息生命周期联调。','后续仍需完整字段分级和与真实平台消息生命周期联调。')
        text+='\n## 0.11.0 线索批量操作增量\n\n已实现每批1至100条线索的成员分配、业务标签增删和复核；逐记录版本及权限核对，任一冲突整批回滚，确认触发的内部任务及去重凭据同事务保存。相同编号及内容重试只返回原回执；撤权后重试仍拒绝。评分保留人工安排、成员撤权退回待分配，恢复保留当前结构化负责人和退回状态并使旧回执失效；删除清理关联回执。界面支持跨页选择、范围改变清空及可读处理历史。详见LEAD_OPERATIONS.md；最终测试数量及EXE验证以本版测试报告为准。真实平台和完整工程验收仍未完成。\n'
    path.write_text(text,encoding='utf8')
for relative in ('work/ui_test_totp.py','work/seed_failed_event.py'):
    path=root/relative;text=path.read_text(encoding='utf8').replace('v10-','v11-').replace('isolated v10','isolated v11');path.write_text(text,encoding='utf8')
for relative,addition in {
 'docs/USER_GUIDE.md':'\n## 线索批量分配、标签与复核\n\n所有者或运营在线索中心勾选记录，可跨页累计最多100条。改变账号、搜索或页面会清空选择。选择批量分配、批量标签或批量复核，填写理由并验证本人密码；必要时补充验证码。任一记录已变或权限不足，整批都不执行，应刷新重新选择。分配候选须获准全部所选账号；不会授予联系许可或会话权限，也不改变已有CRM负责人。详情可读最近100次内部处理历史。详见“线索批量操作说明.md”（源码docs/LEAD_OPERATIONS.md）。\n',
 'docs/API_GUIDE.md':'\n## 线索批量操作（schema v10）\n\nGET /api/leads/assignees接收重复account_id参数，返回全部账号共同可用的成员。POST /api/leads/bulk含UUID command_id、1至100条items(id/version)、operation(assign/tags/review)、reason(8至300字)、reauth_password及必要的mfa_code。assign另含owner_id（空串退回）；tags另含tag_mode(add/remove)、tags；review另含status。所有者/运营通过当前角色、账号与每行版本复核后同事务执行；结果含count、changed、versions、completed_at、replayed。相同成员/编号/规范化内容可重试返回原回执；恢复后旧编号失效。只有内部跟进任务，绝不通过批量复核创建联系许可或消息。完整语义见LEAD_OPERATIONS.md。\n'
}.items():
    path=root/relative;path.write_text(path.read_text(encoding='utf8')+addition,encoding='utf8')
