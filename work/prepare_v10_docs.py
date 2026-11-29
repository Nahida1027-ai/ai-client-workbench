from pathlib import Path
root=Path(__file__).resolve().parent.parent
for relative in ('README.md','docs/USER_GUIDE.md','docs/API_GUIDE.md','docs/IMPLEMENTATION_STATUS.md','docs/MFA_SECURITY.md','app/web/privacy.js'):
    path=root/relative;text=path.read_text(encoding='utf8').replace('0.9.0','0.10.0')
    if relative=='README.md':text=text.replace('当前版本 0.10.0 加入全部成员强制双重验证','当前版本 0.10.0 加入按成员分派会话、转派与撤权、派生记录和队列隔离、在途回执保留及恢复不复活旧分派。保留全部成员强制双重验证')
    if relative=='docs/API_GUIDE.md':text=text.replace('这64个路径','这67个路径')
    if relative=='docs/IMPLEMENTATION_STATUS.md':
        text=text.replace('OIDC、分派会话与完整字段分级尚缺','会话与派生内容已有真实成员分派、转派及撤权；OIDC与完整字段分级尚缺')
        text=text.replace('人工时间线已实现；','人工时间线及会话分派已实现；')
        text=text.replace('64个本机路径','67个本机路径').replace('schema v8','schema v9')
        text=text.replace('成员级会话分派与业务字段分级','自动排班、技能/负载路由与业务字段分级')
    path.write_text(text,encoding='utf8')
for relative,addition in {
'docs/USER_GUIDE.md':'\n## 会话分派与转派\n\n所有者或运营在会话详情选择“分派 / 转派”，选择处理成员并填写理由、本人密码。客服在“我的分派会话”只处理当前分派给自己的会话；本人新增人工咨询自动归入自己，旧会话及所有者/运营新增会话默认待分派。转派会人工接管、取消尚未发出的消息，原客服下次请求即失去会话及其草稿、时间线、评测、队列和事件访问权。新处理人须重新生成草稿。成员停用或失去账号权限后退回待分派，重新启用不恢复旧分派。恢复备份保留当前分派与撤权结果。CRM仍按账号共享，关联客户不授予其他会话权限；完整联系方式仍须独立授权。详见“会话分派说明.md”。\n',
'docs/API_GUIDE.md':'\n## 会话分派域（schema v9）\n\n新增GET /api/conversations/assignees、GET /api/conversations/assignment-history、POST /api/conversations/assign。所有者/运营分派须本人密码和近期MFA，并同时提交会话及分派版本；客服不可自认领。派生查询、队列、客服事件、计数、搜索及分页都按当前分派过滤，分派变更使旧客服游标失效。成员撤权取消不再适用的分派；恢复保留当前分派及撤权，不恢复备份内的历史权限。CRM仍是账号域，关联不扩大消息访问权。详细字段、数据表及在途消息边界见ASSIGNMENTS.md和OpenAPI。\n',
'docs/IMPLEMENTATION_STATUS.md':'\n## 0.10.0 会话分派增量\n\n已实现所有者/运营分派、客服本人录入自动归入自己、双版本并发核对、逐请求会话/派生记录/队列/事件隔离、转派取消待发及预留额度释放、控制版本失效、旧分页失效、成员撤权不复活、恢复保留当前分派、分派历史与旧库关联索引回填。在途接受回执保留且不重发；远程草稿在返回前再次核对权限和会话版本。CRM维持账号域，不通过身份关联授予其他会话。细节与验证边界见ASSIGNMENTS.md。\n\n后续仍需自动排班、技能/负载路由、完整字段分级和与真实平台消息生命周期联调。本增量不代表完整PRD完成。\n'
}.items():
    path=root/relative;text=path.read_text(encoding='utf8')
    if addition.strip().splitlines()[0] not in text:path.write_text(text+addition,encoding='utf8')
