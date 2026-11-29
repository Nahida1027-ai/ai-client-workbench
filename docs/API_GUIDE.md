# 本机接口与事件执行说明

版本0.17.0。机器可读契约为 `openapi.json`，采用OpenAPI3.1.0并通过独立校验器检查。运行程序登录后，可在当前本机服务源下读取 `/api/openapi.json`，其中服务器地址会使用实际端口。离线文件中的8765只是示例。规范依据见 [OpenAPI 3.1.0](https://spec.openapis.org/oas/v3.1.0)。

本机程序提供79个接口路径。0.17.0新增批量重评的启动、重试和进度，详见[评分规则说明](SCORING.md)。平台接入及审批状态见[实现状态](IMPLEMENTATION_STATUS.md)。

## 会话和调用

服务只监听127.0.0.1。Host必须严格为当前127.0.0.1及端口；POST只接受JSON、精确Origin、有效`ai_session`会话和`X-CSRF`。初始化仅在未有成员时接受EXE生成的`X-Launch-Key`；不要把初始化URL、会话或密钥写入日志。密码通过仅进入5分钟受限会话；完成MFA后才能访问业务。各验证阶段轮换Cookie和CSRF，完整会话闲置30分钟或绝对8小时后过期。受限阶段通过`GET /api/mfa/status`获取CSRF，完整会话也可读取`GET /api/me`。普通JSON响应的HTTP200表示该接口操作成功，后台任务仍需查询执行状态；恢复进度流的200仅表示请求已接受，必须继续读取最终结果。这些状态不代表平台接受、送达或已读。

创建/修改 `POST /api/records/{kind}` 包含record，修改还需id和version。派生数据如lead、draft、activity、import_job不能直接创建。写字段定义见契约Write_*组件；状态动作由`POST /api/action`完成，各动作仍复核角色与所属账号。400表示输入、版本或状态不允许，403表示会话/权限/请求来源失败，503表示恢复维护尚不能开始/执行。

## 后台CSV

1. `imports/columns`提交文本和账号，返回表头与样例。
2. `imports/preview`提交文本、固定账号、处理依据及字段→CSV列名的mapping。不会访问URL；逐行校验，最多10000行和10MB，响应含固定id/version及前20行预览。
3. `imports/commit`提交id/version进入QUEUED。重复确认同一队列或已完成任务不会重新导入。
4. `GET imports/job?id=...`读取进度；`GET imports/errors?id=...`获得错误行号CSV。错误行不写入。accepted=created+duplicates，失败行另列。
5. `imports/control`的cancel清除暂存文件，已经录入的来源保留；resume只用于权限变化暂停的任务，并改用当前处理人。处理前逐行读取最新权限。

后台每轮最多处理100行，每行在同一事务内写入来源、去重、索引、事件、审计和检查点。任一部分失败，整行回滚。旧版本曾成功写入而检查点未保存的行，重启重放仍依据稳定ID去重，并用批次/行号校正新增计数。RUNNING租约60秒，启动时恢复未完成检查点。完成/取消清除原始文件和映射选项；预览/暂停7天后自动清理。删除业务证据会取消该账号未完成批次并清除暂存原文，恢复也不会重新排队旧批次。

## 指标口径

`GET analytics?days=30&account_id=...`按授权账号统计。主区间为当前时刻前days天。7/30天成熟队列各向前平移观察期，在观察期结束前连续days天首次确认、目前仍有效的线索为分母；成交发生在确认后相应窗口内，同一线索多笔成交只计一次。尚在观察中的线索不进入成熟分母。没有首次确认时间的历史记录不回填虚构时间。

首答从首条有实际时间的咨询开始；只有人工服务答复或官方接口接受记录参与，系统确认不参与。包含人工记录与纯官方回执分列，未知不记零，均不代表客户已读。成本和成交按币种分列，不估算汇率。实际成本由凭据人工登记；模型调用次数不直接换算为费用。AI解决率只对已实际登记使用AI答复且有人工作出解决评估的会话计算，沉默或无评估为未知。首次归因使用来源→线索→CRM→成交关系，编辑CRM保留原始关联；没有末次触达证据时不生成末次归因。

## 目前上限与后续执行

新界面使用`GET /api/records-page/{kind}`，每页1至100条，默认30条；参数account_id、q、cursor。无关键词返回当前范围总数；搜索总数为null，不能用当前页条数充当总数。游标带签名，绑定成员、角色、当前账号权限及筛选，30分钟失效。按updated_at/id降序浏览，修改会导致记录移动，应刷新重新开始。普通记录、导入任务、发送任务均可继续翻页，不受旧列表窗口影响。

关键词经NFKC及大小写规范化，最多120字、8个词，全部词需符合。索引按账号域保存带密钥的BLAKE2检索标记，正文仍经Windows加密，采用无内容FTS5索引。原文核对避免片段组合导致假命中；高频词先检查最近记录，稀疏词使用索引缩小范围。每请求最多核对1000候选，剩余候选通过next_cursor继续。首次升级旧库在后台建索引，search_ready=false时应显示准备中。审计只读不能搜索正文。索引仍暴露重复频率和记录关联等元数据，不把它当作完全隐藏访问模式的方案。实现依据：[SQLite FTS5](https://www.sqlite.org/fts5.html)、[Python hashlib](https://docs.python.org/3.12/library/hashlib.html#blake2)。

`GET /api/record?id=...`读取单条详情并重新检查所属账号。客户选择器采用相同分页查询，可搜索和加载更多。`POST /api/export/stream`提交kind、password及可选account_id/q，按同一SQLite快照逐批输出全部匹配CSV，X-Export-Rows为实际匹配数；会话在批次和结束时复核。成功才发送HTTP正常结束块，客户端必须完整读取后确认成功。正文中的公式前缀转义，金额0保留。浏览器支持时直接写入用户选择的文件，其余浏览器下载时会缓存在浏览器内存中。导出期间修改的记录在下一次导出体现。

旧`records/{kind}`数组接口仍保留10000条窗口，导入任务旧接口1000批；响应标记窗口是否达到上限，供旧客户端识别。旧JSON导出不用于大容量场景，新界面已使用分批下载。分析报告单类记录扫描上限仍为100万。0.13取消原512MiB恢复入口限制，超过该大小的同机恢复有独立合成测试；任意规模、异机和极长原文等负载仍需另行验收。十万条容量证据仅覆盖报告列明的基线，不证明全部后台任务繁忙时的表现。

source.ingested.v1持久事件驱动本地规则分析，每轮最多20条；失败保留FAILED，由事件控制台显式核对后重排。conversation.recorded.v1驱动客服评测。平台签名事件、分页游标、消息乱序与撤权回调的真实处理仍待接入。导入任务与发送任务均独立于网页生命周期，但依赖本机EXE保持运行。

## 默认脱敏与显式查看

普通JSON、默认CSV及默认检索仅使用可见投影：识别到的中国大陆手机与邮箱隐藏，客户contact字段即使不是这两种格式也隐藏。平台稳定标识保留；公开知识、事实和FAQ不当作客户私人信息，已审核引用里的公开热线可用于草稿。此实现不是完整PII分类器。索引升级标记privacy-v1，旧FTS索引清空后后台回填脱敏文本；期间search_ready=false。禁止依赖普通搜索推断隐藏联系信息。

`GET /api/me`返回read_kinds/write_kinds及reveal_contact等界面能力，服务端仍逐请求强制检查。知识管理员仅可读取account/knowledge/fact/faq；审计只读不能读取业务正文或搜索正文。`GET /api/audit`对审计只读先按当前账号域筛选再截取500行；旧无账号归属日志仅所有者可见。

`POST /api/sensitive/view`含id/password/reason，reason长8至300字。所有者或有contact.view授权的运营/客服，经本人密码验证及最新账号权限检查后，只返回被隐藏的fields和display_seconds=60；记录sensitive.viewed审计。返回值为无缓存敏感信息，客户端须及时清空，但不能撤回已传输内容。密码复验本身不是MFA；此HTTP操作同时要求完整MFA会话及5分钟内的因素证明，超过期限返回428要求mfa_code。密码连续失败5次后5分钟内拒绝再次验证。

创建成员需owner_password；`POST /api/user-access`含成员id/role/accounts/active/contact_access/password。role仅支持四种非所有者角色，contact_access仅运营/客服可用；需当前所有者密码。更改后该成员全部会话失效，禁用成员可重新启用但旧会话不会恢复。备份恢复保留当前member_permissions和当前成员，不使用旧备份重新授予权限。

编辑customer可传contact_action=keep/set/clear，默认keep保留原始contact/contact_basis；set要求完整新值与依据，clear清空。带星号的显示值不可作为新联系方式。其他字段未修改的脱敏显示值会保留原始内容；改动含隐藏片段时须明确重写，防止显示值覆盖原值。包含私人联系信息的草稿不能直接以星号显示值通过审核。

两种导出均默认脱敏。显式include_sensitive=true仅所有者可用，除password外还需8至300字reason；流式接口只有该操作可按隐藏原值筛选。流式完整导出逐账号记录审计及用途；旧JSON导出仅记全局审计，只有所有者可见。导出仍复核账号权限。不要在用途文本填写私人联系方式。

## 后台系统身份

`GET /api/system-tasks?account_id=...`仅所有者可读该账号六种任务的task/name/enabled/version。`POST /api/system-tasks`含account_id/task/enabled/version/password，需当前所有者密码及乐观版本；变更记录账号域审计，不授予任何平台能力。任务键为source.analyze/source.import/conversation.evaluate/delivery.dispatch/retention.cleanup/index.rebuild。未单独暂停的内置任务默认启用，仍受业务、平台、许可与外发准入限制。

系统身份只在服务内签发，不属于users，不通过HTTP传递或登录，绑定发行实例、任务授权版本、账号及业务根记录；伪造/修改/克隆或跨服务实例使用均拒绝。每次关键访问重读当前任务授权；恢复变更实例世代且保留当前system_grants。导入身份额外绑定批次行事务与委托成员，检查委托成员当前权限；不继承其所有者角色。审计新增actor_id/actor_type，类型system_task区别于member，旧记录类型legacy。

因任务撤权暂停的来源/会话事件状态PAUSED，重新启用仅恢复相应账号与事件类型。无对应记录或目标类型不符的事件取消，不重建已删原文。其他运行失败仍为FAILED，已有内部处理器可按下述事件接口核对后重排。导入暂停后仍须人工resume。队列含requester证据；出队占额度前及调用前核查原成员权限或自动提交任务版本，失效即CANCELLED，未调用额度释放，缺证据旧待发取消。该机制不改变UNKNOWN不得重发的约束。已进入CALLING后仍须记录必要回执和已用额度，后续撤权不能撤回已发出的请求。


## 内部事件控制台

新增三个入口：GET /api/events、GET /api/events/history?id=...、POST /api/events/retry。列表含account_id、status、cursor、limit（默认30、最大100）；默认FAILED，status空串为全部。返回items、has_more、next_cursor。签名游标绑定当前成员、角色、账号授权及筛选，30分钟有效。列表按created_at/id降序，状态会动态变化，变化后刷新；不提供跨请求快照。

支持source.ingested.v1、conversation.recorded.v1、message.received.v1三个处理器。公开字段有id/type/name/account_id/aggregate_id/status/version/attempts/code/message/retry_allowed/retry_blocked_reason，不返回payload、basis或原异常内容。运营/所有者可处理当前账号，客服只可查看及处理客服事件，审计只读可查看账号域元数据及历史，知识管理员与系统身份不得调用。历史最多返回最近100次处理与最近100次人工请求，不等于持久化历史只有100条。

重排参数id/version/password/reason（8至300字）。只对有执行凭据、原记录及客服配置未变、任务仍启用的FAILED开放；版本比对与状态改变、请求历史及账号域审计在同一事务提交。每事件每小时最多10次。执行前再复核最新重排成员与系统任务权限。旧版本无凭据的FAILED不推定安全可重放。源证据、模式或知识失效时不创建新发送，原记录需人工重新处理。

schema v7新增event_meta/event_runs/event_retries；basis与重排理由通过DPAPI保护。系统执行身份仍按账号及根记录绑定；副作用凭据在来源评分或评测提交的同一事务写入dedup。自动草稿以会话/入站消息单独去重，发送提交沿用原幂等键；已占用或未知状态不因为重放事件被重置。启动只恢复上次PROCESSING；FAILED等人工处理，不轮询自动重试。恢复备份取消PENDING/PROCESSING/PAUSED/FAILED，并使旧版本凭据失效；删除来源或会话同时删除对应事件元数据与历史。一般业务通知可完成，但没有业务处理器与重放入口。外部平台签名事件及多worker调度尚未接入。

## MFA状态机及敏感操作

新增8个路径：GET /api/mfa/status，POST /api/mfa/enroll/start、mfa/enroll/confirm、mfa/verify、mfa/ack、mfa/recovery-codes、mfa/replace、mfa/member-reset。login/setup返回user/csrf/phase，密码通过仅进入enroll或verify；该阶段user只含id/name/role，不含经营账号范围。受限会话只可访问验证流程和logout，业务API、契约、导出等一律拒绝。

enroll/start仅受限绑定阶段可调用，返回secret/uri/qr；confirm含code，成功轮换Cookie/CSRF到codes_ack并返回codes；ack含saved=true，确认后轮换到full。verify含code或recovery_code二选一；恢复码成功进入recover_enroll，旧因素及旧会话失效，不能直接进入full。更换验证器进入replace_enroll；新因素确认前旧因素有效，确认后旧因素/旧恢复码/旧会话失效。status只有codes_ack阶段会回显当前待确认恢复码，不能缓存，完成确认后不再回显。

所有写操作仍须Origin/Host、Cookie与X-CSRF。因素管理始终提供reauth_password和新的mfa_code；普通敏感操作使用原password/owner_password/old_password字段或新增reauth_password，并检查5分钟内的MFA证明。返回428且code=MFA_STEP_UP时按need_password/need_code收集字段后重提原操作；原请求没有执行业务变更。客户端须处理用户取消，不能后台自动跳过。原密码字段仍按用途解释，例如新增成员password是新成员密码，所有者复验使用owner_password。

member-reset为所有者专用，含id/new_password/reason/reauth_password/mfa_code，不能重置自己或所有者。它同时更改目标登录密码、清除因素与恢复码，并使旧完整/受限会话失效；新密码仅用于重新绑定。schema v8新增mfa_credentials/mfa_recovery/mfa_limits。备份恢复保留现行三表的状态并轮换认证世代，不使用旧备份的凭据或消费状态。

## 会话分派域（schema v9）

新增GET /api/conversations/assignees、GET /api/conversations/assignment-history、POST /api/conversations/assign。所有者/运营分派须本人密码和近期MFA，并同时提交会话及分派版本；客服不可自认领。派生查询、队列、客服事件、计数、搜索及分页都按当前分派过滤，分派变更使旧客服游标失效。成员撤权取消不再适用的分派；恢复保留当前分派及撤权，不恢复备份内的历史权限。CRM仍是账号域，关联不扩大消息访问权。详细字段、数据表及在途消息边界见ASSIGNMENTS.md和OpenAPI。

## 线索批量操作（schema v10）

GET /api/leads/assignees接收重复account_id参数，返回全部账号共同可用的成员。POST /api/leads/bulk含UUID command_id、1至100条items(id/version)、operation(assign/tags/review)、reason(8至300字)、reauth_password及必要的mfa_code。assign另含owner_id（空串退回）；tags另含tag_mode(add/remove)、tags；review另含status。所有者/运营通过当前角色、账号与每行版本复核后同事务执行；结果含count、changed、versions、completed_at、replayed。相同成员/编号/规范化内容可重试返回原回执；恢复后旧编号失效。只有内部跟进任务，绝不通过批量复核创建联系许可或消息。完整语义见LEAD_OPERATIONS.md。

## 搜索执行计划（schema v11）

新增ix_records_readiness与ix_index_readiness覆盖索引；就绪检查采用当前版本的正向存在判断，缺失、过期及NULL均拒绝搜索，后台回填修复。稀疏查询由FTS候选驱动记录读取，全部账号、身份关联和分派过滤仍在分页前执行；解密后核对可见文本，最多1000候选并可继续翻页。接口和游标格式不变，参见SEARCH_PERFORMANCE.md及本版实测报告。


## 大容量恢复阶段流

POST /api/backups/restore-stream 接收 name/password；仍须所有者、CSRF及近期MFA。认证失败保持普通JSON错误；开始后返回 application/x-ndjson，以HTTP分块编码持续发送 type=progress 的 phase/done/total。只有 type=result 的完整最终记录确认成功，type=error 或中断均不能视为成功；不要自动重试。流不含客户正文。成功后全部会话失效。GET /api/status 在维护中只返回 initialized/version/maintenance；业务及重复恢复返回503。旧同步 POST /api/backups/restore 保留兼容，使用同一恢复实现。详见 BACKUP_RECOVERY.md。


## 每日备份计划（schema v12）

GET /api/backup-plan 仅所有者可读，返回 plan/runtime/runs/health/local_time_zone；状态和最近20条记录取自同一数据库快照。POST /api/backup-plan 接收 revision、enabled（布尔）、mode（runtime/windows）、at（HH:MM）、retention_days（7至365的整数）、password。需要完整MFA、近期因素证明、Origin/CSRF、本人密码和当前版本；先保存期望开关，再操作本用户Windows任务。task_code非空表示计划已保存但系统任务有问题，不能声称关闭主程序后会执行。POST /api/backup-plan/check 以password重新核对任务定义与最近系统结果；同样需要敏感操作验证。

POST /api/backup 仍接受password，现通过持久执行记录完成校验后返回name/directory/run_id。只有SUCCEEDED才更新最近成功时间；Windows入口--backup-once不启动HTTP和业务worker，读取最新计划且只执行到期Windows模式任务。真实平台没有新增入口。详见AUTO_BACKUP.md。

CSV导出的最后一个HTTP分块在读取快照连接关闭、各账号域的完成审计同事务提交后发送。客户端必须完整消费响应体；审计失败、会话失效或连接中断时，不会发送成功终止块，不能把已收到的部分内容视为完整导出。
