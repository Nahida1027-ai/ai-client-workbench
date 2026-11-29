from pathlib import Path
import hashlib
import zipfile
import json
import datetime
import sys
import shutil
import tempfile
import subprocess
import re

root=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(root));sys.path.insert(0,str(root/'tests'))
from run_checks import source_digest
from app import VERSION
from app.contracts import document
from dependency_audit_v17 import inventory,fingerprint,inputs_digest
checks=json.loads((root/'work/test-results.json').read_text(encoding='utf8'))
if not checks['passed'] or checks['source_sha256']!=source_digest(root):
    raise RuntimeError('当前源码与通过测试的源码不一致，不能生成通过声明')
exe=root/'work/candidate/AIClientWorkbench.exe'
digest=hashlib.sha256(exe.read_bytes()).hexdigest().upper()
ui=json.loads((root/'work/ui-release-v17-results.json').read_text(encoding='utf8'))
expected_ui=['ui_v09.cjs','ui_v10.cjs','ui_v11.cjs','ui_v13.cjs','ui_v14.cjs','ui_v15.cjs','ui_v16.cjs','ui_v17.cjs','ui_smoke.cjs','ui_advanced.cjs','ui_v03.cjs','ui_v04.cjs','ui_v05.cjs','ui_v06.cjs','ui_v07.cjs','ui_v08.cjs']
if not ui['passed'] or ui['exe_sha256']!=digest or [r['script'] for r in ui['results']]!=expected_ui or not all(r['passed'] for r in ui['results']):raise RuntimeError('当前EXE缺少对应的完整界面验证证据')
capacity=json.loads((root/'work/capacity-v04.json').read_text(encoding='utf8'))
large=json.loads((root/'work/capacity-v05.json').read_text(encoding='utf8'))
export=json.loads((root/'work/export-v05.json').read_text(encoding='utf8'))
search=json.loads((root/'work/search-v12.json').read_text(encoding='utf8'))
recovery=json.loads((root/'work/recovery-v13.json').read_text(encoding='utf8'))
windows=json.loads((root/'work/windows-backup-v17-exe.json').read_text(encoding='utf8'))
dependencies=json.loads((root/'work/dependency-audit-v17.json').read_text(encoding='utf8'))
if (not dependencies.get('passed') or dependencies.get('version')!=VERSION or dependencies.get('source_sha256')!=checks['source_sha256']
        or dependencies.get('exe_sha256')!=digest or dependencies.get('dependencies_sha256')!=fingerprint(inventory())
        or dependencies.get('build_inputs_sha256')!=inputs_digest() or dependencies.get('unknown') or dependencies.get('active_advisory_entries')):
    raise RuntimeError('当前构建缺少匹配的依赖清单和公告核对证据')
if (windows.get('version')!=VERSION or windows.get('source_sha256')!=checks['source_sha256'] or windows.get('exe_sha256')!=digest
        or windows.get('mode')!='exe' or not all(windows.get(key) for key in ('registered','completed','removed','changed_trigger_detected','source_unchanged'))):
    raise RuntimeError('当前EXE缺少真实Windows任务执行及清理证据')
if any(r.get('version')!=VERSION or r.get('source_sha256')!=checks['source_sha256'] for r in (capacity,large,export,search,recovery)):raise RuntimeError('容量证据不是当前版本和源码，请重新实测')
if large['leads']!=100000 or any(large['requests'][k]['p95_ms']>=1000 for k in ('list','detail','search')):raise RuntimeError('十万条列表/详情/搜索容量基线未通过')
if not search['passed'] or search['leads']!=100000 or set(search['requests'])!={'common','account_scope','older_rare','absent','next_page'} or any(r['count']!=20 or r['p95_ms']>=1000 for r in search['requests'].values()):raise RuntimeError('五类并发搜索未通过')
if export['rows']!=100000 or export['unique_ids']!=100000 or not export['stream_completed']:raise RuntimeError('十万条完整CSV未通过')
if capacity['created']!=1000 or capacity['queued_ingestion_seconds']>60:raise RuntimeError('千行导入计数或耗时验收未通过')
if not recovery['passed'] or recovery['backup_bytes']<=512*1024*1024 or recovery['records']<200000 or recovery['events']<100000 or recovery['seconds']>=4*3600 or recovery['memory']['peak_working_bytes']>=512*1024*1024 or not {'rollback','validate','safety','install','complete'}<=set(recovery['phases']) or recovery['preserved_current_safety']['inserted']<1 or recovery['preserved_current_safety']['identity_revocations']<1:raise RuntimeError('大容量恢复及当前拒绝联系/身份撤销未通过')
if not recovery.get('event_counts_verified_after_measurement') or not recovery.get('current_security_snapshot_verified') or recovery['event_counts']['backup']['completed_sources']<100000 or recovery['event_counts']['backup']['completed_source_metadata']!=recovery['event_counts']['backup']['completed_sources'] or recovery['event_counts']['restored']['total']!=recovery['events']:raise RuntimeError('恢复记录计数或当前安全快照缺少核对')
build=json.loads((root/'work/build-candidate.json').read_text(encoding='utf8'))
if (build.get('version')!=VERSION or build.get('source_sha256')!=checks['source_sha256'] or build.get('exe_sha256')!=digest
        or build.get('tests')!=checks['tests'] or build.get('build_inputs_sha256')!=inputs_digest() or build.get('dependencies_sha256')!=fingerprint(inventory())):
    raise RuntimeError('Candidate build is not bound to the matching source, checks and locked inputs')
parser_report=json.loads((root/'work/file-parsing-v17-exe.json').read_text(encoding='utf8'))
if (not parser_report.get('passed') or parser_report.get('version')!=VERSION or parser_report.get('source_sha256')!=checks['source_sha256'] or parser_report.get('exe_sha256')!=digest
        or set(parser_report.get('formats',[]))!={'txt','md','docx','pdf'} or parser_report.get('large_roundtrip_characters')!=179999 or not parser_report.get('multi_page_blank_rejected')):
    raise RuntimeError('Actual frozen worker preflight is missing or mismatched')
if not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+',VERSION):raise RuntimeError('Invalid release version')
final=(root/'outputs'/('v'+VERSION)).resolve()
if (root/'outputs').resolve().parent!=root.resolve() or (root/'work').resolve().parent!=root.resolve():raise RuntimeError('Release parents must remain in the workspace')
if final.parent!=(root/'outputs').resolve() or final.exists():raise RuntimeError('Versioned release already exists or path is invalid')
out=Path(tempfile.mkdtemp(prefix='v17-delivery-',dir=root/'work')).resolve()
if out.parent!=(root/'work').resolve():raise RuntimeError('Invalid owned staging path')
(root/'docs/openapi.json').write_text(json.dumps(document(),ensure_ascii=False,indent=2),encoding='utf8')
guides=[('IMPLEMENTATION_STATUS.md','实现状态.md'),('USER_GUIDE.md','使用说明.md'),('API_GUIDE.md','API接口说明.md'),('MFA_SECURITY.md','双重验证说明.md'),('ASSIGNMENTS.md','会话分派说明.md'),('LEAD_OPERATIONS.md','线索批量操作说明.md'),('SEARCH_PERFORMANCE.md','搜索性能说明.md'),('BACKUP_RECOVERY.md','备份恢复说明.md'),('AUTO_BACKUP.md','自动备份说明.md'),('DEPENDENCIES.md','依赖核对说明.md'),('FILE_PROCESSING.md','文件处理说明.md'),('BUSINESS_PROFILE.md','业务配置草案.md'),('SCORING.md','评分规则说明.md'),('DOUYIN_APPLICATION.md','抖音接入准备.md'),('openapi.json','openapi.json')]
for name,target in guides:
    if name.endswith('.md'):
        text=(root/'docs'/name).read_text(encoding='utf8')
        for original,translated in guides:text=text.replace(']('+original+')',']('+translated+')')
        (out/target).write_text(text,encoding='utf8')
    else:shutil.copyfile(root/'docs'/name,out/target)
shutil.copyfile(root/'work/dependency-audit-v17.json',out/'依赖核对.json')
files=[]
for folder in ('app','docs','tests'):
    files.extend(p for p in (root/folder).rglob('*') if p.is_file() and '__pycache__' not in p.parts)
files.extend(root/p for p in ('launcher.py','README.md','build.ps1','requirements-build.txt','requirements.txt','requirements-bootstrap.txt','requirements-lock-win64.txt','.gitignore'))
files.extend(root/'work'/p for p in ('capacity_v04.py','capacity_v05.py','export_v05.py','search_capacity_v12.py','recovery_capacity_v13.py','recovery_evidence_v13.py','windows_backup_v17.py','dependency_audit.py','dependency_audit_v17.py','lock_dependencies.py','build_candidate.py','file_parsing_v17.py'))
with zipfile.ZipFile(out/'AIClientWorkbench-source.zip','w',zipfile.ZIP_DEFLATED) as archive:
    for file in files:archive.write(file,file.relative_to(root).as_posix())
report=f'''# 本机开发版本验证报告

版本：{VERSION}。验证日期：{datetime.datetime.now().strftime('%Y年%m月%d日')}。

源码验证SHA256：`{checks['source_sha256']}`。源码包中的app/tests与实际通过测试的工作区文件逐个核对一致。

## 已取得的验证证据

- 源码业务、知识、许可发送契约、恢复/模型/自动客服准入与HTTP安全测试：{checks['tests']}项全部通过；报告绑定实际测试源码指纹。
- 构建环境固定{dependencies['total']}个Python发行包的版本和兼容wheel SHA256；运行依赖、引导版本和实际环境一致性检查通过。PyPI具体发行版公告核对时间{dependencies['checked_at']}，未知{dependencies['unknown']}，活动公告条目{dependencies['active_advisory_entries']}。pip24.0已更新为26.2.2。证据绑定本EXE、源码、包清单及构建文件；这不是完整原生组件或供应链审查，详见依赖核对说明和JSON。
- 服务端分页、中文片段检索、带签名游标与账号/成员/筛选绑定、旧库回填、索引无原文、双账号关联过滤、恢复后的索引密钥、全库统计、分块CSV及会话中断下载测试；OpenAPI3.1由独立校验器验证，并核对全部{len(document()['paths'])}个实际路径。
- 11项新增隐私/权限专项测试覆盖默认JSON/CSV脱敏、普通搜索不匹配隐藏值、查看授权与本人密码/用途/最新账号域检查、权限撤回、账号域审计、备份不复活旧授权、客户联系方式显式保留/更新/清除、再次验证失败限流、模型输入中的联系信息最小化、公开业务热线引用及草稿审核防止掩码覆盖原值。
- 13项系统身份专项测试覆盖：不依赖活跃所有者执行、不可登录/修改/克隆/跨账号或换根记录、拒绝管理动作与远程评分、任务撤权与事件暂停恢复、重启/恢复保留撤权、委托导入行事务与审计、提交人撤权取消、额度预留后任务撤权取消并释放额度、拒绝用系统身份提交人工草稿、到期清理保留已建客户、索引回填隔离；合成准入下独立系统评估→系统发送契约链通过，没有真实平台调用。
- 10项内部事件专项测试覆盖：失败原因与历史无原文/异常泄漏、效果提交后故障的幂等重放、并发重排单次生效、角色/账号/任务域隔离、原证据变更、重排成员撤权、启动恢复/备份取消旧事件、删除清理、旧无凭据与未知业务通知拒绝重放、签名分页绑定及HTTP鉴权。合成自动链分别在草稿后、提交队列后中断；重放保留一份评测、一份草稿、一份发送记录，UNKNOWN仍只调用一次发送。测试适配器不打包，没有真实外发。
- 17项MFA核心/HTTP专项覆盖公开RFC向量及URI参数、密钥DPAPI/恢复码摘要、验证码并发单次接受、时间回拨/窗口、持久失败限制、恢复码消费及强制重绑、旧因素/会话失效、绑定过期、替换/重置成员两种凭据、备份保留当前消费、密码单因素/恢复码待确认拒绝业务、CSRF及阶段轮换、闲置与绝对期限、敏感操作及保存恢复码不刷新证明年龄。另验证已有实例时不进入数据库迁移。
- 业务测试覆盖：Windows绑定加密、密码、账号隔离、只读角色、导入预览与去重、原文证据、复核保留、CRM建档幂等、知识审核与过期、账号知识隔离、接管版本、禁止联系、内部任务规则、备份完整性、留存清理和OAuth回调校验。
- 20项会话分派核心/HTTP专项覆盖：待分派不可读取、客服创建与初始活动/分派共同回滚、双版本及并发单次分派、候选角色/账号及密码、派生记录/队列/事件/搜索/总数/迭代范围、旧游标与旧写入撤销、待发取消及额度释放、在途回执只归档不重发、重复选择无副作用、成员撤权与再启用、恢复保留现行分派及退回待分派、旧库关联回填、CRM不授予消息权、联系政策接收对象校验、延迟模型结果转派后拒绝、标识符不被联系方式脱敏改写，以及真实HTTP的MFA/CSRF及静态资源加载。
- 23项线索批量核心/HTTP专项覆盖：角色及系统身份边界、全部账号与候选交集、输入/标签上限、逐行版本冲突整批拒绝、重复及并发编号单次生效、撤权后重试拒绝、标签规范化及脱敏搜索、内部任务和索引回滚、首次确认时间、重新评分保留人工字段、成员撤权不复活、恢复保留当前负责人和退回状态及失效旧回执、删除清理、类型限定标识符和真实MFA/密码/CSRF入口；不会授予联系许可或会话权限。
- 6项搜索优化专项覆盖：缺失/过期/零值/NULL元数据按账号准确阻断及后台修复、双侧身份隔离、首100条之外的罕见词与隐藏手机号不可搜索、完整片段核对、常见词翻页无重复、1000个假候选后继续到真实记录、schema10升级保持加密正文与版本不变。现有分页/隐私/会话权限测试继续纳入全量回归。
- 16项恢复核心/HTTP专项覆盖：低空间和WAL逻辑大小、隔离验证失败、原生复制中途异常、独立进程终止后当前库完整性、循环删除闭包、当前拒绝联系及身份撤销、删除和缺失账号不复活、备份同名碰撞和中断不发布、审计原子提交、完成通知异常、所有者/密码/MFA/CSRF、维护并发及无成功结果的错误流。强制进程终止不等于实际物理断电验证。
- 23项每日备份核心/HTTP/Windows驱动专项覆盖：默认关闭、到期单次领取、并发及过期读取、同一快照的状态与历史、失败退避及中断补做、清理失败不抹除成功、恢复保留当前开关、旧副本缺失和逾期提示、至少三份保留且失败或正在复制的文件不挤占可用副本、系统设置失败及启动失败、遗留任务不能执行运行时模式、关闭主程序后的专用入口、密码/MFA/CSRF/版本/角色、路径作为结构化数据传入、任务定义被改变时拒绝确认，以及失败副本在改名失败和历史清理后仍不列出。
- HTTP测试覆盖：首次初始化密钥、登录会话、CSRF/Origin/Host、退出失效、生成记录不可任意改写、密钥不回显、CSV公式转义与静态路径限制。
- 新增CSV完成顺序专项通过：延迟审计提交时客户端不能提前收到成功终止块；审计失败没有成功终止块；读取快照先关闭、各账号域完成审计同事务提交后才结束响应。既有会话中断、筛选范围及全量分批下载测试继续纳入回归。
- 新增14项文件解析/HTTP专项覆盖：真实进程的内存/CPU/输出/超时限制、进程数量和后代清理、宿主突然退出后的Windows清理、短读短写及大段Unicode、消息与摘要绑定、环境最小化、两并发和失败后释放、权限及会话撤回、UTF-16实体拒绝及多页空白PDF拒绝。Job Object只提供进程和资源限制，文件/网络访问沙箱及病毒扫描仍未完成。
- 实际冻结工作进程预检通过TXT、Markdown、DOCX、文字PDF、179999字符中文/Emoji往返及多页空白PDF拒绝。新增EXE界面组验证实际主程序启动实际工作进程、错误后重试、旧预览清空、表单改变后丢弃迟到结果、保存草稿、两并发和大段正文完整返回；未启用产品测试开关。
- 新增24项评分规则/HTTP测试：草稿与不可变发布、恢复为草稿、字面词组和Unicode原文位置、询价/社交/同行/售后/拒绝区分、模型标识不可冒充、完整历史分页、权限与MFA、并发变更拒绝、审计失败回滚、删除和旧库恢复；事件提交后中断重试只产生一份评分、历史及审计。新增EXE评分界面验证草稿/发布/回退、版本冲突、账号切换迟到结果、脱敏和运营只读。合成测试不代替200条独立业务评测。
- 打包后的EXE实际启动，使用与用户数据隔离的测试目录。
- 通过界面执行“创建账号→业务关键词→原文录入→后台评分→人工复核→CRM客户”。
- 通过界面执行“知识录入→审核发布→咨询录入→检索草稿”，并确认发送请求被阻断。
- 通过界面执行知识文件提取预览、草稿发布、历史浏览与混合检索；客户身份关联及撤销；授权证据待核验与撤回；持久阻断记录查看。
- 打包后的PDF文字提取验证通过；快速切换页面的延迟响应测试通过。
- 通过界面执行标准问答发布、影子试跑与人工复核；人工样本不计官方准入，未满足条件无法开启自动模式。
- 通过界面执行备份、删除客户、恢复、重新登录；已删除客户没有恢复，模型密钥已清除，客服模式恢复为辅助。
- 通过界面执行自定义CSV列映射→校验→后台完成，核对新增/重复/错误均为1，导出错误行号；登记CNY25.50实际成本；登记咨询与人工答复，查看客服时间线与约600秒首答，切换成熟队列窗口并核实无回执时仍为未知。
- 新界面通过30条服务端分页的前后翻页、第一页之外的独有关键词搜索、真实筛选CSV下载、可搜索及加载更多的关联客户选择；延迟响应不会覆盖已切换页面。
- 第六组EXE界面验证通过：客户列表/详情脱敏→所有者密码与用途查看→修改阶段保留原联系方式→新增客服并单独授予查看权限→客服本人验证后查看→模拟61秒清空→所有者撤回权限→原登录失效→重新登录不显示查看入口；默认脱敏和显式完整CSV均逐份核对。
- 第七组EXE界面验证通过：选择账号→所有者密码暂停规则评分→录入来源→后台不生成线索→恢复权限→只生成一条线索；审计接口及页面确认独立system_task类型及固定任务ID，未冒充所有者。
- 第八组EXE界面验证通过：仅在隔离测试库准备合成失败→失败列表与历史不含原文→错误密码拒绝→核对理由及正确密码重新排队→后台完成且仅一条线索→旧版本重复请求被拒绝→审计成员可读账号历史但没有重排入口。故障准备器仅在work测试目录，不打入EXE或源码交付包。
- 新增MFA界面组在全新隔离数据上首先执行：密码通过但业务拒绝→本机SVG二维码与手动密钥→确认绑定/保存10条恢复码→完整工作台；设置的嵌套验证弹窗拒绝错误密码；使用恢复码仅可重新绑定且旧完整会话失效；新的TOTP用于重新生成恢复码与更换验证器。既有八组业务随后使用真实MFA会话执行，未启用跳过因素的产品开关。验证码由测试验证器生成，没有实体手机扫码验证。
- 新增分派界面组通过：所有者分派给客服甲→客服甲生成草稿→客服乙直接查询拒绝→运营通过真实转派界面及本人密码转给乙→甲旧记录/草稿/审核均被拒绝→乙可见分派历史→所有者停用乙使原登录失效、会话退回待分派→重新启用并重新MFA登录仍不能访问原会话。
- 新增线索批量界面组通过：34条跨页选择→错误密码拒绝→分配→批量规范化标签→已提交成功但浏览器响应丢失后原编号重试只产生一次效果→一条记录并发改变导致整批拒绝→刷新清空选择→批量复核及可读历史→搜索/页面改变清空→客服没有批量入口且API拒绝。
- 新增恢复界面组通过：显式确认文字及错误密码拦截→真实带鉴权NDJSON阶段流→完整最终结果→全部会话退出及真实MFA重新登录；备份内客户保留、备份后普通客户消失、最新禁止联系保留、账号未授权。
- 0.17.0 每日新鲜度与批量重评覆盖原文版本、现行权限、暂停及续跑、事务回滚、当前规则与账号隔离、人工复核及CRM保留、还原后的任务状态。EXE界面验证发布时选择重评、暂停与恢复、手动启动当前规则重评及结果历史。
- 新增自动备份界面组通过：错误密码拒绝→所有者设置运行时计划与保留天数→独立后台调度器实际执行当前计划→成功历史→立即备份→关闭计划；只读成员无管理入口且API拒绝。共{len(ui['results'])}组EXE界面测试，脚本异常数为0。
- 最终EXE的真实Windows任务演练：以当前用户普通权限注册隔离任务，改变每日时间后检测到STALE，重新安装后由Windows启动实际EXE的--backup-once入口，主程序未运行时完成{windows['bytes']}字节备份，最后禁用计划并核对任务已移除。报告绑定本EXE和app/tests指纹；没有注册用户真实数据目录的任务。单次演练不等于连续多日24小时RPO。
- 十万条纯合成来源及其十万条线索（数据库约{large['database_bytes']/1024/1024:.1f}MiB），10名并发成员，经真实登录与本机HTTP：列表120请求P95 {large['requests']['list']['p95_ms']}ms，详情120请求P95 {large['requests']['detail']['p95_ms']}ms；高频词搜索40请求P95 {large['requests']['search']['p95_ms']}ms。工作负载为无待处理平台/模型任务的本机基线，不代表全部后台任务繁忙时表现。
- 扩展搜索共100次测量、20次翻页准备，10名并发成员：高频词P95 {search['requests']['common']['p95_ms']}ms，账号筛选 {search['requests']['account_scope']['p95_ms']}ms，唯一旧记录 {search['requests']['older_rare']['p95_ms']}ms，无结果 {search['requests']['absent']['p95_ms']}ms，后续翻页 {search['requests']['next_page']['p95_ms']}ms；各20次。五类当前样本均通过一秒P95门槛；不是任意词、电脑或繁忙任务下的性能保证。所有容量报告绑定本次app/tests源码指纹。
- 通过真实分块CSV接口逐行解析{export['rows']}条线索，唯一ID {export['unique_ids']}个，完整接收约{export['seconds']}秒，没有一万条截断；此测试在本机合成库执行，不含真实客户数据。
- 1000行纯合成资料单次实测：预览 {capacity['preview_seconds']} 秒，按实际2秒后台调度完成录入 {capacity['queued_ingestion_seconds']} 秒，新增1000行、重复和错误0。测试期间每轮最多处理20条规则分析；该耗时不表示1000条评分已全部完成，也不代表十万条或不同电脑的性能。
- 大容量恢复：备份{recovery['backup_bytes']/1024/1024:.1f}MiB，包含{recovery['record_counts']['backup']['source']}条来源、{recovery['record_counts']['backup']['lead']}条线索、{recovery['event_counts']['backup']['completed_sources']}条完成来源事件及相应执行元数据。恢复后{recovery['records']}条业务记录、{recovery['events']}条事件记录（含已取消的其他内部事件，不能全计为完成）。真实本机HTTP/MFA阶段流耗时{recovery['seconds']}秒，全过程峰值工作集{recovery['memory']['peak_working_bytes']/1024/1024:.1f}MiB（含夹具准备和删除，不能当作纯恢复峰值）。完整性、当前成员撤权/分派/MFA、删除、已用额度、模型预算、最新拒绝联系和身份撤销均核对。计时完成后只读复核事件类型/状态计数，不改变耗时。该场景通过四小时门槛；不证明任意规模或实际物理断电、异机迁移、24小时RPO。
- 语义向量与重排验证为合成服务响应的协议测试：非词面匹配召回、维度/数值/索引校验、预算、服务异常显式降级；未调用真实收费模型。
- 恢复保留当前成员、使用额度及模型预算；删除日志损坏、非法路径、错误密码或损坏备份均拒绝恢复。维护模式等待已有任务结束并阻止新任务进入。
- 本地发送契约验证包括：并发单次调用、配额占用、未知态不重发、人工核对、接管取消与重启恢复。合成适配器只在测试目录中，不会打入EXE，也不产生真实平台网络调用。
- 删除已发送草稿后，已使用额度仍然保留，不能通过删除业务数据重置频控；schema v1升级保留原加密记录。
- 本地合成发送在途期间删除会话后，接受回执只保留必要状态和已用额度，不重建已删除会话/正文。该测试没有真实平台网络调用。
- 导入逐行事务把来源、索引、去重、事件、审计和检查点共同提交；已测试内部保存后异常、检查点失败时整行回滚，以及重放旧版本已提交行仍保持计数正确。
- 容量测试环境：Windows11、本机i9-14900HX/32逻辑处理器、约16GB内存、Python3.12.2、SQLite3.43.1。外部平台和模型未调用。
- 容量测试登录使用真实HTTP注册/验证码流程；只有测试验证器的OTP时钟在登录阶段推进以免等待下一时间步，完整业务会话及接口检查均启用。浏览器测试可复用其已验证会话，失效后重新通过验证器登录。测试辅助器不打入EXE。
- 主要导航及知识、身份、许可、队列、标准问答、影子评测、自动准入与恢复流程完成界面检查，浏览器脚本异常数为0；主要页面截图已在工作目录内部检查。
- 打包警告检查：平台条件导入、PyInstaller运行钩子、PDF可选字体/图片/加密库及QR可选png/PIL/lxml有提示，未发现本程序缺失入口模块；文字PDF与使用标准库XML生成的SVG二维码均在EXE界面实测。

## 产物

单文件Windows x64程序，大小 {exe.stat().st_size:,} 字节。

SHA256：`{digest}`

源码包包含 app、tests、docs、启动入口、README、构建脚本及依赖声明，不包含测试数据库、初始化密钥、虚拟环境或真实平台凭据。新界面分页及分批导出覆盖完整当前权限/查询范围，旧数组接口仍有窗口上限，见API说明。

## 验证范围限制

这不是完整PRD验收报告。用户已取得抖音超管并完成企业或个体工商户主体认证；尚未确认创建应用与获批能力，未进行平台OAuth成功绑定、搜索/评论/私信调用、外部Webhook及自动客服联调。已取得指定十万条本机容量和超过512MiB恢复基线；尚未进行所有任务繁忙下的峰值、长期可用性、真实模型质量、200条独立业务标注评测、7天影子运行、连续多日自动备份/长期24小时RPO、实际物理断电、跨机恢复及完整安全审查。联系信息识别只覆盖结构化contact与识别到的大陆手机/邮箱，平台稳定ID和公开业务知识保留；不代表完整PII分类。查看后的60秒清空仅是界面限制，无法追回已获取的信息。HTTP入口强制MFA不代表抗钓鱼或认证等级声明；内部可信Python调用不是对外登录入口，同Windows用户下恶意程序边界不变。独立系统身份是服务内授权边界，不是操作系统进程隔离。内部控制台只支持已有评分与客服处理器；外部签名事件回放、多worker、长期事件归档、完整字段分级、条件适用时的OIDC/云端身份等仍待实现，见实现状态。

源码及剩余实现范围见同目录的“实现状态.md”；完整目标继续保留，不能以本报告中的通过项代替全量完成证明。
'''
report=report.replace('成员会话分派、OIDC/云端身份','完整字段分级、条件适用时的OIDC/云端身份')
(out/'测试报告.md').write_text(report,encoding='utf8')
(out/'SHA256SUMS.txt').write_text(digest+'  AIClientWorkbench.exe\n',encoding='ascii')
shutil.copyfile(exe,out/'AIClientWorkbench.exe')
if hashlib.sha256((out/'AIClientWorkbench.exe').read_bytes()).hexdigest().upper()!=digest:raise RuntimeError('Candidate copy changed')
subprocess.run([sys.executable,str(root/'work/verify_delivery_v17.py'),'--directory',str(out)],cwd=root,check=True)
# Both resolved paths are owned workspace children; rename publishes the whole
# verified directory on this volume, and refuses to overwrite a released version.
if out.parent!=(root/'work').resolve() or final.parent!=(root/'outputs').resolve():raise RuntimeError('Publish path changed')
out.rename(final)
print(json.dumps({'exe_bytes':exe.stat().st_size,'sha256':digest,'source_files':len(files),'directory':str(final)},ensure_ascii=False))
